"""Class declaration facade for the rule-based skeleton translator."""

from __future__ import annotations

from dataclasses import dataclass

from j2py.config.loader import TranslationConfig
from j2py.framework import FrameworkTransformResult
from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_emit import (
    annotation_comment_lines,
    record_annotation_diagnostics,
)
from j2py.translate.classes.environment import ClassTranslationEnvironment
from j2py.translate.classes.fields import (
    _class_field_java_types,
    _class_field_types,
    _class_fields,
    _collect_declared_type_fields,
    _collect_declared_type_java_fields,
    _constructor_assigned_fields,
    _instance_field_names,
    _translate_fields,
    field_infos_from_declaration,
)
from j2py.translate.classes.members import (
    base_suffix,
    collect_file_class_static_methods,
    direct_nested_type_names,
    docstring_for_group,
    enclosing_static_dispatch_for_nested_types,
    equality_dunder_wrappers,
    group_has_to_string_override,
    implicit_super_line,
    inherited_static_dispatch,
    inherited_static_instance_static_aliases,
    inherited_static_instance_zero_arg_names,
    member_docstrings,
    member_groups,
    member_method_names,
    member_static_method_names,
    merge_class_declaration_indexes,
    merge_class_static_instance_alias_indexes,
    merge_class_static_method_indexes,
    nested_type_names_using_qualified_this,
    node_key,
    raw_member_name,
    static_instance_collision_static_aliases,
    static_instance_collision_zero_arg_names,
    to_string_dunder_wrapper,
    type_metadata_comment_lines,
)
from j2py.translate.classes.methods import (
    class_method_params,
    class_method_return_types,
    collect_declared_type_method_return_types,
    parameter_infos,
    render_parameter_list,
    translate_method,
)
from j2py.translate.classes.model import (
    TYPE_DECLARATION_NODES,
    FieldInfo,
    ParameterInfo,
    _modifiers,
)
from j2py.translate.diagnostics import (
    ClassTranslationState,
    TranslationContext,
    TranslationDiagnostics,
)
from j2py.translate.framework_dispatch import (
    configuration_properties_env_prefix,
    resolve_class,
    resolve_field,
    should_promote_to_pydantic_model,
    transactional_annotation_comment_lines,
)
from j2py.translate.member_resolution import JavaMemberBinding, JavaOverloadCallTarget
from j2py.translate.name_resolution import NameResolver, NameScope, enclosing_type_path
from j2py.translate.node_utils import class_body_needs_pass
from j2py.translate.rules.naming import translate_class_name
from j2py.translate.stmt.facade import (
    class_uses_synchronized_this,
    instance_lock_init_line,
)

__all__ = [
    "FieldInfo",
    "ParameterInfo",
    "collect_file_class_static_methods",
    "field_infos_from_declaration",
    "top_level_classes",
    "translate_class",
    "translate_overloaded_members",
]


@dataclass(frozen=True)
class _ClassMemberEmissionContext:
    cfg: TranslationConfig
    diagnostics: TranslationDiagnostics
    env: ClassTranslationEnvironment
    class_name: str
    instance_field_names: set[str]
    class_field_types: dict[str, str]
    class_field_java_types: dict[str, str]
    declared_type_fields: dict[str, dict[str, str]]
    declared_type_java_fields: dict[str, dict[str, str]]
    declared_type_method_return_types: dict[str, dict[str, str]]
    class_method_names: set[str]
    class_static_method_names: set[str]
    method_return_types: dict[str, str]
    method_params_by_name: dict[str, tuple[tuple[ParameterInfo, ...], ...]]
    overload_call_targets: dict[str, list[JavaOverloadCallTarget]]
    resolver: NameResolver
    class_state: ClassTranslationState
    member_docstring_map: dict[tuple[int, int, int, int, str], list[str]]
    class_transactional_lines: list[str]
    nested_outer_capture_names: set[str]
    direct_nested_names: set[str]
    enclosing_dispatch: dict[str, str]
    static_instance_aliases: dict[str, str]
    merged_static_instance_aliases: dict[str, dict[str, str]]
    static_instance_instance_zero_arg: set[str]
    static_instance_static_zero_arg: set[str]
    lock_init_lines: list[str]
    instance_init_lines: list[str]
    injected_init_params: list[ParameterInfo]


@dataclass(frozen=True)
class _ClassShape:
    fields: list[FieldInfo]
    sqlalchemy_entity_table_name: str | None
    promote_to_sqlalchemy: bool
    settings_env_prefix: str | None
    promote_to_settings: bool
    promote_to_pydantic: bool
    instance_field_names: set[str]
    class_field_types: dict[str, str]
    class_field_java_types: dict[str, str]
    declared_type_fields: dict[str, dict[str, str]]
    declared_type_java_fields: dict[str, dict[str, str]]
    declared_type_method_return_types: dict[str, dict[str, str]]
    assigned_fields: set[str]
    body: JavaNode | None
    members: list[JavaNode]
    class_method_names: set[str]
    class_static_method_names: set[str]
    method_return_types: dict[str, str]
    method_params_by_name: dict[str, tuple[tuple[ParameterInfo, ...], ...]]
    overload_call_targets: dict[str, list[JavaOverloadCallTarget]]


@dataclass(frozen=True)
class _ClassDispatchContext:
    merged_static_methods: dict[str, set[str]]
    merged_static_instance_aliases: dict[str, dict[str, str]]
    merged_class_declarations: dict[str, JavaNode]
    static_instance_aliases: dict[str, str]
    static_instance_instance_zero_arg: set[str]
    static_instance_static_zero_arg: set[str]
    enclosing_dispatch: dict[str, str]
    nested_enclosing_dispatch: dict[str, str]


@dataclass(frozen=True)
class _ClassIntro:
    lines: list[str]
    metadata_lines: list[str]
    direct_nested_names: set[str]
    class_state: ClassTranslationState
    lock_init_lines: list[str]
    field_transforms: list[FrameworkTransformResult]
    injected_init_params: list[ParameterInfo]


@dataclass(frozen=True)
class _ClassSections:
    static_field_lines: list[str]
    instance_init_lines: list[str]
    nested_outer_capture_names: set[str]
    nested_lines: list[str]
    needs_synthetic_init: bool


def top_level_classes(root: JavaNode) -> list[JavaNode]:
    return [child for child in root.named_children if child.type in TYPE_DECLARATION_NODES]


def translate_class(
    node: JavaNode,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    *,
    env: ClassTranslationEnvironment | None = None,
    **legacy_env_kwargs: object,
) -> list[str]:
    env = _env_seen_from(node, _translation_env(env, legacy_env_kwargs))
    resolver = env.name_resolver
    if node.type == "interface_declaration":
        from j2py.translate.classes.interfaces import translate_interface

        return translate_interface(node, cfg, diagnostics, env=env)
    if node.type == "enum_declaration":
        from j2py.translate.classes.enums import translate_enum

        return translate_enum(node, cfg, diagnostics, env=env)
    if node.type == "record_declaration":
        return _translate_record(node, cfg, diagnostics, env=env)
    if node.type == "annotation_type_declaration":
        from j2py.translate.classes.annotations import translate_annotation_declaration

        return translate_annotation_declaration(node, cfg, diagnostics, env=env)

    is_supported_class = node.type == "class_declaration"
    diagnostics.record(
        node,
        supported=is_supported_class,
        reason=(
            "translated class declaration"
            if is_supported_class
            else f"unsupported top-level declaration {node.type}"
        ),
    )

    name_node = node.child_by_field("name")
    if name_node is None:
        diagnostics.record(node, supported=False, reason="class declaration without a name")
        return ["class Unknown:", "    # TODO(j2py): class declaration without a name", "    pass"]

    class_name = translate_class_name(name_node.text)
    if not is_supported_class:
        return [
            f"class {class_name}:",
            f"    # TODO(j2py): unsupported top-level declaration {node.type}",
            "    pass",
        ]

    shape = _class_shape(node, cfg, diagnostics, env, name_node.text, class_name)
    body = shape.body
    members = shape.members
    dispatch_context = _class_dispatch_context(
        node,
        members,
        cfg,
        env,
        class_name=class_name,
        class_static_method_names=shape.class_static_method_names,
    )
    intro = _class_intro(
        node,
        cfg=cfg,
        diagnostics=diagnostics,
        env=env,
        shape=shape,
        java_name=name_node.text,
        class_name=class_name,
        resolver=resolver,
    )
    lines = intro.lines
    field_transforms = intro.field_transforms
    sections = _class_sections(
        node,
        shape,
        intro,
        dispatch_context,
        cfg=cfg,
        diagnostics=diagnostics,
        env=env,
        class_name=class_name,
        resolver=resolver,
        field_transforms=field_transforms,
    )

    if (
        not members
        and not sections.static_field_lines
        and not sections.instance_init_lines
        and not sections.nested_lines
        and not sections.needs_synthetic_init
    ):
        if class_body_needs_pass(lines):
            lines.append("    pass")
        return lines

    _append_class_sections(lines, sections, intro, cfg=cfg, diagnostics=diagnostics, env=env)

    member_docstring_map = member_docstrings(body, cfg)
    class_transactional_lines = _class_transactional_comment_lines(node, cfg, indent="    ")
    _append_member_groups(
        lines,
        members,
        _member_emission_context(
            shape,
            intro,
            sections,
            dispatch_context,
            cfg=cfg,
            diagnostics=diagnostics,
            env=env,
            class_name=class_name,
            resolver=resolver,
            member_docstring_map=member_docstring_map,
            class_transactional_lines=class_transactional_lines,
        ),
    )

    return _finalized_class_lines(lines, shape.class_method_names, cfg)


def _append_member_groups(
    lines: list[str],
    members: list[JavaNode],
    context: _ClassMemberEmissionContext,
) -> None:
    for group in member_groups(members):
        lines.append("")
        if len(group) > 1:
            _append_overloaded_member_group(lines, group, context)
        else:
            _append_single_member(lines, group[0], context)
        if group_has_to_string_override(group):
            lines.extend(to_string_dunder_wrapper(context.cfg))
        lines.extend(equality_dunder_wrappers(group, members, context.cfg, context.diagnostics))


def _finalized_class_lines(
    lines: list[str],
    class_method_names: set[str],
    cfg: TranslationConfig,
) -> list[str]:
    if class_body_needs_pass(lines):
        lines.append("    pass")
    if _needs_iterable_bridge(class_method_names, cfg):
        lines.extend(_iterable_bridge_lines(cfg))
    return lines


def _member_emission_context(
    shape: _ClassShape,
    intro: _ClassIntro,
    sections: _ClassSections,
    dispatch_context: _ClassDispatchContext,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    class_name: str,
    resolver: NameResolver,
    member_docstring_map: dict[tuple[int, int, int, int, str], list[str]],
    class_transactional_lines: list[str],
) -> _ClassMemberEmissionContext:
    return _ClassMemberEmissionContext(
        cfg=cfg,
        diagnostics=diagnostics,
        env=env,
        class_name=class_name,
        instance_field_names=shape.instance_field_names,
        class_field_types=shape.class_field_types,
        class_field_java_types=shape.class_field_java_types,
        declared_type_fields=shape.declared_type_fields,
        declared_type_java_fields=shape.declared_type_java_fields,
        declared_type_method_return_types=shape.declared_type_method_return_types,
        class_method_names=shape.class_method_names,
        class_static_method_names=shape.class_static_method_names,
        method_return_types=shape.method_return_types,
        method_params_by_name=shape.method_params_by_name,
        overload_call_targets=shape.overload_call_targets,
        resolver=resolver,
        class_state=intro.class_state,
        member_docstring_map=member_docstring_map,
        class_transactional_lines=class_transactional_lines,
        nested_outer_capture_names=sections.nested_outer_capture_names,
        direct_nested_names=intro.direct_nested_names,
        enclosing_dispatch=dispatch_context.enclosing_dispatch,
        static_instance_aliases=dispatch_context.static_instance_aliases,
        merged_static_instance_aliases=dispatch_context.merged_static_instance_aliases,
        static_instance_instance_zero_arg=dispatch_context.static_instance_instance_zero_arg,
        static_instance_static_zero_arg=dispatch_context.static_instance_static_zero_arg,
        lock_init_lines=intro.lock_init_lines,
        instance_init_lines=sections.instance_init_lines,
        injected_init_params=intro.injected_init_params,
    )


def _constructor_prefixes(
    member: JavaNode,
    context: _ClassMemberEmissionContext,
) -> tuple[list[str], list[ParameterInfo]]:
    if member.type != "constructor_declaration":
        return [], []
    outer_self_lines = _outer_self_init_lines() if context.env.requires_outer_self else []
    outer_self_params = _outer_self_init_params() if context.env.requires_outer_self else []
    return (
        outer_self_lines + context.lock_init_lines + context.instance_init_lines,
        outer_self_params + context.injected_init_params,
    )


def _append_overloaded_member_group(
    lines: list[str],
    group: list[JavaNode],
    context: _ClassMemberEmissionContext,
) -> None:
    pre_body_lines, extra_params = _constructor_prefixes(group[0], context)
    lines.extend(
        _inherited_transactional_comment_lines(
            group[0],
            context.class_transactional_lines,
        ),
    )
    lines.extend(
        translate_overloaded_members(
            group,
            cfg=context.cfg,
            diagnostics=context.diagnostics,
            containing_class_name=context.class_name,
            class_fields=context.instance_field_names,
            class_field_types=context.class_field_types,
            class_field_java_types=context.class_field_java_types,
            declared_type_fields=context.declared_type_fields,
            declared_type_java_fields=context.declared_type_java_fields,
            declared_type_method_return_types=context.declared_type_method_return_types,
            class_methods=context.class_method_names,
            class_static_methods=context.class_static_method_names,
            class_method_return_types=context.method_return_types,
            class_method_params=context.method_params_by_name,
            static_field_aliases=context.env.static_field_aliases,
            static_method_imports=context.env.static_method_imports,
            static_member_bindings=context.env.static_member_bindings,
            name_resolver=context.resolver,
            pre_body_lines=pre_body_lines,
            extra_params=extra_params,
            class_state=context.class_state,
            docstring_lines=docstring_for_group(group, context.member_docstring_map),
            inner_class_names_requiring_outer=context.nested_outer_capture_names,
            nested_class_names=context.direct_nested_names,
            enclosing_static_dispatch=context.enclosing_dispatch,
            static_instance_static_aliases=context.static_instance_aliases,
            module_static_instance_static_aliases=context.merged_static_instance_aliases,
            static_instance_instance_zero_arg_names=context.static_instance_instance_zero_arg,
            static_instance_static_zero_arg_names=context.static_instance_static_zero_arg,
        ),
    )


def _append_single_member(
    lines: list[str],
    member: JavaNode,
    context: _ClassMemberEmissionContext,
) -> None:
    pre_body_lines, extra_params = _constructor_prefixes(member, context)
    pre_def_lines = _inherited_transactional_comment_lines(
        member,
        context.class_transactional_lines,
    )
    lines.extend(
        translate_method(
            member,
            _member_translation_context(context),
            pre_body_lines=pre_body_lines,
            pre_def_lines=pre_def_lines,
            extra_params=extra_params,
            docstring_lines=context.member_docstring_map.get(node_key(member)),
        ),
    )


def _member_translation_context(
    context: _ClassMemberEmissionContext,
) -> TranslationContext:
    return TranslationContext(
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        class_fields=context.instance_field_names,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        declared_type_method_return_types=context.declared_type_method_return_types,
        class_methods=context.class_method_names,
        class_static_methods=context.class_static_method_names,
        class_method_return_types=context.method_return_types,
        class_method_params=context.method_params_by_name,
        static_field_aliases=context.env.static_field_aliases,
        static_method_imports=context.env.static_method_imports,
        static_member_bindings=context.env.static_member_bindings,
        wildcard_static_imports=context.env.wildcard_static_imports,
        overload_call_targets=context.overload_call_targets,
        name_resolver=context.resolver,
        allow_local_helpers=True,
        class_state=context.class_state,
        outer_self_alias=context.env.outer_self_alias,
        inner_class_names_requiring_outer=context.nested_outer_capture_names,
        containing_class_name=context.class_name,
        nested_class_names=context.direct_nested_names,
        enclosing_static_dispatch=context.enclosing_dispatch,
        static_instance_static_aliases=context.static_instance_aliases,
        module_static_instance_static_aliases=context.merged_static_instance_aliases,
        static_instance_instance_zero_arg_names=context.static_instance_instance_zero_arg,
        static_instance_static_zero_arg_names=context.static_instance_static_zero_arg,
    )


def _class_shape(
    node: JavaNode,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    java_name: str,
    class_name: str,
) -> _ClassShape:
    fields = _class_fields(node, cfg)
    sqlalchemy_table = env.sqlalchemy_entity_table_names.get(java_name)
    promote_to_sqlalchemy = sqlalchemy_table is not None
    settings_env_prefix = (
        None if promote_to_sqlalchemy else configuration_properties_env_prefix(node)
    )
    promote_to_settings = settings_env_prefix is not None
    promote_to_pydantic = _should_promote_to_pydantic(
        node,
        fields,
        env,
        java_name=java_name,
        class_name=class_name,
        promote_to_sqlalchemy=promote_to_sqlalchemy,
        promote_to_settings=promote_to_settings,
    )
    body = node.child_by_field("body")
    members = _data_model_filtered_members(
        _method_members(body),
        fields,
        cfg,
        diagnostics,
        promote_to_pydantic=promote_to_pydantic,
        promote_to_settings=promote_to_settings,
        promote_to_sqlalchemy=promote_to_sqlalchemy,
    )
    return _ClassShape(
        fields=fields,
        sqlalchemy_entity_table_name=sqlalchemy_table,
        promote_to_sqlalchemy=promote_to_sqlalchemy,
        settings_env_prefix=settings_env_prefix,
        promote_to_settings=promote_to_settings,
        promote_to_pydantic=promote_to_pydantic,
        instance_field_names=_instance_field_names(fields),
        class_field_types={**env.inherited_class_field_types, **_class_field_types(fields)},
        class_field_java_types={
            **env.inherited_class_field_java_types,
            **_class_field_java_types(fields),
        },
        declared_type_fields={
            **env.inherited_declared_type_fields,
            **_collect_declared_type_fields(node, cfg),
        },
        declared_type_java_fields={
            **env.inherited_declared_type_java_fields,
            **_collect_declared_type_java_fields(node, cfg),
        },
        declared_type_method_return_types={
            **env.inherited_declared_type_method_return_types,
            **collect_declared_type_method_return_types(node, cfg),
        },
        assigned_fields=_constructor_assigned_fields(node),
        body=body,
        members=members,
        class_method_names=member_method_names(members, cfg),
        class_static_method_names=member_static_method_names(members, cfg),
        method_return_types=class_method_return_types(members, cfg),
        method_params_by_name=class_method_params(members, cfg),
        overload_call_targets=_overload_call_targets_for_members(members, cfg),
    )


def _should_promote_to_pydantic(
    node: JavaNode,
    fields: list[FieldInfo],
    env: ClassTranslationEnvironment,
    *,
    java_name: str,
    class_name: str,
    promote_to_sqlalchemy: bool,
    promote_to_settings: bool,
) -> bool:
    return (
        not promote_to_sqlalchemy
        and not promote_to_settings
        and (
            java_name in env.pydantic_model_class_names
            or class_name in env.pydantic_model_class_names
            or should_promote_to_pydantic_model(node, fields)
        )
    )


def _method_members(body: JavaNode | None) -> list[JavaNode]:
    if body is None:
        return []
    return [
        child
        for child in body.named_children
        if child.type in {"constructor_declaration", "method_declaration"}
    ]


def _data_model_filtered_members(
    members: list[JavaNode],
    fields: list[FieldInfo],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    *,
    promote_to_pydantic: bool,
    promote_to_settings: bool,
    promote_to_sqlalchemy: bool,
) -> list[JavaNode]:
    if promote_to_pydantic:
        return _data_model_members(members, fields, cfg, diagnostics, model_name="Pydantic")
    if promote_to_settings:
        return _data_model_members(
            members,
            fields,
            cfg,
            diagnostics,
            model_name="Pydantic Settings",
        )
    if promote_to_sqlalchemy:
        return _data_model_members(members, fields, cfg, diagnostics, model_name="SQLAlchemy")
    return members


def _class_dispatch_context(
    node: JavaNode,
    members: list[JavaNode],
    cfg: TranslationConfig,
    env: ClassTranslationEnvironment,
    *,
    class_name: str,
    class_static_method_names: set[str],
) -> _ClassDispatchContext:
    merged_static_methods = merge_class_static_method_indexes(
        env.module_class_static_methods,
        env.file_class_static_methods,
    )
    merged_static_instance_aliases = merge_class_static_instance_alias_indexes(
        env.module_class_static_instance_aliases,
        env.file_class_static_instance_aliases,
    )
    merged_class_declarations = merge_class_declaration_indexes(
        env.module_class_declarations,
        env.file_class_declarations,
    )
    own_aliases = static_instance_collision_static_aliases(members, cfg)
    inherited_aliases = inherited_static_instance_static_aliases(
        node,
        merged_static_instance_aliases,
        merged_class_declarations,
        cfg,
        env.name_resolver.bindings,
    )
    own_instance_zero, own_static_zero = static_instance_collision_zero_arg_names(members, cfg)
    inherited_instance_zero, inherited_static_zero = inherited_static_instance_zero_arg_names(
        node,
        merged_class_declarations,
        cfg,
        env.name_resolver.bindings,
    )
    enclosing_dispatch = dict(env.enclosing_static_dispatch)
    enclosing_dispatch.update(
        inherited_static_dispatch(
            node,
            merged_static_methods,
            merged_static_instance_aliases,
            merged_class_declarations,
            cfg,
            env.name_resolver.bindings,
        ),
    )
    nested_enclosing_dispatch = enclosing_static_dispatch_for_nested_types(
        class_name=class_name,
        class_static_methods=class_static_method_names,
        enclosing_static_dispatch=enclosing_dispatch,
    )
    return _ClassDispatchContext(
        merged_static_methods=merged_static_methods,
        merged_static_instance_aliases=merged_static_instance_aliases,
        merged_class_declarations=merged_class_declarations,
        static_instance_aliases={**inherited_aliases, **own_aliases},
        static_instance_instance_zero_arg=set(own_instance_zero) | set(inherited_instance_zero),
        static_instance_static_zero_arg=set(own_static_zero) | set(inherited_static_zero),
        enclosing_dispatch=enclosing_dispatch,
        nested_enclosing_dispatch=nested_enclosing_dispatch,
    )


def _class_intro(
    node: JavaNode,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    shape: _ClassShape,
    java_name: str,
    class_name: str,
    resolver: NameResolver,
) -> _ClassIntro:
    class_state = ClassTranslationState(needs_instance_lock=class_uses_synchronized_this(node))
    if class_state.needs_instance_lock:
        diagnostics.imports.need_threading()
    if "abstract" in _modifiers(node):
        diagnostics.imports.need_abc()

    metadata_lines = type_metadata_comment_lines(node, indent="    ")
    direct_nested_names = set() if shape.body is None else direct_nested_type_names(shape.body)
    class_transform = resolve_class(node, cfg, diagnostics, java_name=java_name, py_name=class_name)
    if (
        not class_transform.handled
        and not shape.promote_to_sqlalchemy
        and not shape.promote_to_settings
    ):
        record_annotation_diagnostics(
            node,
            cfg,
            diagnostics,
            target_kind="class",
            target_name=class_name,
        )
    field_transforms = [
        resolve_field(field, cfg, diagnostics, indent="    " if field.is_static else "        ")
        for field in shape.fields
    ]
    injected_init_params = _injected_init_params(shape, field_transforms)
    _record_class_model_imports(shape, diagnostics)
    lines = _class_header_lines(
        node,
        cfg=cfg,
        diagnostics=diagnostics,
        env=env,
        shape=shape,
        class_name=class_name,
        resolver=resolver,
        direct_nested_names=direct_nested_names,
        class_transform=class_transform,
        metadata_lines=metadata_lines,
    )
    return _ClassIntro(
        lines=lines,
        metadata_lines=metadata_lines,
        direct_nested_names=direct_nested_names,
        class_state=class_state,
        lock_init_lines=[instance_lock_init_line()] if class_state.needs_instance_lock else [],
        field_transforms=field_transforms,
        injected_init_params=injected_init_params,
    )


def _injected_init_params(
    shape: _ClassShape,
    field_transforms: list[FrameworkTransformResult],
) -> list[ParameterInfo]:
    if shape.promote_to_pydantic or shape.promote_to_sqlalchemy:
        return []
    return _annotation_init_params(shape.fields, field_transforms)


def _record_class_model_imports(
    shape: _ClassShape,
    diagnostics: TranslationDiagnostics,
) -> None:
    if shape.promote_to_pydantic:
        diagnostics.imports.need_line("from pydantic import BaseModel")
    if shape.promote_to_settings:
        diagnostics.imports.need_line(
            "from pydantic_settings import BaseSettings, SettingsConfigDict"
        )


def _class_header_lines(
    node: JavaNode,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    shape: _ClassShape,
    class_name: str,
    resolver: NameResolver,
    direct_nested_names: set[str],
    class_transform: FrameworkTransformResult,
    metadata_lines: list[str],
) -> list[str]:
    lines: list[str] = []
    if (
        not class_transform.handled
        and not shape.promote_to_sqlalchemy
        and not shape.promote_to_settings
    ):
        lines.extend(annotation_comment_lines(node, cfg, skip_names={"Transactional"}))
    if not shape.promote_to_settings:
        lines.extend(class_transform.prefix_lines)
    class_bases = base_suffix(
        node,
        diagnostics,
        cfg=cfg,
        resolver=resolver,
        scope=NameScope(
            containing_class_name=class_name,
            nested_class_names=direct_nested_names,
            snake_case_fields=cfg.snake_case_fields,
        ),
        extra_bases=_extra_class_bases(shape, class_transform),
    )
    lines.append(f"class {class_name}{class_bases}:")
    if env.docstring_lines:
        lines.extend(env.docstring_lines)
    lines.extend(metadata_lines)
    return lines


def _extra_class_bases(
    shape: _ClassShape,
    class_transform: FrameworkTransformResult,
) -> list[str]:
    extra_bases = [] if shape.promote_to_settings else list(class_transform.base_classes)
    if shape.promote_to_pydantic:
        extra_bases.append("BaseModel")
    if shape.promote_to_settings:
        extra_bases.append("BaseSettings")
    if shape.promote_to_sqlalchemy:
        extra_bases.append("Base")
    return extra_bases


def _class_sections(
    node: JavaNode,
    shape: _ClassShape,
    intro: _ClassIntro,
    dispatch_context: _ClassDispatchContext,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    class_name: str,
    resolver: NameResolver,
    field_transforms: list[FrameworkTransformResult],
) -> _ClassSections:
    static_field_lines, instance_init_lines = _translated_class_fields(
        node,
        shape,
        dispatch_context,
        cfg=cfg,
        diagnostics=diagnostics,
        env=env,
        class_name=class_name,
        resolver=resolver,
        field_transforms=field_transforms,
    )
    nested_outer_capture_names = nested_type_names_using_qualified_this(shape.body)
    nested_lines = _translated_nested_types(
        shape,
        dispatch_context,
        cfg=cfg,
        diagnostics=diagnostics,
        env=env,
        outer_capture_names=nested_outer_capture_names,
    )
    has_constructor = any(member.type == "constructor_declaration" for member in shape.members)
    generates_init = intro.class_state.needs_instance_lock or env.requires_outer_self
    if (
        not has_constructor
        and not generates_init
        and instance_init_lines == [implicit_super_line(node)]
    ):
        # Python already calls an inherited constructor.
        instance_init_lines = []
    needs_synthetic_init = (bool(instance_init_lines) or generates_init) and not has_constructor
    return _ClassSections(
        static_field_lines=static_field_lines,
        instance_init_lines=instance_init_lines,
        nested_outer_capture_names=nested_outer_capture_names,
        nested_lines=nested_lines,
        needs_synthetic_init=needs_synthetic_init,
    )


def _translated_class_fields(
    node: JavaNode,
    shape: _ClassShape,
    dispatch_context: _ClassDispatchContext,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    class_name: str,
    resolver: NameResolver,
    field_transforms: list[FrameworkTransformResult],
) -> tuple[list[str], list[str]]:
    static_field_lines, instance_init_lines = _translate_fields(
        node,
        shape.fields,
        shape.assigned_fields,
        shape.instance_field_names,
        cfg,
        diagnostics,
        declared_type_fields=shape.declared_type_fields,
        declared_type_java_fields=shape.declared_type_java_fields,
        class_static_methods=shape.class_static_method_names,
        containing_class_name=class_name,
        enclosing_static_dispatch=dispatch_context.enclosing_dispatch,
        name_resolver=resolver,
        field_transforms=field_transforms,
        pydantic_model=shape.promote_to_pydantic or shape.promote_to_settings,
        sqlalchemy_model=shape.promote_to_sqlalchemy,
        sqlalchemy_entity_table_names=env.sqlalchemy_entity_table_names,
    )
    static_field_lines = _class_model_field_lines(static_field_lines, shape)
    return static_field_lines, instance_init_lines


def _class_model_field_lines(
    static_field_lines: list[str],
    shape: _ClassShape,
) -> list[str]:
    if shape.promote_to_sqlalchemy:
        table_lines = [f'    __tablename__ = "{shape.sqlalchemy_entity_table_name}"']
        if static_field_lines:
            table_lines.append("")
        return [*table_lines, *static_field_lines]
    if shape.promote_to_settings:
        if static_field_lines:
            static_field_lines.append("")
        static_field_lines.append(
            f'    model_config = SettingsConfigDict(env_prefix="{shape.settings_env_prefix}")'
        )
    return static_field_lines


def _translated_nested_types(
    shape: _ClassShape,
    dispatch_context: _ClassDispatchContext,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
    outer_capture_names: set[str],
) -> list[str]:
    from j2py.translate.classes.nested import nested_type_lines

    nested_env = env.with_overrides(
        inherited_class_field_types=shape.class_field_types,
        inherited_class_field_java_types=shape.class_field_java_types,
        inherited_declared_type_fields=shape.declared_type_fields,
        inherited_declared_type_java_fields=shape.declared_type_java_fields,
        inherited_declared_type_method_return_types=shape.declared_type_method_return_types,
        enclosing_static_dispatch=dispatch_context.nested_enclosing_dispatch,
        docstring_lines=None,
        outer_self_alias=None,
        requires_outer_self=False,
    )
    return nested_type_lines(
        shape.body,
        cfg,
        diagnostics,
        env=nested_env,
        outer_capture_names=outer_capture_names,
    )


def _append_class_sections(
    lines: list[str],
    sections: _ClassSections,
    intro: _ClassIntro,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
) -> None:
    if sections.static_field_lines:
        if env.docstring_lines or intro.metadata_lines:
            lines.append("")
        lines.extend(sections.static_field_lines)
    if sections.needs_synthetic_init:
        if sections.static_field_lines or env.docstring_lines or intro.metadata_lines:
            lines.append("")
        _append_synthetic_init(lines, sections, intro, cfg=cfg, diagnostics=diagnostics, env=env)
    if sections.nested_lines:
        if (
            sections.static_field_lines
            or sections.needs_synthetic_init
            or env.docstring_lines
            or intro.metadata_lines
        ):
            lines.append("")
        lines.extend(sections.nested_lines)


def _append_synthetic_init(
    lines: list[str],
    sections: _ClassSections,
    intro: _ClassIntro,
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    env: ClassTranslationEnvironment,
) -> None:
    init_params = ["self"]
    if env.requires_outer_self:
        init_params.append("_outer_self: object" if cfg.emit_type_hints else "_outer_self")
    init_params.extend(_render_init_params(intro.injected_init_params, cfg, diagnostics))
    lines.append(f"    def __init__({', '.join(init_params)}) -> None:")
    if env.requires_outer_self:
        lines.append("        self._outer_self = _outer_self")
    lines.extend(intro.lock_init_lines)
    lines.extend(sections.instance_init_lines)


def _needs_iterable_bridge(
    class_method_names: set[str],
    cfg: TranslationConfig,
) -> bool:
    iterator_name = "iterator" if cfg.snake_case_methods else "iterator"
    return iterator_name in class_method_names


def _iterable_bridge_lines(cfg: TranslationConfig) -> list[str]:
    method_name = "iterator" if cfg.snake_case_methods else "iterator"
    return [
        "",
        "    def __iter__(self):",
        f"        return self.{method_name}()",
    ]


def _data_model_members(
    members: list[JavaNode],
    fields: list[FieldInfo],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    *,
    model_name: str,
) -> list[JavaNode]:
    field_names = {field.name for field in fields if not field.is_static}
    emitted: list[JavaNode] = []
    for member in members:
        if member.type == "constructor_declaration":
            diagnostics.record(
                member,
                supported=True,
                reason=f"suppressed {model_name} model constructor",
            )
            continue
        if _is_data_model_accessor(member, field_names, cfg):
            diagnostics.record(
                member,
                supported=True,
                reason=f"suppressed {model_name} model accessor method",
            )
            continue
        emitted.append(member)
    return emitted


def _class_transactional_comment_lines(
    node: JavaNode,
    cfg: TranslationConfig,
    *,
    indent: str,
) -> list[str]:
    if not cfg.emit_line_comments:
        return []
    from j2py.translate.annotation_emit import annotation_nodes
    from j2py.translate.framework_dispatch import (
        annotation_map_entry,
        annotation_simple_name,
    )

    for annotation in annotation_nodes(node):
        if annotation_simple_name(annotation) == "Transactional":
            entry = annotation_map_entry(annotation, cfg)
            if entry is not None and (entry.drop or entry.preserve_comment is False):
                return []
            return transactional_annotation_comment_lines(annotation, indent=indent)
    return []


def _inherited_transactional_comment_lines(
    member: JavaNode,
    class_transactional_lines: list[str],
) -> list[str]:
    if not class_transactional_lines:
        return []
    if member.type != "method_declaration":
        return []
    modifiers = _modifiers(member)
    if "public" not in modifiers:
        return []
    from j2py.translate.annotation_emit import annotation_names

    names = annotation_names(member)
    if "Transactional" in names or "Override" in names:
        return []
    return class_transactional_lines


def _is_data_model_accessor(
    member: JavaNode,
    field_names: set[str],
    cfg: TranslationConfig,
) -> bool:
    if member.type != "method_declaration":
        return False
    name = raw_member_name(member)
    params = parameter_infos(member, cfg)
    if name.startswith("get") and len(params) == 0:
        return _accessor_field_name(name.removeprefix("get")) in field_names
    if name.startswith("is") and len(params) == 0:
        return _accessor_field_name(name.removeprefix("is")) in field_names
    if name.startswith("set") and len(params) == 1:
        return _accessor_field_name(name.removeprefix("set")) in field_names
    return False


def _accessor_field_name(suffix: str) -> str:
    if not suffix:
        return ""
    if len(suffix) > 1 and suffix[1].isupper():
        return suffix
    return suffix[:1].lower() + suffix[1:]


_LEGACY_ENV_KEYS = frozenset(
    {
        "inherited_class_field_types",
        "inherited_class_field_java_types",
        "inherited_declared_type_fields",
        "inherited_declared_type_java_fields",
        "inherited_declared_type_method_return_types",
        "static_field_aliases",
        "static_method_imports",
        "name_resolver",
        "docstring_lines",
        "outer_self_alias",
        "requires_outer_self",
        "file_class_static_methods",
        "file_class_static_instance_aliases",
        "file_class_declarations",
        "module_class_static_methods",
        "module_class_static_instance_aliases",
        "module_class_declarations",
        "pydantic_model_class_names",
        "sqlalchemy_entity_table_names",
        "enclosing_static_dispatch",
        "interface_type_var_maps",
    },
)


def _env_seen_from(node: JavaNode, env: ClassTranslationEnvironment) -> ClassTranslationEnvironment:
    """Give the class the type names that Java finds from its own scope."""
    bindings = env.name_resolver.bindings.seen_from(enclosing_type_path(node))
    if bindings is env.name_resolver.bindings:
        return env
    return env.with_overrides(name_resolver=NameResolver(bindings))


def _translation_env(
    env: ClassTranslationEnvironment | None,
    legacy_env_kwargs: dict[str, object],
) -> ClassTranslationEnvironment:
    base = env or ClassTranslationEnvironment()
    if not legacy_env_kwargs:
        return base
    unknown_keys = sorted(set(legacy_env_kwargs) - _LEGACY_ENV_KEYS)
    if unknown_keys:
        joined = ", ".join(unknown_keys)
        raise TypeError(f"translate_class() got unexpected keyword argument(s): {joined}")
    overrides = {key: value for key, value in legacy_env_kwargs.items() if value is not None}
    if not overrides:
        return base
    return base.with_overrides(**overrides)


def _translate_record(
    node: JavaNode,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    *,
    env: ClassTranslationEnvironment,
) -> list[str]:
    diagnostics.record(node, supported=True, reason="translated record declaration")
    diagnostics.imports.need_dataclass()
    name_node = node.child_by_field("name")
    class_name = translate_class_name(name_node.text if name_node is not None else "Unknown")
    params = parameter_infos(node, cfg)
    for param in params:
        diagnostics.imports.need_type_annotation(param.py_type)

    java_name = name_node.text if name_node is not None else "Unknown"
    class_transform = resolve_class(
        node,
        cfg,
        diagnostics,
        java_name=java_name,
        py_name=class_name,
    )
    if not class_transform.handled:
        record_annotation_diagnostics(
            node,
            cfg,
            diagnostics,
            target_kind="class",
            target_name=class_name,
        )
    lines: list[str] = []
    if not class_transform.handled:
        lines.extend(annotation_comment_lines(node, cfg))
    lines.extend(class_transform.prefix_lines)
    base_text = (
        f"({', '.join(class_transform.base_classes)})" if class_transform.base_classes else ""
    )
    lines.extend(["@dataclass(frozen=True)", f"class {class_name}{base_text}:"])
    if env.docstring_lines:
        lines.extend(env.docstring_lines)
    metadata_lines = type_metadata_comment_lines(node, indent="    ")
    lines.extend(metadata_lines)
    if not params:
        if not env.docstring_lines and not metadata_lines:
            lines.append("    pass")
        return lines
    for param in params:
        lines.append(f"    {param.py_name}: {param.py_type}")
    return lines


def _annotation_init_params(
    fields: list[FieldInfo],
    field_transforms: list[FrameworkTransformResult],
) -> list[ParameterInfo]:
    params: list[ParameterInfo] = []
    seen: set[str] = set()
    for field, transform in zip(fields, field_transforms, strict=True):
        for init_param in transform.init_params:
            if init_param.py_name in seen:
                continue
            params.append(
                ParameterInfo(
                    raw_name=field.name,
                    py_name=init_param.py_name,
                    py_type=init_param.py_type,
                    java_type=field.java_type,
                ),
            )
            seen.add(init_param.py_name)
    return params


def _outer_self_init_params() -> list[ParameterInfo]:
    return [
        ParameterInfo(
            raw_name="_outer_self",
            py_name="_outer_self",
            py_type="object",
            java_type="Object",
        ),
    ]


def _outer_self_init_lines() -> list[str]:
    return ["        self._outer_self = _outer_self"]


def _render_init_params(
    params: list[ParameterInfo],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
) -> list[str]:
    return render_parameter_list(params, cfg=cfg, diagnostics=diagnostics)


def translate_overloaded_members(
    members: list[JavaNode],
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    containing_class_name: str,
    class_fields: set[str],
    class_field_types: dict[str, str] | None = None,
    class_field_java_types: dict[str, str] | None = None,
    declared_type_fields: dict[str, dict[str, str]] | None = None,
    declared_type_java_fields: dict[str, dict[str, str]] | None = None,
    declared_type_method_return_types: dict[str, dict[str, str]] | None = None,
    class_methods: set[str] | None = None,
    class_static_methods: set[str] | None = None,
    enclosing_static_dispatch: dict[str, str] | None = None,
    class_method_return_types: dict[str, str] | None = None,
    class_method_params: dict[str, tuple[tuple[ParameterInfo, ...], ...]] | None = None,
    static_field_aliases: dict[str, str] | None = None,
    static_method_imports: dict[str, str] | None = None,
    static_member_bindings: dict[str, JavaMemberBinding] | None = None,
    name_resolver: NameResolver | None = None,
    pre_body_lines: list[str],
    extra_params: list[ParameterInfo] | None = None,
    class_state: ClassTranslationState | None = None,
    docstring_lines: list[str] | None = None,
    inner_class_names_requiring_outer: set[str] | None = None,
    nested_class_names: set[str] | None = None,
    static_instance_static_aliases: dict[str, str] | None = None,
    module_static_instance_static_aliases: dict[str, dict[str, str]] | None = None,
    static_instance_instance_zero_arg_names: set[str] | None = None,
    static_instance_static_zero_arg_names: set[str] | None = None,
    python_name_override: str | None = None,
) -> list[str]:
    from j2py.translate.overload import translate_overloaded_members as impl

    return impl(
        members,
        cfg=cfg,
        diagnostics=diagnostics,
        containing_class_name=containing_class_name,
        class_fields=class_fields,
        class_field_types=class_field_types,
        class_field_java_types=class_field_java_types,
        declared_type_fields=declared_type_fields,
        declared_type_java_fields=declared_type_java_fields,
        class_methods=class_methods,
        class_static_methods=class_static_methods,
        enclosing_static_dispatch=enclosing_static_dispatch,
        class_method_return_types=class_method_return_types,
        class_method_params=class_method_params,
        static_field_aliases=static_field_aliases,
        static_method_imports=static_method_imports,
        static_member_bindings=static_member_bindings,
        name_resolver=name_resolver,
        pre_body_lines=pre_body_lines,
        extra_params=extra_params or [],
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer or set(),
        nested_class_names=nested_class_names or set(),
        static_instance_static_aliases=static_instance_static_aliases,
        module_static_instance_static_aliases=module_static_instance_static_aliases,
        static_instance_instance_zero_arg_names=static_instance_instance_zero_arg_names,
        static_instance_static_zero_arg_names=static_instance_static_zero_arg_names,
        python_name_override=python_name_override,
    )


def _overload_call_targets_for_members(
    members: list[JavaNode],
    cfg: TranslationConfig,
) -> dict[str, list[JavaOverloadCallTarget]]:
    from j2py.translate.overload import overload_call_targets_for_group

    targets: dict[str, list[JavaOverloadCallTarget]] = {}
    for group in member_groups(members):
        if len(group) < 2:
            continue
        for target in overload_call_targets_for_group(group, cfg):
            targets.setdefault(target.member, []).append(target)
    return targets
