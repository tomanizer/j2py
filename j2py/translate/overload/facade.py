"""Overload translation helpers for class emission."""

from __future__ import annotations

from dataclasses import dataclass

from j2py.config.loader import TranslationConfig
from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_emit import record_annotation_diagnostics
from j2py.translate.classes.members import (
    member_python_name,
    raw_member_name,
    static_instance_collision_static_python_name,
    static_instance_collision_zero_arg_names,
)
from j2py.translate.classes.methods import parameter_infos, translate_method
from j2py.translate.classes.model import ParameterInfo, _modifiers
from j2py.translate.diagnostics import (
    ClassTranslationState,
    TranslationContext,
    TranslationDiagnostics,
)
from j2py.translate.member_resolution import (
    JavaMemberBinding,
    JavaOverloadCallTarget,
    java_type_shape_signature,
)
from j2py.translate.name_resolution import NameResolver
from j2py.translate.overload.classification import (
    OverloadClassification,
    OverloadKind,
    classify_overload_group,
)
from j2py.translate.overload.dispatch import (
    dispatch_overload_members,
    value_dispatch_overload,
)
from j2py.translate.overload.equivalence import deduplicate_same_body_erased_sig
from j2py.translate.overload.merge import (
    merged_constructor_overload,
    merged_forwarding_method_overload,
    merged_method_overload,
)
from j2py.translate.overload.signatures import (
    overload_stubs,
    readable_signature,
    static_instance_overload_stubs,
)

__all__ = ["overload_call_targets_for_group", "translate_overloaded_members"]


@dataclass(frozen=True)
class _OverloadContext:
    name: str
    cfg: TranslationConfig
    diagnostics: TranslationDiagnostics
    containing_class_name: str
    class_fields: set[str]
    class_field_types: dict[str, str]
    class_field_java_types: dict[str, str]
    declared_type_fields: dict[str, dict[str, str]]
    declared_type_java_fields: dict[str, dict[str, str]]
    class_methods: set[str]
    class_static_methods: set[str]
    enclosing_static_dispatch: dict[str, str]
    class_method_return_types: dict[str, str]
    class_method_params: dict[str, tuple[tuple[ParameterInfo, ...], ...]]
    static_field_aliases: dict[str, str]
    static_method_imports: dict[str, str]
    static_member_bindings: dict[str, JavaMemberBinding]
    name_resolver: NameResolver
    pre_body_lines: list[str]
    extra_params: list[ParameterInfo]
    class_state: ClassTranslationState | None
    docstring_lines: list[str] | None
    inner_class_names_requiring_outer: set[str]
    nested_class_names: set[str]
    static_instance_static_aliases: dict[str, str]
    module_static_instance_static_aliases: dict[str, dict[str, str]]
    static_instance_instance_zero_arg_names: set[str]
    static_instance_static_zero_arg_names: set[str]
    python_name_override: str | None


def overload_call_targets_for_group(
    members: list[JavaNode],
    cfg: TranslationConfig,
    *,
    python_name_override: str | None = None,
) -> list[JavaOverloadCallTarget]:
    """Return body-backed helper targets for manual-dispatch overload groups."""
    if not members or members[0].type != "method_declaration":
        return []
    classification = classify_overload_group(members, cfg)
    if classification.kind is not OverloadKind.ERASURE_COLLISION_UNSAFE:
        return []
    name = python_name_override or member_python_name(members[0])
    targets: list[JavaOverloadCallTarget] = []
    for index, member in enumerate(members, 1):
        targets.append(
            JavaOverloadCallTarget(
                member=raw_member_name(member),
                python_member=name,
                java_shape_signature=java_type_shape_signature(
                    [param.java_type for param in parameter_infos(member, cfg)],
                    cfg,
                ),
                is_static="static" in _modifiers(member),
                helper_name=_overload_branch_helper_name(name, index),
            ),
        )
    return targets


def _overload_branch_helper_name(name: str, index: int) -> str:
    return f"_j2py_overload_{name}_{index}"


def _emit_static_instance_collision_split(
    members: list[JavaNode],
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    containing_class_name: str,
    class_fields: set[str],
    class_field_types: dict[str, str],
    class_field_java_types: dict[str, str],
    declared_type_fields: dict[str, dict[str, str]],
    declared_type_java_fields: dict[str, dict[str, str]],
    class_methods: set[str],
    class_static_methods: set[str],
    enclosing_static_dispatch: dict[str, str],
    class_method_return_types: dict[str, str],
    static_field_aliases: dict[str, str],
    static_method_imports: dict[str, str],
    static_member_bindings: dict[str, JavaMemberBinding],
    name_resolver: NameResolver,
    class_state: ClassTranslationState | None,
    docstring_lines: list[str] | None,
    inner_class_names_requiring_outer: set[str],
    nested_class_names: set[str],
    static_instance_static_aliases: dict[str, str],
    module_static_instance_static_aliases: dict[str, dict[str, str]],
    static_instance_instance_zero_arg_names: set[str] | None = None,
    static_instance_static_zero_arg_names: set[str] | None = None,
) -> list[str]:
    """Emit static and instance overload members under distinct Python names."""
    static_members = [member for member in members if "static" in _modifiers(member)]
    instance_members = [member for member in members if "static" not in _modifiers(member)]
    if not static_members or not instance_members:
        return []
    canonical_name = member_python_name(members[0])
    static_name = static_instance_collision_static_python_name(canonical_name)
    own_instance_zero, own_static_zero = static_instance_collision_zero_arg_names(members, cfg)
    instance_zero_arg = set(static_instance_instance_zero_arg_names or ()) | set(own_instance_zero)
    static_zero_arg = set(static_instance_static_zero_arg_names or ()) | set(own_static_zero)
    context = _OverloadContext(
        name=canonical_name,
        cfg=cfg,
        diagnostics=diagnostics,
        containing_class_name=containing_class_name,
        class_fields=class_fields,
        class_field_types=dict(class_field_types),
        class_field_java_types=dict(class_field_java_types),
        declared_type_fields=dict(declared_type_fields),
        declared_type_java_fields=dict(declared_type_java_fields),
        class_methods=class_methods,
        class_static_methods=class_static_methods,
        enclosing_static_dispatch=dict(enclosing_static_dispatch),
        class_method_return_types=dict(class_method_return_types),
        class_method_params={},
        static_field_aliases=dict(static_field_aliases),
        static_method_imports=dict(static_method_imports),
        static_member_bindings=dict(static_member_bindings),
        name_resolver=name_resolver,
        pre_body_lines=[],
        extra_params=[],
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer,
        nested_class_names=nested_class_names,
        static_instance_static_aliases=dict(static_instance_static_aliases),
        module_static_instance_static_aliases=dict(module_static_instance_static_aliases),
        static_instance_instance_zero_arg_names=instance_zero_arg,
        static_instance_static_zero_arg_names=static_zero_arg,
        python_name_override=None,
    )
    return _emit_static_instance_split_groups(
        members,
        static_members=static_members,
        instance_members=instance_members,
        static_name=static_name,
        context=context,
    )


def _emit_static_instance_split_groups(
    members: list[JavaNode],
    *,
    static_members: list[JavaNode],
    instance_members: list[JavaNode],
    static_name: str,
    context: _OverloadContext,
) -> list[str]:
    lines = [
        "    # static/instance overload split: static members use "
        f"{static_name!r} to preserve both Java overload bodies",
    ]
    if len(static_members) == 1 and len(instance_members) == 1:
        lines.extend(
            static_instance_overload_stubs(
                members,
                canonical_name=context.name,
                static_name=static_name,
                cfg=context.cfg,
                diagnostics=context.diagnostics,
            ),
        )

    emitted_static = False
    emitted_instance = False
    for member in members:
        is_static = "static" in _modifiers(member)
        if is_static and emitted_static:
            continue
        if not is_static and emitted_instance:
            continue

        member_docstring = context.docstring_lines if member is members[0] else None
        if is_static:
            lines.extend(
                _emit_static_instance_member_group(
                    static_members,
                    context=context,
                    docstring_lines=member_docstring,
                    python_name_override=static_name,
                ),
            )
            emitted_static = True
        else:
            lines.extend(
                _emit_static_instance_member_group(
                    instance_members,
                    context=context,
                    docstring_lines=member_docstring,
                    python_name_override=None,
                ),
            )
            emitted_instance = True

        if not (emitted_static and emitted_instance) and member is not members[-1]:
            lines.append("")

    return lines


def _static_instance_translation_context(context: _OverloadContext) -> TranslationContext:
    return TranslationContext(
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        class_fields=context.class_fields,
        class_field_types=dict(context.class_field_types),
        class_field_java_types=dict(context.class_field_java_types),
        declared_type_fields=dict(context.declared_type_fields),
        declared_type_java_fields=dict(context.declared_type_java_fields),
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=dict(context.enclosing_static_dispatch),
        class_method_return_types=dict(context.class_method_return_types),
        static_field_aliases=dict(context.static_field_aliases),
        static_method_imports=dict(context.static_method_imports),
        static_member_bindings=dict(context.static_member_bindings),
        name_resolver=context.name_resolver,
        allow_local_helpers=True,
        class_state=context.class_state,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        containing_class_name=context.containing_class_name,
        nested_class_names=context.nested_class_names,
        static_instance_static_aliases=dict(context.static_instance_static_aliases),
        module_static_instance_static_aliases=dict(
            context.module_static_instance_static_aliases,
        ),
        static_instance_instance_zero_arg_names=context.static_instance_instance_zero_arg_names,
        static_instance_static_zero_arg_names=context.static_instance_static_zero_arg_names,
    )


def _emit_static_instance_member_group(
    members: list[JavaNode],
    *,
    context: _OverloadContext,
    docstring_lines: list[str] | None,
    python_name_override: str | None,
) -> list[str]:
    if len(members) == 1:
        return translate_method(
            members[0],
            _static_instance_translation_context(context),
            python_name_override=python_name_override,
            supported_reason="translated static/instance overload split",
            docstring_lines=docstring_lines,
        )
    return translate_overloaded_members(
        members,
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        containing_class_name=context.containing_class_name,
        class_fields=context.class_fields,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        class_method_return_types=context.class_method_return_types,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        name_resolver=context.name_resolver,
        pre_body_lines=[],
        class_state=context.class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        nested_class_names=context.nested_class_names,
        static_instance_static_aliases=context.static_instance_static_aliases,
        static_instance_instance_zero_arg_names=context.static_instance_instance_zero_arg_names,
        static_instance_static_zero_arg_names=context.static_instance_static_zero_arg_names,
        python_name_override=python_name_override,
    )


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
    context = _prepare_overload_context(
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
        extra_params=extra_params,
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer,
        nested_class_names=nested_class_names,
        static_instance_static_aliases=static_instance_static_aliases,
        module_static_instance_static_aliases=module_static_instance_static_aliases,
        static_instance_instance_zero_arg_names=static_instance_instance_zero_arg_names,
        static_instance_static_zero_arg_names=static_instance_static_zero_arg_names,
        python_name_override=python_name_override,
    )
    _record_overload_annotation_diagnostics(members, context)
    classification = classify_overload_group(members, cfg)
    for strategy in (
        _try_static_instance_collision_split,
        _try_merged_overload,
        _try_value_dispatch_overload,
        _try_runtime_dispatch_overload,
    ):
        lines = strategy(members, context, classification)
        if lines is not None:
            return lines
    return _manual_dispatch_overload(members, context, classification)


def _prepare_overload_context(
    members: list[JavaNode],
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    containing_class_name: str,
    class_fields: set[str],
    class_field_types: dict[str, str] | None,
    class_field_java_types: dict[str, str] | None,
    declared_type_fields: dict[str, dict[str, str]] | None,
    declared_type_java_fields: dict[str, dict[str, str]] | None,
    class_methods: set[str] | None,
    class_static_methods: set[str] | None,
    enclosing_static_dispatch: dict[str, str] | None,
    class_method_return_types: dict[str, str] | None,
    class_method_params: dict[str, tuple[tuple[ParameterInfo, ...], ...]] | None,
    static_field_aliases: dict[str, str] | None,
    static_method_imports: dict[str, str] | None,
    static_member_bindings: dict[str, JavaMemberBinding] | None,
    name_resolver: NameResolver | None,
    pre_body_lines: list[str],
    extra_params: list[ParameterInfo] | None,
    class_state: ClassTranslationState | None,
    docstring_lines: list[str] | None,
    inner_class_names_requiring_outer: set[str] | None,
    nested_class_names: set[str] | None,
    static_instance_static_aliases: dict[str, str] | None,
    module_static_instance_static_aliases: dict[str, dict[str, str]] | None,
    static_instance_instance_zero_arg_names: set[str] | None,
    static_instance_static_zero_arg_names: set[str] | None,
    python_name_override: str | None,
) -> _OverloadContext:
    return _OverloadContext(
        name=python_name_override or member_python_name(members[0]),
        cfg=cfg,
        diagnostics=diagnostics,
        containing_class_name=containing_class_name,
        class_fields=class_fields,
        class_field_types=class_field_types or {f: "object" for f in class_fields},
        class_field_java_types=class_field_java_types or {},
        declared_type_fields=declared_type_fields or {},
        declared_type_java_fields=declared_type_java_fields or {},
        class_methods=class_methods or set(),
        class_static_methods=class_static_methods or set(),
        enclosing_static_dispatch=dict(enclosing_static_dispatch or {}),
        class_method_return_types=dict(class_method_return_types or {}),
        class_method_params=dict(class_method_params or {}),
        static_field_aliases=static_field_aliases or {},
        static_method_imports=static_method_imports or {},
        static_member_bindings=static_member_bindings or {},
        name_resolver=name_resolver or NameResolver.empty(),
        pre_body_lines=pre_body_lines,
        extra_params=extra_params or [],
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer or set(),
        nested_class_names=nested_class_names or set(),
        static_instance_static_aliases=dict(static_instance_static_aliases or {}),
        module_static_instance_static_aliases=dict(module_static_instance_static_aliases or {}),
        static_instance_instance_zero_arg_names=set(
            static_instance_instance_zero_arg_names or (),
        ),
        static_instance_static_zero_arg_names=set(static_instance_static_zero_arg_names or ()),
        python_name_override=python_name_override,
    )


def _record_overload_annotation_diagnostics(
    members: list[JavaNode],
    context: _OverloadContext,
) -> None:
    for member in members:
        target_kind = "constructor" if member.type == "constructor_declaration" else "method"
        record_annotation_diagnostics(
            member,
            context.cfg,
            context.diagnostics,
            target_kind=target_kind,
            target_name=member_python_name(member),
        )


def _try_static_instance_collision_split(
    members: list[JavaNode],
    context: _OverloadContext,
    classification: OverloadClassification,
) -> list[str] | None:
    if (
        classification.kind is not OverloadKind.STATIC_INSTANCE_COLLISION
        or context.python_name_override is not None
    ):
        return None
    return _emit_static_instance_collision_split(
        members,
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        containing_class_name=context.containing_class_name,
        class_fields=context.class_fields,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        class_method_return_types=context.class_method_return_types,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
        class_state=context.class_state,
        docstring_lines=context.docstring_lines,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        nested_class_names=context.nested_class_names,
        static_instance_static_aliases=context.static_instance_static_aliases,
        module_static_instance_static_aliases=context.module_static_instance_static_aliases,
        static_instance_instance_zero_arg_names=(context.static_instance_instance_zero_arg_names),
        static_instance_static_zero_arg_names=context.static_instance_static_zero_arg_names,
    )


def _try_merged_overload(
    members: list[JavaNode],
    context: _OverloadContext,
    _classification: OverloadClassification,
) -> list[str] | None:
    if members[0].type == "constructor_declaration":
        return merged_constructor_overload(
            members,
            cfg=context.cfg,
            diagnostics=context.diagnostics,
            containing_class_name=context.containing_class_name,
            class_fields=context.class_fields,
            class_field_types=context.class_field_types,
            class_field_java_types=context.class_field_java_types,
            declared_type_fields=context.declared_type_fields,
            declared_type_java_fields=context.declared_type_java_fields,
            class_methods=context.class_methods,
            class_static_methods=context.class_static_methods,
            enclosing_static_dispatch=context.enclosing_static_dispatch,
            class_method_return_types=context.class_method_return_types,
            static_field_aliases=context.static_field_aliases,
            static_method_imports=context.static_method_imports,
            static_member_bindings=context.static_member_bindings,
            name_resolver=context.name_resolver,
            pre_body_lines=context.pre_body_lines,
            extra_params=context.extra_params,
            class_state=context.class_state,
            docstring_lines=context.docstring_lines,
            inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
            nested_class_names=context.nested_class_names,
        )
    return _try_merged_method_overload(members, context)


def _try_merged_method_overload(
    members: list[JavaNode],
    context: _OverloadContext,
) -> list[str] | None:
    merged = merged_method_overload(
        members,
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        containing_class_name=context.containing_class_name,
        class_fields=context.class_fields,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        class_method_return_types=context.class_method_return_types,
        class_method_params=context.class_method_params,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
        class_state=context.class_state,
        docstring_lines=context.docstring_lines,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        nested_class_names=context.nested_class_names,
        python_name_override=context.python_name_override,
        module_static_instance_static_aliases=context.module_static_instance_static_aliases,
    )
    if merged is not None:
        return merged
    return merged_forwarding_method_overload(
        members,
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        containing_class_name=context.containing_class_name,
        class_fields=context.class_fields,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        class_method_return_types=context.class_method_return_types,
        class_method_params=context.class_method_params,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
        docstring_lines=context.docstring_lines,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        nested_class_names=context.nested_class_names,
        python_name_override=context.python_name_override,
        module_static_instance_static_aliases=context.module_static_instance_static_aliases,
    )


def _try_value_dispatch_overload(
    members: list[JavaNode],
    context: _OverloadContext,
    classification: OverloadClassification,
) -> list[str] | None:
    if classification.kind not in {
        OverloadKind.VALUE_DISPATCH_SAFE,
        OverloadKind.VALUE_DISPATCH_VARARGS_SAFE,
    }:
        return None
    return value_dispatch_overload(
        members,
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        containing_class_name=context.containing_class_name,
        class_fields=context.class_fields,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        class_method_return_types=context.class_method_return_types,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
        class_state=context.class_state,
        docstring_lines=context.docstring_lines,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        nested_class_names=context.nested_class_names,
        python_name_override=context.python_name_override,
        static_instance_static_aliases=context.static_instance_static_aliases,
        module_static_instance_static_aliases=context.module_static_instance_static_aliases,
    )


def _try_runtime_dispatch_overload(
    members: list[JavaNode],
    context: _OverloadContext,
    _classification: OverloadClassification,
) -> list[str] | None:
    deduped_members = deduplicate_same_body_erased_sig(members, context.cfg)
    dispatched = dispatch_overload_members(
        deduped_members if deduped_members is not None else members,
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        containing_class_name=context.containing_class_name,
        class_fields=context.class_fields,
        class_field_types=context.class_field_types,
        class_field_java_types=context.class_field_java_types,
        declared_type_fields=context.declared_type_fields,
        declared_type_java_fields=context.declared_type_java_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        class_method_return_types=context.class_method_return_types,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
        pre_body_lines=context.pre_body_lines,
        extra_params=context.extra_params,
        class_state=context.class_state,
        docstring_lines=context.docstring_lines,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
        nested_class_names=context.nested_class_names,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        python_name_override=context.python_name_override,
        static_instance_static_aliases=context.static_instance_static_aliases,
        module_static_instance_static_aliases=context.module_static_instance_static_aliases,
    )
    if dispatched is not None and deduped_members is not None:
        _record_deduplicated_overload_members(members, deduped_members, context)
    return dispatched


def _record_deduplicated_overload_members(
    members: list[JavaNode],
    deduped_members: list[JavaNode],
    context: _OverloadContext,
) -> None:
    deduped_ids = {id(member) for member in deduped_members}
    for member in members:
        if id(member) not in deduped_ids:
            context.diagnostics.record(
                member,
                supported=True,
                reason="deduplicated same-body erased-signature overload",
            )


def _manual_dispatch_overload(
    members: list[JavaNode],
    context: _OverloadContext,
    classification: OverloadClassification,
) -> list[str]:
    manual_reason = _manual_dispatch_reason(context.name, classification)
    manual_category = (
        "unsafe_numeric_width_boundary"
        if _numeric_width_boundary_note(classification.java_type_shape_signatures)
        else "overload_erasure_collision"
    )
    manual_facts = {
        "method": context.name,
        "erased": _format_signature_set(classification.erased_signatures),
        "java_shapes": _format_signature_set(classification.java_type_shape_signatures),
    }
    lines = overload_stubs(members, context.cfg, context.diagnostics)
    branch_targets = overload_call_targets_for_group(
        members,
        context.cfg,
        python_name_override=context.name,
    )
    if branch_targets:
        lines.extend(
            _manual_overload_branch_helpers(
                members,
                branch_targets,
                cfg=context.cfg,
                diagnostics=context.diagnostics,
                containing_class_name=context.containing_class_name,
                class_fields=context.class_fields,
                class_field_types=context.class_field_types,
                class_field_java_types=context.class_field_java_types,
                declared_type_fields=context.declared_type_fields,
                declared_type_java_fields=context.declared_type_java_fields,
                class_methods=context.class_methods,
                class_static_methods=context.class_static_methods,
                enclosing_static_dispatch=context.enclosing_static_dispatch,
                class_method_return_types=context.class_method_return_types,
                static_field_aliases=context.static_field_aliases,
                static_method_imports=context.static_method_imports,
                static_member_bindings=context.static_member_bindings,
                name_resolver=context.name_resolver,
                class_state=context.class_state,
                inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
                nested_class_names=context.nested_class_names,
            ),
        )
    fallback_return = "None" if members[0].type == "constructor_declaration" else "object"
    is_static = "static" in _modifiers(members[0])
    fallback_params = "*args: object" if is_static else "self, *args: object"
    if branch_targets:
        char_dispatch = _manual_char_string_erasure_dispatcher(
            members, branch_targets, context, is_static=is_static, return_type=fallback_return
        )
        if char_dispatch is not None:
            for member in members:
                context.diagnostics.record(
                    member,
                    supported=True,
                    reason="translated char/String erasure overload via helper dispatch",
                )
            lines.extend(char_dispatch)
            return lines
        if _has_body_backed_numeric_width_helpers(classification, branch_targets):
            lines.extend(
                _manual_numeric_width_fallback(
                    members,
                    context,
                    is_static=is_static,
                    fallback_params=fallback_params,
                    fallback_return=fallback_return,
                    manual_reason=manual_reason,
                    manual_category=manual_category,
                    manual_facts=manual_facts,
                ),
            )
            return lines
    for member in members:
        context.diagnostics.record(
            member,
            supported=False,
            reason=manual_reason,
            category=manual_category,
            facts=manual_facts,
        )
    if is_static:
        lines.append("    @staticmethod")
    lines.append(f"    def {context.name}({fallback_params}) -> {fallback_return}:")
    if context.docstring_lines:
        lines.extend(context.docstring_lines)
        lines.append("")
    signatures = "; ".join(readable_signature(member, context.cfg) for member in members)
    lines.append(
        f"        # TODO(j2py): overloaded method {context.name} requires manual dispatch "
        f"for signatures: {signatures}",
    )
    lines.append(f"        # {manual_reason}")
    lines.append('        raise NotImplementedError("j2py overload dispatch required")')
    return lines


def _manual_numeric_width_fallback(
    members: list[JavaNode],
    context: _OverloadContext,
    *,
    is_static: bool,
    fallback_params: str,
    fallback_return: str,
    manual_reason: str,
    manual_category: str,
    manual_facts: dict[str, str],
) -> list[str]:
    for member in members:
        context.diagnostics.record(
            member,
            supported=True,
            reason="translated numeric-width overload body with ambiguous public dispatch",
            category=manual_category,
            facts=manual_facts,
        )
        context.diagnostics.warn(
            member,
            reason=manual_reason,
            category=manual_category,
            facts=manual_facts,
        )
    lines: list[str] = []
    if is_static:
        lines.append("    @staticmethod")
    lines.append(f"    def {context.name}({fallback_params}) -> {fallback_return}:")
    if context.docstring_lines:
        lines.extend(context.docstring_lines)
        lines.append("")
    lines.append(
        f"        # j2py warning: overloaded method {context.name} has source-proven body helpers.",
    )
    lines.append(
        "        # Direct Python calls cannot distinguish Java numeric widths that erase to int.",
    )
    lines.append(f'        raise TypeError("{context.name} overload dispatch is ambiguous")')
    return lines


def _has_body_backed_numeric_width_helpers(
    classification: OverloadClassification,
    branch_targets: list[JavaOverloadCallTarget],
) -> bool:
    """Whether every unsafe numeric-width branch has a translated helper body."""
    if not branch_targets:
        return False
    if not _numeric_width_boundary_note(classification.java_type_shape_signatures):
        return False
    return len(branch_targets) == len(classification.java_type_shape_signatures)


def _manual_overload_branch_helpers(
    members: list[JavaNode],
    targets: list[JavaOverloadCallTarget],
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    containing_class_name: str,
    class_fields: set[str],
    class_field_types: dict[str, str],
    class_field_java_types: dict[str, str],
    declared_type_fields: dict[str, dict[str, str]],
    declared_type_java_fields: dict[str, dict[str, str]],
    class_methods: set[str],
    class_static_methods: set[str],
    enclosing_static_dispatch: dict[str, str],
    class_method_return_types: dict[str, str],
    static_field_aliases: dict[str, str],
    static_method_imports: dict[str, str],
    static_member_bindings: dict[str, JavaMemberBinding],
    name_resolver: NameResolver,
    class_state: ClassTranslationState | None,
    inner_class_names_requiring_outer: set[str],
    nested_class_names: set[str],
) -> list[str]:
    lines: list[str] = []
    target_map = {targets[0].member: list(targets)}
    for member, target in zip(members, targets, strict=True):
        lines.append("")
        ctx = TranslationContext(
            cfg=cfg,
            diagnostics=diagnostics,
            class_fields=class_fields,
            class_field_types=dict(class_field_types),
            class_field_java_types=dict(class_field_java_types),
            declared_type_fields=dict(declared_type_fields),
            declared_type_java_fields=dict(declared_type_java_fields),
            class_methods=class_methods,
            class_static_methods=class_static_methods,
            enclosing_static_dispatch=dict(enclosing_static_dispatch),
            class_method_return_types=dict(class_method_return_types),
            static_field_aliases=dict(static_field_aliases),
            static_method_imports=dict(static_method_imports),
            static_member_bindings=dict(static_member_bindings),
            overload_call_targets=target_map,
            name_resolver=name_resolver,
            allow_local_helpers=True,
            class_state=class_state,
            inner_class_names_requiring_outer=inner_class_names_requiring_outer,
            containing_class_name=containing_class_name,
            nested_class_names=nested_class_names,
        )
        lines.extend(
            translate_method(
                member,
                ctx,
                python_name_override=target.helper_name,
                supported_reason="translated body-backed overload branch",
            ),
        )
    if lines:
        lines.append("")
    return lines


def _manual_dispatch_reason(name: str, classification: OverloadClassification) -> str:
    details = [
        f"erased={_format_signature_set(classification.erased_signatures)}",
        f"java_shapes={_format_signature_set(classification.java_type_shape_signatures)}",
    ]
    boundary = _numeric_width_boundary_note(classification.java_type_shape_signatures)
    if boundary:
        details.append(boundary)
    return f"overloaded method {name} requires manual dispatch [{' | '.join(details)}]"


def _manual_char_string_erasure_dispatcher(
    members: list[JavaNode],
    targets: list[JavaOverloadCallTarget],
    context: _OverloadContext,
    *,
    is_static: bool,
    return_type: str,
) -> list[str] | None:
    """Route char/Character/String erasure collisions through emitted helpers."""
    if len(members) != len(targets):
        return None
    params_by_member = [parameter_infos(member, context.cfg) for member in members]
    if any(any(param.is_spread for param in params) for params in params_by_member):
        return None
    if not _is_char_string_erasure_group(params_by_member):
        return None
    if not _character_wrappers_are_reviewable(members, params_by_member):
        return None

    if any(
        param.java_type.rsplit(".", 1)[-1] in {"char", "Character"}
        for params in params_by_member
        for param in params
    ):
        context.diagnostics.imports.need_line("from j2py_runtime import _j2py_is_char")

    name = context.name
    entries = list(zip(members, targets, params_by_member, strict=True))
    lines: list[str] = []
    if is_static:
        lines.append(
            "    @staticmethod  # type: ignore[misc]  # positional dispatcher for named stubs"
        )
        signature = f"def {name}(*args: object) -> {return_type}:"
    else:
        signature = f"def {name}(self, *args: object) -> {return_type}:"
    lines.append(f"    {signature}")
    indent = "        "
    emitted = False
    for arity in sorted({len(params) for _, _, params in entries}):
        arity_entries = [entry for entry in entries if len(entry[2]) == arity]
        null_entry = _nullable_reference_entry(arity_entries)
        if null_entry is not None:
            _, target, params = null_entry
            condition = _char_erasure_condition(params, nullable=True, require_none=True)
            if condition is not None:
                helper_call = _helper_call(
                    target,
                    params,
                    is_static=is_static,
                    owner=context.containing_class_name,
                )
                lines.append(f"{indent}if {condition}:")
                lines.append(f"{indent}    return {helper_call}")
                emitted = True
        for _, target, params in sorted(
            arity_entries,
            key=lambda entry: _char_erasure_specificity(entry[2]),
            reverse=True,
        ):
            condition = _char_erasure_condition(params, nullable=False, require_none=False)
            if condition is None:
                return None
            helper_call = _helper_call(
                target,
                params,
                is_static=is_static,
                owner=context.containing_class_name,
            )
            lines.append(f"{indent}if {condition}:")
            lines.append(f"{indent}    return {helper_call}")
            emitted = True
    if not emitted:
        return None
    lines.append(f'{indent}raise TypeError("{name} overload dispatch failed")')
    return lines


def _is_char_string_erasure_group(params_by_member: list[list[ParameterInfo]]) -> bool:
    saw_erased_collision = False
    by_arity: dict[int, set[tuple[str, ...]]] = {}
    for params in params_by_member:
        signature: list[str] = []
        for param in params:
            simple = param.java_type.rsplit(".", 1)[-1]
            if simple in {"char", "Character", "String"}:
                signature.append("str")
            elif simple in {"int", "Integer"}:
                signature.append("int")
            else:
                return False
        signatures = by_arity.setdefault(len(params), set())
        current = tuple(signature)
        if current in signatures:
            saw_erased_collision = True
        signatures.add(current)
    return saw_erased_collision


def _character_wrappers_are_reviewable(
    members: list[JavaNode],
    params_by_member: list[list[ParameterInfo]],
) -> bool:
    for member, params in zip(members, params_by_member, strict=True):
        if not any(param.java_type.rsplit(".", 1)[-1] == "Character" for param in params):
            continue
        body = member.child_by_field("body")
        text = body.text if body is not None else ""
        if "charValue()" not in text and "requireNonNull" not in text and "toChar(" not in text:
            return False
    return True


def _nullable_reference_entry(
    entries: list[tuple[JavaNode, JavaOverloadCallTarget, list[ParameterInfo]]],
) -> tuple[JavaNode, JavaOverloadCallTarget, list[ParameterInfo]] | None:
    for simple_name in ("Character", "String"):
        for entry in entries:
            if any(param.java_type.rsplit(".", 1)[-1] == simple_name for param in entry[2]):
                return entry
    return None


def _char_erasure_condition(
    params: list[ParameterInfo],
    *,
    nullable: bool,
    require_none: bool,
) -> str | None:
    if require_none and nullable and len(params) == 1:
        # The caller has already selected the single nullable reference.
        return "len(args) == 1 and args[0] is None"
    parts = [f"len(args) == {len(params)}"]
    none_checks: list[str] = []
    for index, param in enumerate(params):
        simple = param.java_type.rsplit(".", 1)[-1]
        arg = f"args[{index}]"
        if simple in {"char", "Character"}:
            check = f"_j2py_is_char({arg})"
            if simple == "Character" and nullable:
                parts.append(f"({arg} is None or {check})")
                none_checks.append(f"{arg} is None")
            else:
                parts.append(check)
        elif simple == "String":
            if nullable:
                parts.append(f"({arg} is None or isinstance({arg}, str))")
                none_checks.append(f"{arg} is None")
            else:
                parts.append(f"isinstance({arg}, str)")
        elif simple in {"int", "Integer"}:
            parts.append(f"isinstance({arg}, int) and not isinstance({arg}, bool)")
        else:
            return None
    if require_none:
        if not none_checks:
            return None
        parts.append("(" + " or ".join(none_checks) + ")")
    return " and ".join(parts)


def _char_erasure_specificity(params: list[ParameterInfo]) -> tuple[int, int]:
    score = 0
    for param in params:
        simple = param.java_type.rsplit(".", 1)[-1]
        if simple == "char":
            score += 30
        elif simple == "Character":
            score += 20
        elif simple == "String":
            score += 10
        else:
            score += 5
    return (score, len(params))


def _helper_call(
    target: JavaOverloadCallTarget,
    params: list[ParameterInfo],
    *,
    is_static: bool,
    owner: str,
) -> str:
    args = ", ".join(f"args[{index}]" for index in range(len(params)))
    if is_static:
        return f"{owner}.{target.helper_name}({args})"
    return f"self.{target.helper_name}({args})"


def _format_signature_set(signatures: tuple[tuple[str, ...], ...]) -> str:
    if not signatures:
        return "()"
    return "|".join("(" + ", ".join(signature) + ")" for signature in signatures)


def _numeric_width_boundary_note(
    java_shapes: tuple[tuple[str, ...], ...],
) -> str:
    if not java_shapes:
        return ""
    by_position: dict[int, set[str]] = {}
    by_position_erasure: dict[int, set[str]] = {}
    for signature in java_shapes:
        for index, shape in enumerate(signature):
            category, _, rest = shape.partition(":")
            simple, _, erasure = rest.partition("->")
            if category != "numeric" or not simple or not erasure:
                continue
            by_position.setdefault(index, set()).add(simple)
            by_position_erasure.setdefault(index, set()).add(erasure.split("[", 1)[0])
    for index, simples in by_position.items():
        if len(simples) > 1 and by_position_erasure.get(index) == {"int"}:
            return "note=Java numeric widths erase to one Python runtime int"
    return ""
