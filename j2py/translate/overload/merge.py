"""Default-parameter and forwarding overload merge helpers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from j2py.config.loader import TranslationConfig
from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_types import bind_annotation_type_names
from j2py.translate.classes.members import constructor_prologue, member_python_name
from j2py.translate.classes.methods import (
    _IMMUTABLE_LITERAL_NODES,
    method_body,
    parameter_infos,
    register_param,
)
from j2py.translate.classes.methods import return_type as method_return_type
from j2py.translate.classes.methods import signature as render_method_signature
from j2py.translate.classes.model import ParameterInfo, _modifiers
from j2py.translate.diagnostics import (
    ClassTranslationState,
    TranslationContext,
    TranslationDiagnostics,
)
from j2py.translate.expr.facade import translate_expression
from j2py.translate.member_resolution import JavaMemberBinding
from j2py.translate.name_resolution import NameResolver
from j2py.translate.node_utils import first_child_by_type
from j2py.translate.overload.equivalence import (
    comparison_body_form,
    member_body_equivalence_key,
    member_body_preference_score,
)
from j2py.translate.overload.signatures import overload_stubs, union_types
from j2py.translate.stmt.facade import translate_body


@dataclass(frozen=True)
class OverloadForward:
    """One member of an overload group with its forwarded argument nodes, if any."""

    member: JavaNode
    params: list[ParameterInfo]
    forwarded: list[JavaNode] | None


@dataclass(frozen=True)
class _MergedDefault:
    text: str
    is_literal: bool


@dataclass(frozen=True)
class _ConstructorMergeContext:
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
    static_field_aliases: dict[str, str]
    static_method_imports: dict[str, str]
    static_member_bindings: dict[str, JavaMemberBinding] | None
    name_resolver: NameResolver
    pre_body_lines: list[str]
    extra_params: list[ParameterInfo]
    class_state: ClassTranslationState | None
    docstring_lines: list[str] | None
    inner_class_names_requiring_outer: set[str] | None
    nested_class_names: set[str] | None


@dataclass(frozen=True)
class _ResolvedConstructorDefaults:
    impl: OverloadForward
    defaults_by_position: dict[int, _MergedDefault]
    diagnostics: TranslationDiagnostics


@dataclass(frozen=True)
class _MethodMergeContext:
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
    static_member_bindings: dict[str, JavaMemberBinding] | None
    name_resolver: NameResolver
    class_state: ClassTranslationState | None
    docstring_lines: list[str] | None
    inner_class_names_requiring_outer: set[str] | None
    nested_class_names: set[str] | None
    python_name_override: str | None
    module_static_instance_static_aliases: dict[str, dict[str, str]] | None


@dataclass(frozen=True)
class _ResolvedForwardingMethod:
    impl: OverloadForward
    defaults_by_position: dict[int, _MergedDefault]
    diagnostics: TranslationDiagnostics
    pass_through_forwarding: bool


@dataclass(frozen=True)
class _EquivalentMethodPlan:
    impl_member: JavaNode
    merged_params: list[ParameterInfo]
    return_type: str
    name: str
    is_static: bool


def _bind_param_annotations(
    params: list[ParameterInfo],
    ctx: TranslationContext,
) -> list[ParameterInfo]:
    return [
        ParameterInfo(
            raw_name=param.raw_name,
            py_name=param.py_name,
            py_type=bind_annotation_type_names(param.py_type, ctx),
            java_type=param.java_type,
            is_spread=param.is_spread,
            py_annotations=param.py_annotations,
        )
        for param in params
    ]


def _constant_python_name(name: str) -> Callable[[JavaNode], str]:
    def python_name_for_member(_member: JavaNode) -> str:
        return name

    return python_name_for_member


def merged_constructor_overload(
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
    static_member_bindings: dict[str, JavaMemberBinding] | None,
    name_resolver: NameResolver,
    pre_body_lines: list[str],
    extra_params: list[ParameterInfo],
    class_state: ClassTranslationState | None = None,
    docstring_lines: list[str] | None = None,
    inner_class_names_requiring_outer: set[str] | None = None,
    nested_class_names: set[str] | None = None,
) -> list[str] | None:
    """Merge constructor overloads that can be represented by Python defaults."""
    context = _ConstructorMergeContext(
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
    )
    merged_shape = _try_shape_merged_constructor(members, context)
    if merged_shape is not None:
        return merged_shape

    resolved = _resolve_defaulted_constructor(members, context)
    if resolved is None:
        return None
    return _emit_defaulted_constructor(members, resolved, context)


def _try_shape_merged_constructor(
    members: list[JavaNode],
    context: _ConstructorMergeContext,
) -> list[str] | None:
    for merger in (
        _merged_super_constructor_overload,
        _merged_equivalent_constructor_overload,
    ):
        merged = merger(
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
            pre_body_lines=context.pre_body_lines,
            extra_params=context.extra_params,
            class_state=context.class_state,
            docstring_lines=context.docstring_lines,
            inner_class_names_requiring_outer=context.inner_class_names_requiring_outer,
            nested_class_names=context.nested_class_names,
        )
        if merged is not None:
            return merged
    return None


def _resolve_defaulted_constructor(
    members: list[JavaNode],
    context: _ConstructorMergeContext,
) -> _ResolvedConstructorDefaults | None:
    forwards = [
        OverloadForward(
            member,
            parameter_infos(member, context.cfg),
            constructor_forward_args(member),
        )
        for member in members
    ]
    merged = _resolve_overload_defaults(
        forwards,
        context.cfg,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
    )
    if merged is None:
        return None
    impl, defaults_by_position, throwaway_diagnostics = merged
    context.diagnostics.handled.extend(throwaway_diagnostics.handled)
    context.diagnostics.unhandled.extend(throwaway_diagnostics.unhandled)
    context.diagnostics.warnings.extend(throwaway_diagnostics.warnings)

    context.diagnostics.record(
        impl.member,
        supported=True,
        reason="translated overloaded constructor implementation",
    )
    for forward in forwards:
        if forward is not impl:
            context.diagnostics.record(
                forward.member,
                supported=True,
                reason="translated constructor delegation",
            )
    return _ResolvedConstructorDefaults(impl, defaults_by_position, throwaway_diagnostics)


def _constructor_translation_context(
    context: _ConstructorMergeContext,
    params: list[ParameterInfo],
) -> TranslationContext:
    ctx = TranslationContext(
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        class_fields=context.class_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        static_field_aliases=dict(context.static_field_aliases),
        static_method_imports=dict(context.static_method_imports),
        static_member_bindings=dict(context.static_member_bindings or {}),
        name_resolver=context.name_resolver,
        allow_local_helpers=True,
        class_state=context.class_state,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer or set(),
        containing_class_name=context.containing_class_name,
        nested_class_names=context.nested_class_names or set(),
    )
    ctx.class_field_types = dict(context.class_field_types)
    ctx.class_field_java_types = dict(context.class_field_java_types)
    ctx.declared_type_fields = dict(context.declared_type_fields)
    ctx.declared_type_java_fields = dict(context.declared_type_java_fields)
    ctx.class_method_return_types = dict(context.class_method_return_types)
    ctx.in_instance_method = True
    ctx.in_method = True
    for param in context.extra_params:
        register_param(ctx, param)
    for param in params:
        register_param(ctx, param)
    return ctx


def _emit_defaulted_constructor(
    members: list[JavaNode],
    resolved: _ResolvedConstructorDefaults,
    context: _ConstructorMergeContext,
) -> list[str]:
    ctx = _constructor_translation_context(context, resolved.impl.params)

    signature_params, defaults, sentinel_lines = _defaulted_parameters(
        resolved.impl.params,
        resolved.defaults_by_position,
    )
    if any("_j2py_null_varargs" in line for line in sentinel_lines):
        context.diagnostics.imports.need_line("from j2py_runtime import _j2py_null_varargs")
    signature_params = [
        param
        for param in context.extra_params
        if param.raw_name not in {item.raw_name for item in resolved.impl.params}
    ] + signature_params
    if context.cfg.emit_type_hints:
        for param in context.extra_params:
            context.diagnostics.imports.need_type_annotation(param.py_type)

    context.diagnostics.imports.update(resolved.diagnostics.imports)

    signature_params = _bind_param_annotations(signature_params, ctx)
    lines = overload_stubs(members, context.cfg, context.diagnostics, ctx=ctx)
    signature = render_method_signature(
        "__init__",
        signature_params,
        return_type="None",
        include_self=True,
        defaults=defaults,
        emit_type_hints=context.cfg.emit_type_hints,
    )
    lines.append(f"    {signature}:")
    body = method_body(resolved.impl.member)
    pre_body_lines = constructor_prologue(resolved.impl.member, context.pre_body_lines, ctx)
    body_lines = translate_body(body, ctx, indent="        ") if body else ["        pass"]
    if context.docstring_lines:
        lines.extend(context.docstring_lines)
        if sentinel_lines or pre_body_lines or body_lines != ["        pass"]:
            lines.append("")
    lines.extend(sentinel_lines)
    lines.extend(pre_body_lines)

    # Flush block-lambda helpers for the merged constructor implementation
    # (same pattern as the normal method path).
    if ctx.pending_local_helpers:
        for helper in ctx.pending_local_helpers:
            lines.append("")
            lines.extend(helper)

    lines.extend(body_lines)
    return lines


def _merged_equivalent_constructor_overload(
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
    name_resolver: NameResolver,
    pre_body_lines: list[str],
    extra_params: list[ParameterInfo],
    class_state: ClassTranslationState | None = None,
    docstring_lines: list[str] | None = None,
    inner_class_names_requiring_outer: set[str] | None = None,
    nested_class_names: set[str] | None = None,
) -> list[str] | None:
    if any(member.type != "constructor_declaration" for member in members):
        return None
    body_keys = {member_body_equivalence_key(member, cfg) for member in members}
    if len(body_keys) != 1:
        return None
    if all(comparison_body_form(member, cfg) is not None for member in members):
        return None
    param_sets = [parameter_infos(member, cfg) for member in members]
    if not _same_constructor_parameter_shape(param_sets):
        return None
    impl_member = min(members, key=lambda member: member_body_preference_score(member, cfg))
    return _emit_merged_constructor(
        members,
        impl_member=impl_member,
        signature_params=_merged_constructor_parameters(param_sets),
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
        static_field_aliases=static_field_aliases,
        static_method_imports=static_method_imports,
        name_resolver=name_resolver,
        pre_body_lines=pre_body_lines,
        extra_params=extra_params,
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer,
        nested_class_names=nested_class_names,
        implementation_reason="translated overloaded constructor implementation",
        merged_reason="translated equivalent constructor overload",
    )


def _merged_super_constructor_overload(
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
    name_resolver: NameResolver,
    pre_body_lines: list[str],
    extra_params: list[ParameterInfo],
    class_state: ClassTranslationState | None = None,
    docstring_lines: list[str] | None = None,
    inner_class_names_requiring_outer: set[str] | None = None,
    nested_class_names: set[str] | None = None,
) -> list[str] | None:
    if any(member.type != "constructor_declaration" for member in members):
        return None
    forwards = [
        OverloadForward(
            member,
            parameter_infos(member, cfg),
            _constructor_super_forward_args(member),
        )
        for member in members
    ]
    if any(forward.forwarded is None for forward in forwards):
        return None
    param_sets = [forward.params for forward in forwards]
    if not _same_constructor_parameter_shape(param_sets):
        return None
    for forward in forwards:
        own_names = {param.raw_name: index for index, param in enumerate(forward.params)}
        vector = _forward_entries(forward.forwarded or [], own_names)
        if vector is None or len(vector) != len(forward.params):
            return None
        if any(entry != position for position, entry in enumerate(vector)):
            return None
    impl_member = min(
        members,
        key=lambda member: member_body_preference_score(member, cfg),
    )
    return _emit_merged_constructor(
        members,
        impl_member=impl_member,
        signature_params=_merged_constructor_parameters(param_sets),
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
        static_field_aliases=static_field_aliases,
        static_method_imports=static_method_imports,
        name_resolver=name_resolver,
        pre_body_lines=pre_body_lines,
        extra_params=extra_params,
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer,
        nested_class_names=nested_class_names,
        implementation_reason="translated superclass-delegating constructor overload",
        merged_reason="translated superclass-delegating constructor overload",
    )


def _same_constructor_parameter_shape(param_sets: list[list[ParameterInfo]]) -> bool:
    if len({len(params) for params in param_sets}) != 1:
        return False
    if not param_sets or not param_sets[0]:
        return False
    raw_names = [param.raw_name for param in param_sets[0]]
    return all(
        [param.raw_name for param in params] == raw_names
        and [param.is_spread for param in params] == [param.is_spread for param in param_sets[0]]
        for params in param_sets
    )


def _merged_constructor_parameters(
    param_sets: list[list[ParameterInfo]],
) -> list[ParameterInfo]:
    return [
        ParameterInfo(
            raw_name=param_sets[0][index].raw_name,
            py_name=param_sets[0][index].py_name,
            py_type=union_types(params[index].py_type for params in param_sets),
            java_type=param_sets[0][index].java_type,
            is_spread=param_sets[0][index].is_spread,
        )
        for index in range(len(param_sets[0]))
    ]


def _emit_merged_constructor(
    members: list[JavaNode],
    *,
    impl_member: JavaNode,
    signature_params: list[ParameterInfo],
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
    name_resolver: NameResolver,
    pre_body_lines: list[str],
    extra_params: list[ParameterInfo],
    class_state: ClassTranslationState | None,
    docstring_lines: list[str] | None,
    inner_class_names_requiring_outer: set[str] | None,
    nested_class_names: set[str] | None,
    implementation_reason: str,
    merged_reason: str,
) -> list[str]:
    for member in members:
        diagnostics.record(
            member,
            supported=True,
            reason=implementation_reason if member is impl_member else merged_reason,
        )

    ctx = TranslationContext(
        cfg=cfg,
        diagnostics=diagnostics,
        class_fields=class_fields,
        class_methods=class_methods,
        class_static_methods=class_static_methods,
        enclosing_static_dispatch=enclosing_static_dispatch,
        static_field_aliases=dict(static_field_aliases),
        static_method_imports=dict(static_method_imports),
        name_resolver=name_resolver,
        allow_local_helpers=True,
        class_state=class_state,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer or set(),
        containing_class_name=containing_class_name,
        nested_class_names=nested_class_names or set(),
    )
    ctx.class_field_types = dict(class_field_types)
    ctx.class_field_java_types = dict(class_field_java_types)
    ctx.declared_type_fields = dict(declared_type_fields)
    ctx.declared_type_java_fields = dict(declared_type_java_fields)
    ctx.class_method_return_types = dict(class_method_return_types)
    ctx.in_instance_method = True
    ctx.in_method = True
    for param in extra_params:
        register_param(ctx, param)
    for param in signature_params:
        register_param(ctx, param)

    signature_params = [
        param
        for param in extra_params
        if param.raw_name not in {item.raw_name for item in signature_params}
    ] + signature_params
    if cfg.emit_type_hints:
        for param in signature_params:
            diagnostics.imports.need_type_annotation(param.py_type)

    signature_params = _bind_param_annotations(signature_params, ctx)
    lines = overload_stubs(members, cfg, diagnostics, ctx=ctx)
    signature = render_method_signature(
        "__init__",
        signature_params,
        return_type="None",
        include_self=True,
        emit_type_hints=cfg.emit_type_hints,
    )
    lines.append(f"    {signature}:")
    body = method_body(impl_member)
    pre_body_lines = constructor_prologue(impl_member, pre_body_lines, ctx)
    body_lines = translate_body(body, ctx, indent="        ") if body else ["        pass"]
    if docstring_lines:
        lines.extend(docstring_lines)
        if pre_body_lines or body_lines != ["        pass"]:
            lines.append("")
    lines.extend(pre_body_lines)
    if ctx.pending_local_helpers:
        for helper in ctx.pending_local_helpers:
            lines.append("")
            lines.extend(helper)
    lines.extend(body_lines)
    return lines


def merged_forwarding_method_overload(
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
    class_method_params: dict[str, tuple[tuple[ParameterInfo, ...], ...]],
    static_field_aliases: dict[str, str],
    static_method_imports: dict[str, str],
    static_member_bindings: dict[str, JavaMemberBinding] | None,
    name_resolver: NameResolver,
    docstring_lines: list[str] | None = None,
    inner_class_names_requiring_outer: set[str] | None = None,
    nested_class_names: set[str] | None = None,
    python_name_override: str | None = None,
    module_static_instance_static_aliases: dict[str, dict[str, str]] | None = None,
) -> list[str] | None:
    """Merge builder-style overloads where shorter ones forward to the longest one."""
    context = _MethodMergeContext(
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
        class_state=None,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer,
        nested_class_names=nested_class_names,
        python_name_override=python_name_override,
        module_static_instance_static_aliases=module_static_instance_static_aliases,
    )
    is_static = _method_group_static_kind(members)
    if is_static is None:
        return None
    resolved = _resolve_forwarding_method(members, context)
    if resolved is None or method_body(resolved.impl.member) is None:
        return None
    _record_forwarding_method_diagnostics(members, resolved, context)
    return _emit_forwarding_method(members, resolved, context, is_static=is_static)


def _method_group_static_kind(members: list[JavaNode]) -> bool | None:
    if any(member.type != "method_declaration" for member in members):
        return None
    is_static = "static" in _modifiers(members[0])
    if any(("static" in _modifiers(member)) != is_static for member in members):
        return None
    return is_static


def _resolve_forwarding_method(
    members: list[JavaNode],
    context: _MethodMergeContext,
) -> _ResolvedForwardingMethod | None:
    forwards = [
        OverloadForward(
            member,
            parameter_infos(member, context.cfg),
            method_forward_args(member),
        )
        for member in members
    ]
    merged = _resolve_overload_defaults(
        forwards,
        context.cfg,
        static_field_aliases=context.static_field_aliases,
        static_method_imports=context.static_method_imports,
        static_member_bindings=context.static_member_bindings,
        name_resolver=context.name_resolver,
    )
    if merged is not None:
        impl, defaults_by_position, throwaway_diagnostics = merged
        return _ResolvedForwardingMethod(
            impl,
            defaults_by_position,
            throwaway_diagnostics,
            False,
        )
    pass_through_impl = resolve_pass_through_forwarding(forwards)
    if pass_through_impl is None:
        return None
    return _ResolvedForwardingMethod(pass_through_impl, {}, TranslationDiagnostics(), True)


def _record_forwarding_method_diagnostics(
    members: list[JavaNode],
    resolved: _ResolvedForwardingMethod,
    context: _MethodMergeContext,
) -> None:
    context.diagnostics.handled.extend(resolved.diagnostics.handled)
    context.diagnostics.unhandled.extend(resolved.diagnostics.unhandled)
    context.diagnostics.warnings.extend(resolved.diagnostics.warnings)
    context.diagnostics.record(
        resolved.impl.member,
        supported=True,
        reason="translated overloaded method implementation",
    )
    for member in members:
        if member is not resolved.impl.member:
            context.diagnostics.record(
                member,
                supported=True,
                reason=(
                    "translated pass-through forwarding method overload"
                    if resolved.pass_through_forwarding
                    else "translated forwarding method overload"
                ),
            )


def _method_translation_context(
    context: _MethodMergeContext,
    *,
    is_static: bool,
    params: list[ParameterInfo],
) -> TranslationContext:
    ctx = TranslationContext(
        cfg=context.cfg,
        diagnostics=context.diagnostics,
        class_fields=context.class_fields,
        class_methods=context.class_methods,
        class_static_methods=context.class_static_methods,
        enclosing_static_dispatch=context.enclosing_static_dispatch,
        static_field_aliases=dict(context.static_field_aliases),
        static_method_imports=dict(context.static_method_imports),
        static_member_bindings=dict(context.static_member_bindings or {}),
        name_resolver=context.name_resolver,
        allow_local_helpers=True,
        class_state=context.class_state,
        inner_class_names_requiring_outer=context.inner_class_names_requiring_outer or set(),
        containing_class_name=context.containing_class_name,
        nested_class_names=context.nested_class_names or set(),
        module_static_instance_static_aliases=dict(
            context.module_static_instance_static_aliases or {},
        ),
    )
    ctx.class_field_types = dict(context.class_field_types)
    ctx.class_field_java_types = dict(context.class_field_java_types)
    ctx.declared_type_fields = dict(context.declared_type_fields)
    ctx.declared_type_java_fields = dict(context.declared_type_java_fields)
    ctx.class_method_return_types = dict(context.class_method_return_types)
    ctx.class_method_params = dict(context.class_method_params)
    ctx.in_instance_method = not is_static
    ctx.in_method = True
    for param in params:
        register_param(ctx, param)
    return ctx


def _emit_forwarding_method(
    members: list[JavaNode],
    resolved: _ResolvedForwardingMethod,
    context: _MethodMergeContext,
    *,
    is_static: bool,
) -> list[str]:
    ctx = _method_translation_context(context, is_static=is_static, params=resolved.impl.params)
    signature_params, defaults, sentinel_lines = _defaulted_parameters(
        resolved.impl.params,
        resolved.defaults_by_position,
    )
    if any("_j2py_null_varargs" in line for line in sentinel_lines):
        context.diagnostics.imports.need_line("from j2py_runtime import _j2py_null_varargs")
    signature_params = _bind_param_annotations(signature_params, ctx)
    return_type = bind_annotation_type_names(
        union_types(method_return_type(member, context.cfg) for member in members),
        ctx,
    )

    context.diagnostics.imports.update(resolved.diagnostics.imports)

    lines = overload_stubs(
        members,
        context.cfg,
        context.diagnostics,
        python_name_for_member=(
            _constant_python_name(context.python_name_override)
            if context.python_name_override is not None
            else None
        ),
        ctx=ctx,
    )
    if is_static:
        lines.append("    @staticmethod")
    signature = render_method_signature(
        context.python_name_override or member_python_name(resolved.impl.member),
        signature_params,
        return_type=return_type,
        include_self=not is_static,
        defaults=defaults,
        emit_type_hints=context.cfg.emit_type_hints,
    )
    lines.append(f"    {signature}:")
    body = method_body(resolved.impl.member)
    body_lines = translate_body(body, ctx, indent="        ") if body else ["        pass"]
    if context.docstring_lines:
        lines.extend(context.docstring_lines)
        if sentinel_lines or body_lines != ["        pass"]:
            lines.append("")
    lines.extend(sentinel_lines)

    # Flush block-lambda helpers for the merged method implementation.
    if ctx.pending_local_helpers:
        for helper in ctx.pending_local_helpers:
            lines.append("")
            lines.extend(helper)

    lines.extend(body_lines)
    return lines


def _resolve_overload_defaults(
    forwards: list[OverloadForward],
    cfg: TranslationConfig,
    *,
    static_field_aliases: dict[str, str],
    static_method_imports: dict[str, str],
    static_member_bindings: dict[str, JavaMemberBinding] | None,
    name_resolver: NameResolver,
) -> tuple[OverloadForward, dict[int, _MergedDefault], TranslationDiagnostics] | None:
    """Resolve forwarding chains into per-position defaults on the implementation.

    Returns None unless the group has exactly one non-forwarding implementation,
    pairwise-distinct arities, and every other overload passes its own parameters
    through positionally and forwards only closed expressions for the rest.
    """
    implementations = [forward for forward in forwards if forward.forwarded is None]
    if len(implementations) != 1:
        return None
    impl = implementations[0]
    if not impl.params:
        return None

    arities = [len(forward.params) for forward in forwards]
    if len(set(arities)) != len(arities):
        return None
    by_arity = {len(forward.params): forward for forward in forwards}

    defaults_by_position: dict[int, _MergedDefault] = {}
    throwaway_diagnostics = TranslationDiagnostics()
    throwaway = TranslationContext(
        cfg=cfg,
        diagnostics=throwaway_diagnostics,
        static_field_aliases=dict(static_field_aliases),
        static_method_imports=dict(static_method_imports),
        static_member_bindings=dict(static_member_bindings or {}),
        name_resolver=name_resolver,
    )
    for forward in forwards:
        if forward is impl:
            continue
        vector = resolve_forward_chain(forward, by_arity, impl)
        if vector is None or len(vector) != len(impl.params):
            return None
        prefix = len(forward.params)
        for position, entry in enumerate(vector):
            if position < prefix:
                if entry != position:
                    return None
                continue
            if isinstance(entry, int):
                return None
            default = _MergedDefault(
                text=translate_expression(entry, throwaway),
                is_literal=_is_immutable_literal(entry),
            )
            existing = defaults_by_position.get(position)
            if existing is not None and existing != default:
                return None
            defaults_by_position[position] = default

    if not defaults_by_position:
        return None
    return impl, defaults_by_position, throwaway_diagnostics


def resolve_pass_through_forwarding(forwards: list[OverloadForward]) -> OverloadForward | None:
    """Resolve same-arity forwarding overloads that pass every parameter through."""
    if any(forward.member.type != "method_declaration" for forward in forwards):
        return None
    implementations = [forward for forward in forwards if forward.forwarded is None]
    if len(implementations) != 1:
        return None
    impl = implementations[0]
    if not impl.params:
        return None

    for forward in forwards:
        if forward is impl:
            continue
        if (
            forward.forwarded is None
            or len(forward.params) != len(impl.params)
            or len(forward.forwarded) != len(impl.params)
        ):
            return None
        own_names = {param.raw_name: index for index, param in enumerate(forward.params)}
        vector = _forward_entries(forward.forwarded, own_names)
        if vector is None or len(vector) != len(impl.params):
            return None
        for position, entry in enumerate(vector):
            if entry != position:
                return None
    return impl


def resolve_forward_chain(
    start: OverloadForward,
    by_arity: dict[int, OverloadForward],
    impl: OverloadForward,
) -> list[int | JavaNode] | None:
    """Follow this(...)/method forwarding hops down to the implementation arity.

    Vector entries are either an index into ``start``'s parameters (pass-through)
    or a closed expression node contributed somewhere along the chain.
    """
    assert start.forwarded is not None
    own_names = {param.raw_name: index for index, param in enumerate(start.params)}
    vector = _forward_entries(start.forwarded, own_names)
    if vector is None:
        return None

    visited = {len(start.params)}
    while True:
        arity = len(vector)
        if arity in visited:
            return None
        visited.add(arity)
        target = by_arity.get(arity)
        if target is None:
            return None
        if target is impl:
            return vector
        if target.forwarded is None:
            return None
        target_names = {param.raw_name: index for index, param in enumerate(target.params)}
        next_vector: list[int | JavaNode] = []
        for arg in target.forwarded:
            if arg.type == "identifier" and arg.text in target_names:
                next_vector.append(vector[target_names[arg.text]])
            elif _references_names(arg, set(target_names)):
                return None
            else:
                next_vector.append(arg)
        vector = next_vector


def _forward_entries(
    args: list[JavaNode],
    own_names: dict[str, int],
) -> list[int | JavaNode] | None:
    entries: list[int | JavaNode] = []
    for arg in args:
        pass_through = _pass_through_argument(arg, own_names)
        if pass_through is not None:
            entries.append(pass_through)
        elif _references_names(arg, set(own_names)):
            return None
        else:
            entries.append(arg)
    return entries


_BOXED_PRIMITIVE_VALUE_OF_RECEIVERS = frozenset(
    {
        "Boolean",
        "Byte",
        "Short",
        "Integer",
        "Long",
        "Float",
        "Double",
        "Character",
    }
)


def _pass_through_argument(arg: JavaNode, own_names: dict[str, int]) -> int | None:
    arg = _unwrap_pass_through_argument(arg)
    if arg.type == "identifier" and arg.text in own_names:
        return own_names[arg.text]
    if arg.type != "method_invocation":
        return None
    name = arg.child_by_field("name")
    receiver = arg.child_by_field("object")
    args_node = first_child_by_type(arg, "argument_list")
    if (
        name is None
        or receiver is None
        or args_node is None
        or name.text != "valueOf"
        or receiver.text not in _BOXED_PRIMITIVE_VALUE_OF_RECEIVERS
    ):
        return None
    arg_nodes = list(args_node.named_children)
    if len(arg_nodes) != 1 or arg_nodes[0].type != "identifier":
        return None
    return own_names.get(arg_nodes[0].text)


def _unwrap_pass_through_argument(arg: JavaNode) -> JavaNode:
    while arg.type in {"cast_expression", "parenthesized_expression"} and arg.named_children:
        arg = arg.named_children[-1]
    return arg


def _references_names(node: JavaNode, names: set[str]) -> bool:
    return any(child.type == "identifier" and child.text in names for child in node.walk())


def _is_immutable_literal(node: JavaNode) -> bool:
    if node.type in _IMMUTABLE_LITERAL_NODES:
        return True
    if node.type == "unary_expression":
        children = node.named_children
        return len(children) == 1 and children[0].type in _IMMUTABLE_LITERAL_NODES
    return False


def _defaulted_parameters(
    params: list[ParameterInfo],
    defaults_by_position: dict[int, _MergedDefault],
) -> tuple[list[ParameterInfo], dict[str, str], list[str]]:
    """Apply merged defaults to the implementation parameters.

    Immutable literals become plain Python default values. Anything else uses a
    None sentinel plus a normalization line so mutable defaults are not shared.
    """
    signature_params: list[ParameterInfo] = []
    defaults: dict[str, str] = {}
    sentinel_lines: list[str] = []
    for position, param in enumerate(params):
        default = defaults_by_position.get(position)
        if default is None:
            signature_params.append(param)
            continue
        if param.is_spread and default.text == "None":
            signature_params.append(param)
            omitted_name = f"_j2py_{param.py_name}_omitted"
            sentinel_lines.append(f"        {omitted_name} = len({param.py_name}) == 0")
            sentinel_lines.append(
                f"        if len({param.py_name}) == 1 and "
                f"{param.py_name}[0] is _j2py_null_varargs:"
            )
            sentinel_lines.append(f"            {param.py_name} = None")
            sentinel_lines.append(
                f"        elif len({param.py_name}) == 1 and "
                f"isinstance({param.py_name}[0], (list, tuple)):"
            )
            sentinel_lines.append(f"            {param.py_name} = tuple({param.py_name}[0])")
            sentinel_lines.append(f"        if {omitted_name}:")
            sentinel_lines.append(f"            {param.py_name} = None")
            continue
        if default.is_literal:
            signature_params.append(param)
            defaults[param.py_name] = default.text
            continue
        annotation = (
            param.py_type if param.py_type.endswith("| None") else f"{param.py_type} | None"
        )
        signature_params.append(
            ParameterInfo(
                raw_name=param.raw_name,
                py_name=param.py_name,
                py_type=annotation,
                java_type=param.java_type,
            ),
        )
        defaults[param.py_name] = "None"
        sentinel_lines.append(f"        if {param.py_name} is None:")
        sentinel_lines.append(f"            {param.py_name} = {default.text}")
    return signature_params, defaults, sentinel_lines


def merged_method_overload(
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
    class_method_params: dict[str, tuple[tuple[ParameterInfo, ...], ...]],
    static_field_aliases: dict[str, str],
    static_method_imports: dict[str, str],
    static_member_bindings: dict[str, JavaMemberBinding] | None,
    name_resolver: NameResolver,
    class_state: ClassTranslationState | None = None,
    docstring_lines: list[str] | None = None,
    inner_class_names_requiring_outer: set[str] | None = None,
    nested_class_names: set[str] | None = None,
    python_name_override: str | None = None,
    module_static_instance_static_aliases: dict[str, dict[str, str]] | None = None,
) -> list[str] | None:
    """Merge method overloads that can be represented by Python defaults."""
    context = _MethodMergeContext(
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
        class_state=class_state,
        docstring_lines=docstring_lines,
        inner_class_names_requiring_outer=inner_class_names_requiring_outer,
        nested_class_names=nested_class_names,
        python_name_override=python_name_override,
        module_static_instance_static_aliases=module_static_instance_static_aliases,
    )
    plan = _equivalent_method_plan(members, context)
    if plan is None:
        return None
    for member in members:
        diagnostics.record(member, supported=True, reason="translated overloaded method")
    return _emit_equivalent_method(members, plan, context)


def _equivalent_method_plan(
    members: list[JavaNode],
    context: _MethodMergeContext,
) -> _EquivalentMethodPlan | None:
    is_static = _method_group_static_kind(members)
    if is_static is None:
        return None
    body_keys = {member_body_equivalence_key(member, context.cfg) for member in members}
    if len(body_keys) != 1:
        return None
    if all(comparison_body_form(member, context.cfg) is not None for member in members):
        return None

    param_sets = [parameter_infos(member, context.cfg) for member in members]
    if len({len(params) for params in param_sets}) != 1 or len(param_sets[0]) == 0:
        return None
    raw_names = [param.raw_name for param in param_sets[0]]
    if any([param.raw_name for param in params] != raw_names for params in param_sets):
        return None

    merged_params = _merged_method_parameters(param_sets)
    return _EquivalentMethodPlan(
        impl_member=min(
            members,
            key=lambda member: member_body_preference_score(member, context.cfg),
        ),
        merged_params=merged_params,
        return_type=union_types(method_return_type(member, context.cfg) for member in members),
        name=context.python_name_override or member_python_name(members[0]),
        is_static=is_static,
    )


def _merged_method_parameters(
    param_sets: list[list[ParameterInfo]],
) -> list[ParameterInfo]:
    return [
        ParameterInfo(
            raw_name=param_sets[0][index].raw_name,
            py_name=param_sets[0][index].py_name,
            py_type=union_types(params[index].py_type for params in param_sets),
            java_type=param_sets[0][index].java_type,
            is_spread=param_sets[0][index].is_spread,
        )
        for index in range(len(param_sets[0]))
    ]


def _emit_equivalent_method(
    members: list[JavaNode],
    plan: _EquivalentMethodPlan,
    context: _MethodMergeContext,
) -> list[str]:
    ctx = _method_translation_context(
        context,
        is_static=plan.is_static,
        params=plan.merged_params,
    )
    return_type = bind_annotation_type_names(plan.return_type, ctx)
    merged_params = _bind_param_annotations(plan.merged_params, ctx)
    lines = overload_stubs(
        members,
        context.cfg,
        context.diagnostics,
        python_name_for_member=(
            _constant_python_name(context.python_name_override)
            if context.python_name_override is not None
            else None
        ),
        ctx=ctx,
    )
    if plan.is_static:
        lines.append("    @staticmethod")
    signature = render_method_signature(
        plan.name,
        merged_params,
        return_type=return_type,
        include_self=not plan.is_static,
        emit_type_hints=context.cfg.emit_type_hints,
    )
    lines.append(f"    {signature}:")
    body = method_body(plan.impl_member)
    body_lines = translate_body(body, ctx, indent="        ") if body else ["        pass"]
    if context.docstring_lines:
        lines.extend(context.docstring_lines)
        if body_lines != ["        pass"]:
            lines.append("")

    # Flush block-lambda helpers for this merged method implementation.
    if ctx.pending_local_helpers:
        for helper in ctx.pending_local_helpers:
            lines.append("")
            lines.extend(helper)

    lines.extend(body_lines)
    return lines


def constructor_forward_args(member: JavaNode) -> list[JavaNode] | None:
    """Return the argument nodes of a pure this(...) delegating constructor."""
    return _explicit_constructor_args(member, target_type="this")


def _constructor_super_forward_args(member: JavaNode) -> list[JavaNode] | None:
    """Return the argument nodes of a pure super(...) delegating constructor."""
    return _explicit_constructor_args(member, target_type="super")


def _explicit_constructor_args(member: JavaNode, *, target_type: str) -> list[JavaNode] | None:
    body = method_body(member)
    if body is None:
        return None
    children = body.named_children
    if len(children) != 1 or children[0].type != "explicit_constructor_invocation":
        return None
    invocation = children[0]
    target = invocation.named_children[0] if invocation.named_children else None
    if target is None or target.type != target_type:
        return None
    args_node = first_child_by_type(invocation, "argument_list")
    return [] if args_node is None else list(args_node.named_children)


def method_forward_args(member: JavaNode) -> list[JavaNode] | None:
    """Return the argument nodes of a pure same-name forwarding method overload."""
    name_node = member.child_by_field("name")
    if name_node is None:
        return None
    body = method_body(member)
    if body is None:
        return None
    children = body.named_children
    if len(children) != 1:
        return None
    statement = children[0]
    if statement.type in {"return_statement", "expression_statement"}:
        inner = statement.named_children
        if len(inner) != 1:
            return None
        invocation = inner[0]
    else:
        return None
    if invocation.type != "method_invocation":
        return None
    invoked_name = invocation.child_by_field("name")
    if invoked_name is None or invoked_name.text != name_node.text:
        return None
    receiver = invocation.child_by_field("object")
    if receiver is not None and receiver.type != "this":
        return None
    args_node = first_child_by_type(invocation, "argument_list")
    return [] if args_node is None else list(args_node.named_children)
