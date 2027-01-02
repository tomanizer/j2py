"""Method and constructor emission for class translation."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from j2py.config.loader import TranslationConfig
from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_emit import (
    annotation_comment_lines,
    record_annotation_diagnostics,
)
from j2py.translate.annotation_types import bind_annotation_type_names, translate_type_annotation
from j2py.translate.classes.members import constructor_prologue, raw_member_name
from j2py.translate.classes.model import TYPE_DECLARATION_NODES, ParameterInfo, _modifiers
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
from j2py.translate.framework_dispatch import parameter_annotation_metadata, resolve_method
from j2py.translate.node_utils import first_child_by_type, null_argument_names
from j2py.translate.rules.naming import translate_field_name, translate_method_name
from j2py.translate.rules.types import _map_type_vars, translate_type
from j2py.translate.stmt.facade import translate_body

# Java literal node types that are safe as Python default parameter values.
# Anything else (constructor calls, collection literals, ...) must become a
# None sentinel so the default is not shared across calls.
_IMMUTABLE_LITERAL_NODES = {
    "decimal_integer_literal",
    "hex_integer_literal",
    "octal_integer_literal",
    "binary_integer_literal",
    "decimal_floating_point_literal",
    "string_literal",
    "character_literal",
    "true",
    "false",
    "null_literal",
}

_PARAMETER_TYPE_NODE_TYPES = {
    "array_type",
    "boolean_type",
    "floating_point_type",
    "generic_type",
    "integral_type",
    "scoped_type_identifier",
    "type_identifier",
}


@dataclass(frozen=True)
class _MethodContextSnapshot:
    in_instance_method: bool
    in_method: bool
    in_method_body: bool
    body_local_imports: set[str]
    param_names: set[str]
    local_names: set[str]
    spread_param_names: set[str]
    variable_types: dict[str, str]
    variable_java_types: dict[str, str]
    expression_aliases: dict[str, str]
    map_like_receiver_names: set[str]


def class_method_return_types(
    members: Iterable[JavaNode],
    cfg: TranslationConfig,
) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for member in members:
        if member.type != "method_declaration":
            continue
        raw_name = raw_member_name(member)
        if raw_name == "__init__":
            continue
        grouped.setdefault(raw_name, []).append(return_type(member, cfg))
    result: dict[str, str] = {}
    for name, return_types in grouped.items():
        unique = list(dict.fromkeys(return_types))
        result[name] = unique[0] if len(unique) == 1 else " | ".join(unique)
    return result


def class_method_params(
    members: Iterable[JavaNode],
    cfg: TranslationConfig,
) -> dict[str, tuple[tuple[ParameterInfo, ...], ...]]:
    grouped: dict[str, list[tuple[ParameterInfo, ...]]] = {}
    for member in members:
        if member.type != "method_declaration":
            continue
        raw_name = raw_member_name(member)
        if raw_name == "__init__":
            continue
        grouped.setdefault(raw_name, []).append(tuple(parameter_infos(member, cfg)))
    return {name: tuple(signatures) for name, signatures in grouped.items()}


def collect_declared_type_method_return_types(
    class_node: JavaNode,
    cfg: TranslationConfig,
) -> dict[str, dict[str, str]]:
    """Map each declared type to its Java method return types."""
    by_type: dict[str, dict[str, str]] = {}

    def add_type(type_node: JavaNode) -> None:
        name_node = type_node.child_by_field("name")
        if name_node is None:
            return
        body = type_node.child_by_field("body")
        members = (
            []
            if body is None
            else [
                child
                for child in body.named_children
                if child.type in {"constructor_declaration", "method_declaration"}
            ]
        )
        by_type[name_node.text] = class_method_return_types(members, cfg)
        if body is None:
            return
        for child in body.named_children:
            if child.type in TYPE_DECLARATION_NODES:
                add_type(child)

    add_type(class_node)
    return by_type


def translate_method(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    unsupported_reason: str | None = None,
    pre_body_lines: list[str] | None = None,
    decorator_lines: list[str] | None = None,
    extra_params: list[ParameterInfo] | None = None,
    def_line_suffix: str = "",
    pre_def_lines: list[str] | None = None,
    supported_reason: str | None = None,
    docstring_lines: list[str] | None = None,
    python_name_override: str | None = None,
    type_var_map: dict[str, str] | None = None,
) -> list[str]:
    raw_name = _raw_method_name(node)
    py_name = _python_method_name(node, ctx, raw_name, python_name_override)
    target_kind = "constructor" if node.type == "constructor_declaration" else "method"
    method_transform = resolve_method(
        node,
        ctx.cfg,
        ctx.diagnostics,
        java_name=raw_name,
        py_name=py_name,
        indent="    ",
    )
    if not method_transform.handled:
        record_annotation_diagnostics(
            node,
            ctx.cfg,
            ctx.diagnostics,
            target_kind=target_kind,
            target_name=py_name,
        )
    supported = node.type in {"constructor_declaration", "method_declaration"}
    reason = unsupported_reason or supported_reason or "translated method declaration"
    ctx.diagnostics.record(
        node,
        supported=supported and unsupported_reason is None,
        reason=reason,
    )

    is_constructor = node.type == "constructor_declaration"
    modifiers = _modifiers(node)
    is_static = "static" in modifiers
    is_abstract = "abstract" in modifiers
    snapshot = _snapshot_method_context(ctx)
    _enter_method_context(ctx, is_static=is_static)
    try:
        method_return_type = _method_return_annotation(
            node,
            ctx,
            is_constructor=is_constructor,
            type_var_map=type_var_map,
        )
        method_params = _bound_method_parameters(node, ctx, type_var_map=type_var_map)
        params = _method_signature_params(ctx, method_params, extra_params, is_static=is_static)

        if unsupported_reason is not None:
            return [f"    # TODO(j2py): {unsupported_reason}", "    pass"]

        lines = _method_definition_lines(
            node,
            ctx,
            method_transform_handled=method_transform.handled,
            method_transform_prefix_lines=method_transform.prefix_lines,
            is_static=is_static,
            is_abstract=is_abstract,
            pre_def_lines=pre_def_lines,
            decorator_lines=decorator_lines,
            py_name=py_name,
            params=params,
            method_return_type=method_return_type,
            def_line_suffix=def_line_suffix,
        )

        if is_abstract:
            if docstring_lines:
                lines.extend(docstring_lines)
            lines.append("        ...")
            return lines

        pre_body_lines = constructor_prologue(node, pre_body_lines, ctx)
        body_lines, local_import_lines = _translate_method_body(node, ctx)
        _append_method_body(
            lines,
            ctx,
            method_params=method_params,
            body_lines=body_lines,
            local_import_lines=local_import_lines,
            pre_body_lines=pre_body_lines,
            docstring_lines=docstring_lines,
        )
        return lines
    finally:
        _restore_method_context(ctx, snapshot)


def _raw_method_name(node: JavaNode) -> str:
    name_node = node.child_by_field("name")
    return name_node.text if name_node is not None else "unknown"


def _python_method_name(
    node: JavaNode,
    ctx: TranslationContext,
    raw_name: str,
    override: str | None,
) -> str:
    if override is not None:
        return override
    if node.type == "constructor_declaration":
        return "__init__"
    return translate_method_name(raw_name, snake_case=ctx.cfg.snake_case_methods)


def _snapshot_method_context(ctx: TranslationContext) -> _MethodContextSnapshot:
    return _MethodContextSnapshot(
        in_instance_method=ctx.in_instance_method,
        in_method=ctx.in_method,
        in_method_body=ctx.in_method_body,
        body_local_imports=set(ctx.body_local_imports),
        param_names=set(ctx.param_names),
        local_names=set(ctx.local_names),
        spread_param_names=set(ctx.spread_param_names),
        variable_types=dict(ctx.variable_types),
        variable_java_types=dict(ctx.variable_java_types),
        expression_aliases=dict(ctx.expression_aliases),
        map_like_receiver_names=set(ctx.map_like_receiver_names),
    )


def _enter_method_context(ctx: TranslationContext, *, is_static: bool) -> None:
    ctx.in_instance_method = not is_static
    ctx.in_method = True
    ctx.param_names = set()
    ctx.local_names = set()
    ctx.spread_param_names = set()
    ctx.variable_types = {}
    ctx.variable_java_types = {}
    ctx.expression_aliases = {}
    ctx.map_like_receiver_names = set()


def _restore_method_context(
    ctx: TranslationContext,
    snapshot: _MethodContextSnapshot,
) -> None:
    ctx.in_instance_method = snapshot.in_instance_method
    ctx.in_method = snapshot.in_method
    ctx.in_method_body = snapshot.in_method_body
    ctx.body_local_imports = snapshot.body_local_imports
    ctx.param_names = snapshot.param_names
    ctx.local_names = snapshot.local_names
    ctx.spread_param_names = snapshot.spread_param_names
    ctx.variable_types = snapshot.variable_types
    ctx.variable_java_types = snapshot.variable_java_types
    ctx.expression_aliases = snapshot.expression_aliases
    ctx.map_like_receiver_names = snapshot.map_like_receiver_names


def _method_return_annotation(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    is_constructor: bool,
    type_var_map: dict[str, str] | None,
) -> str:
    method_return_type = (
        "None" if is_constructor else translate_type_annotation(_return_type_text(node), ctx)
    )
    if type_var_map:
        method_return_type = _map_type_vars(method_return_type, type_var_map)
    if ctx.cfg.emit_type_hints:
        ctx.diagnostics.imports.need_type_annotation(method_return_type)
    return method_return_type


def _bound_method_parameters(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    type_var_map: dict[str, str] | None,
) -> list[ParameterInfo]:
    params = [
        ParameterInfo(
            raw_name=param.raw_name,
            py_name=param.py_name,
            py_type=bind_annotation_type_names(param.py_type, ctx),
            java_type=param.java_type,
            is_spread=param.is_spread,
            py_annotations=param.py_annotations,
        )
        for param in parameter_infos(node, ctx.cfg, ctx.diagnostics)
    ]
    if not type_var_map:
        return params
    return [
        ParameterInfo(
            raw_name=param.raw_name,
            py_name=param.py_name,
            py_type=_map_type_vars(param.py_type, type_var_map),
            java_type=param.java_type,
            is_spread=param.is_spread,
            py_annotations=param.py_annotations,
        )
        for param in params
    ]


def _method_signature_params(
    ctx: TranslationContext,
    method_params: list[ParameterInfo],
    extra_params: list[ParameterInfo] | None,
    *,
    is_static: bool,
) -> list[str]:
    params = _render_extra_params(ctx, extra_params or []) + _render_params(ctx, method_params)
    if not is_static:
        params.insert(0, "self")
    return params


def _method_definition_lines(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    method_transform_handled: bool,
    method_transform_prefix_lines: Iterable[str],
    is_static: bool,
    is_abstract: bool,
    pre_def_lines: list[str] | None,
    decorator_lines: list[str] | None,
    py_name: str,
    params: list[str],
    method_return_type: str,
    def_line_suffix: str,
) -> list[str]:
    lines = list(pre_def_lines or [])
    if not method_transform_handled:
        lines.extend(annotation_comment_lines(node, ctx.cfg, indent="    "))
    lines.extend(method_transform_prefix_lines)
    if is_static:
        lines.append("    @staticmethod")
    lines.extend(decorator_lines or [])
    if is_abstract:
        ctx.diagnostics.imports.need_abc()
        lines.append("    @abstractmethod")
    returns = f" -> {method_return_type}" if ctx.cfg.emit_type_hints else ""
    lines.append(f"    def {py_name}({', '.join(params)}){returns}:{def_line_suffix}")
    return lines


def _translate_method_body(
    node: JavaNode,
    ctx: TranslationContext,
) -> tuple[list[str], list[str]]:
    body = method_body(node)
    ctx.allow_local_helpers = True
    ctx.body_local_imports.clear()
    ctx.in_method_body = True
    body_lines = translate_body(body, ctx, indent="        ") if body else ["        pass"]
    ctx.in_method_body = False
    local_import_lines = sorted(ctx.body_local_imports)
    ctx.body_local_imports.clear()
    return body_lines, local_import_lines


def _append_method_body(
    lines: list[str],
    ctx: TranslationContext,
    *,
    method_params: list[ParameterInfo],
    body_lines: list[str],
    local_import_lines: list[str],
    pre_body_lines: list[str] | None,
    docstring_lines: list[str] | None,
) -> None:
    if docstring_lines:
        lines.extend(docstring_lines)
        if local_import_lines or pre_body_lines or body_lines != ["        pass"]:
            lines.append("")
    if local_import_lines:
        for imp in local_import_lines:
            lines.append(f"        {imp}")
        lines.append("")
    lines.extend(pre_body_lines or [])
    lines.extend(_varargs_normalization_lines(ctx, method_params, indent="        "))
    if ctx.pending_local_helpers:
        for helper in ctx.pending_local_helpers:
            lines.append("")
            lines.extend(helper)
    lines.extend(body_lines)


def signature(
    name: str,
    params: list[ParameterInfo],
    *,
    return_type: str,
    include_self: bool,
    defaults: dict[str, str] | None = None,
    emit_type_hints: bool = True,
) -> str:
    defaults = defaults or {}
    rendered = ["self"] if include_self else []
    for param in params:
        prefix = "*" if param.is_spread else ""
        text = (
            f"{prefix}{param.py_name}: {param.py_type}"
            if emit_type_hints
            else f"{prefix}{param.py_name}"
        )
        if param.py_name in defaults and not param.is_spread:
            text += f" = {defaults[param.py_name]}"
        rendered.append(text)
    returns = f" -> {return_type}" if emit_type_hints else ""
    return f"def {name}({', '.join(rendered)}){returns}"


def method_body(node: JavaNode) -> JavaNode | None:
    return node.child_by_field("body") or first_child_by_type(node, "block", "constructor_body")


def return_type(node: JavaNode, cfg: TranslationConfig) -> str:
    type_node = node.child_by_field("type")
    if type_node is None:
        return "None"
    return translate_type(type_node.text, cfg)


def _return_type_text(node: JavaNode) -> str:
    type_node = node.child_by_field("type")
    return type_node.text if type_node is not None else "void"


def parameter_infos(
    node: JavaNode,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics | None = None,
) -> list[ParameterInfo]:
    params_node = node.child_by_field("parameters")
    if params_node is None:
        return []

    nullable = null_argument_names(node) if node.type == "constructor_declaration" else set()
    infos: list[ParameterInfo] = []
    for param in params_node.named_children:
        if param.type == "ERROR":
            recovered = _recover_error_parameter_info(param, cfg)
            if recovered is not None:
                infos.append(recovered)
            continue
        if param.type not in {"formal_parameter", "spread_parameter"}:
            continue
        is_spread = param.type == "spread_parameter"
        type_node = param.child_by_field("type")
        name_node = param.child_by_field("name")
        if is_spread:
            declarator = first_child_by_type(param, "variable_declarator")
            if declarator is not None:
                name_node = declarator.child_by_field("name") or name_node
            if type_node is None:
                type_node = next(
                    (
                        child
                        for child in param.named_children
                        if child.type not in {"variable_declarator", "modifiers"}
                        and not is_comment(child)
                    ),
                    None,
                )
        raw_name = name_node.text if name_node is not None else "_"
        java_type = type_node.text if type_node is not None else "Object"
        dimensions = param.child_by_field("dimensions")
        if dimensions is not None:
            java_type += "[]" * dimensions.text.count("[")  # int values[]
        py_type = translate_type(java_type, cfg)
        if raw_name in nullable and not py_type.endswith("| None"):
            py_type = f"{py_type} | None"
        py_annotations = (
            tuple(parameter_annotation_metadata(param, cfg, diagnostics))
            if diagnostics is not None
            else ()
        )
        infos.append(
            ParameterInfo(
                raw_name=raw_name,
                py_name=translate_field_name(raw_name, snake_case=cfg.snake_case_fields),
                py_type=py_type.removeprefix("*"),
                java_type=java_type,
                is_spread=is_spread,
                py_annotations=py_annotations,
            ),
        )
    return infos


def _recover_error_parameter_info(node: JavaNode, cfg: TranslationConfig) -> ParameterInfo | None:
    """Recover annotated varargs that tree-sitter-java nests under ERROR nodes."""
    if "..." not in node.text:
        return None
    type_node = next(
        (child for child in node.named_children if child.type in _PARAMETER_TYPE_NODE_TYPES),
        None,
    )
    identifiers = [child for child in node.walk() if child.type == "identifier"]
    name_node = identifiers[-1] if identifiers else None
    if type_node is None or name_node is None:
        return None
    raw_name = name_node.text
    java_type = type_node.text
    py_type = translate_type(java_type, cfg)
    return ParameterInfo(
        raw_name=raw_name,
        py_name=translate_field_name(raw_name, snake_case=cfg.snake_case_fields),
        py_type=py_type.removeprefix("*"),
        java_type=java_type,
        is_spread=True,
    )


def params_for_method(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    type_var_map: dict[str, str] | None = None,
) -> list[str]:
    params: list[str] = []
    for param in parameter_infos(node, ctx.cfg, ctx.diagnostics):
        if type_var_map:
            param = ParameterInfo(
                raw_name=param.raw_name,
                py_name=param.py_name,
                py_type=_map_type_vars(param.py_type, type_var_map),
                java_type=param.java_type,
                is_spread=param.is_spread,
                py_annotations=param.py_annotations,
            )
        register_param(ctx, param)
        prefix = "*" if param.is_spread else ""
        py_type = _render_parameter_type(param, ctx)
        if ctx.cfg.emit_type_hints:
            ctx.diagnostics.imports.need_type_annotation(py_type)
            params.append(f"{prefix}{param.py_name}: {py_type}")
        else:
            params.append(f"{prefix}{param.py_name}")
    return params


def render_parameter_list(
    params: Iterable[ParameterInfo],
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    ctx: TranslationContext | None = None,
    register: bool = False,
    skip_existing: bool = False,
    render_spread: bool = False,
    type_renderer: Callable[[ParameterInfo], str] | None = None,
) -> list[str]:
    rendered: list[str] = []
    for param in params:
        if skip_existing:
            if ctx is None:
                raise ValueError("ctx is required when skip_existing=True")
            if param.raw_name in ctx.param_names or param.py_name in ctx.param_names:
                continue
        if register:
            if ctx is None:
                raise ValueError("ctx is required when register=True")
            register_param(ctx, param)
        prefix = "*" if render_spread and param.is_spread else ""
        if cfg.emit_type_hints:
            py_type = type_renderer(param) if type_renderer is not None else param.py_type
            diagnostics.imports.need_type_annotation(py_type)
            rendered.append(f"{prefix}{param.py_name}: {py_type}")
        else:
            rendered.append(f"{prefix}{param.py_name}")
    return rendered


def _render_params(ctx: TranslationContext, params: list[ParameterInfo]) -> list[str]:
    return render_parameter_list(
        params,
        cfg=ctx.cfg,
        diagnostics=ctx.diagnostics,
        ctx=ctx,
        register=True,
        render_spread=True,
        type_renderer=lambda param: _render_parameter_type(param, ctx),
    )


def _varargs_normalization_lines(
    ctx: TranslationContext,
    params: list[ParameterInfo],
    *,
    indent: str,
) -> list[str]:
    lines: list[str] = []
    for param in params:
        if not param.is_spread:
            continue
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_null_varargs")
        lines.extend(
            [
                f"{indent}if len({param.py_name}) == 1 and "
                f"{param.py_name}[0] is _j2py_null_varargs:",
                f"{indent}    {param.py_name} = None",
                f"{indent}elif len({param.py_name}) == 1 and "
                f"isinstance({param.py_name}[0], (list, tuple)):",
                f"{indent}    {param.py_name} = list({param.py_name}[0])",
                f"{indent}else:",
                f"{indent}    {param.py_name} = list({param.py_name})",
            ]
        )
    return lines


def register_param(ctx: TranslationContext, param: ParameterInfo) -> None:
    ctx.param_names.add(param.raw_name)
    if param.is_spread:
        ctx.spread_param_names.add(param.raw_name)
    ctx.variable_types[param.raw_name] = (
        f"list[{param.py_type}]" if param.is_spread else param.py_type
    )
    ctx.variable_java_types[param.raw_name] = param.java_type


def _render_extra_params(ctx: TranslationContext, params: list[ParameterInfo]) -> list[str]:
    return render_parameter_list(
        params,
        cfg=ctx.cfg,
        diagnostics=ctx.diagnostics,
        ctx=ctx,
        register=True,
        skip_existing=True,
        type_renderer=lambda param: _render_parameter_type(param, ctx),
    )


def _render_parameter_type(param: ParameterInfo, ctx: TranslationContext) -> str:
    annotations = list(param.py_annotations)
    if not annotations:
        return param.py_type
    ctx.diagnostics.imports.need_typing("Annotated")
    return f"Annotated[{param.py_type}, {', '.join(annotations)}]"
