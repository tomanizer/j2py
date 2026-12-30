"""Stream terminal collector lowering helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_types import translate_type_annotation
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.access import (
    _checked_read,
    _unbox_argument,
    _widen_integral,
    implicit_exception_type,
    record_component_read,
)
from j2py.translate.expr.facade import translate_expression
from j2py.translate.expr.jdk_calls import (
    translate_jdk_instance_method_invocation,
    translate_known_static_method_invocation,
)
from j2py.translate.expr.lambdas import (
    _lambda_body_expression,
    _lambda_parameters,
    is_class_literal_reference,
)
from j2py.translate.java_types import (
    FLOATING_MATH_METHODS,
    java_expression_type,
    java_type_simple_name,
)
from j2py.translate.member_resolution import java_type_shape, source_overload_target
from j2py.translate.name_resolution import has_local_type_before, scope_from_context
from j2py.translate.node_utils import first_child_by_type, unwrap_parens
from j2py.translate.rules.naming import translate_field_name, translate_method_name
from j2py.translate.stream.ops import (
    StreamPipelineState,
    _apply_stream_post_ops,
    _stream_comprehension_suffix,
    _stream_helper_captures,
    _stream_map_expression,
    _stream_parameter_type,
    _unused_name,
)

StreamCollectorKind = Literal["to_list", "to_set", "joining", "grouping", "to_map"]


@dataclass(frozen=True)
class StreamCollector:
    kind: StreamCollectorKind
    arg_count: int | None


def stream_collector_from_terminal(
    node: JavaNode,
    terminal_name: str,
    terminal_arg: JavaNode | None,
    ctx: TranslationContext,
) -> StreamCollector | None:
    kind = _stream_collector_kind(terminal_name, terminal_arg)
    if kind is None:
        return None

    arg_count = _method_invocation_arg_count(terminal_arg)
    if not _collector_arity_is_supported(node, kind, arg_count, ctx):
        return None
    return StreamCollector(kind=kind, arg_count=arg_count)


def translate_stream_terminal(
    node: JavaNode,
    *,
    source: str,
    state: StreamPipelineState,
    collector: StreamCollector,
    terminal_arg: JavaNode | None,
    ctx: TranslationContext,
) -> str | None:
    if collector.kind in {"grouping", "to_map"} and state.post_ops:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="collector helper with sorted/distinct requires order-preserving translation",
        )
        return None

    if collector.kind == "grouping":
        return _translate_grouping_collector(node, source, state, terminal_arg, collector, ctx)

    if collector.kind == "to_map":
        return _translate_to_map_collector(node, source, state, terminal_arg, ctx)

    comp_suffix = _stream_comprehension_suffix(state.loops)
    if collector.kind == "to_set":
        if any(operation == "sorted" for operation, _key in state.post_ops):
            ctx.diagnostics.record(
                node,
                supported=False,
                reason="sorted before Collectors.toSet requires order-discarding review",
            )
            return None
        base = f"{{{state.current_expr} {comp_suffix}}}"
    elif collector.kind == "joining":
        delim = '""'
        joining_args = _collector_invocation_arguments(terminal_arg)
        if joining_args:
            # First arg is usually the delimiter string literal or expr.
            delim = translate_expression(joining_args[0], ctx)
        base = f"({state.current_expr} {comp_suffix})"
        base = _apply_stream_post_ops(base, state.post_ops, state.item_name)
        return f"{delim}.join({base})"
    else:
        base = f"[{state.current_expr} {comp_suffix}]"

    return _apply_stream_post_ops(base, state.post_ops, state.item_name)


def _stream_collector_kind(
    terminal_name: str,
    terminal_arg: JavaNode | None,
) -> StreamCollectorKind | None:
    if terminal_name == "toList" or (
        terminal_name == "collect" and _is_collectors_to_list(terminal_arg)
    ):
        return "to_list"
    if terminal_name == "collect" and _is_collectors_to_set(terminal_arg):
        return "to_set"
    if terminal_name == "collect" and _is_collectors_joining(terminal_arg):
        return "joining"
    if terminal_name == "collect" and _is_collectors_grouping_by(terminal_arg):
        return "grouping"
    if terminal_name == "collect" and _is_collectors_to_map(terminal_arg):
        return "to_map"
    return None


def _collector_arity_is_supported(
    node: JavaNode,
    kind: StreamCollectorKind,
    arg_count: int | None,
    ctx: TranslationContext,
) -> bool:
    if kind in {"to_list", "to_set"} and arg_count not in {None, 0}:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="collector without arguments received unexpected arguments",
        )
        return False
    if kind == "joining" and arg_count not in {0, 1}:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="Collectors.joining with prefix/suffix requires manual translation",
        )
        return False
    if kind == "grouping" and arg_count not in {1, 2}:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="Collectors.groupingBy with downstream collector requires manual translation",
        )
        return False
    if kind == "to_map" and arg_count != 2:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="Collectors.toMap with merge/supplier arguments requires manual translation",
        )
        return False
    return True


def _translate_grouping_collector(
    node: JavaNode,
    source: str,
    state: StreamPipelineState,
    terminal_arg: JavaNode | None,
    collector: StreamCollector,
    ctx: TranslationContext,
) -> str | None:
    if not ctx.allow_local_helpers:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="Collectors.groupingBy requires local helper scope",
        )
        return None
    if state.is_mapped or len(state.loops) > 1:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason=(
                "Collectors.groupingBy after map requires mapped-value helper"
                if state.is_mapped
                else "Collectors.groupingBy after flatMap requires flattened-value helper"
            ),
        )
        return None

    grouping_args = _collector_invocation_arguments(terminal_arg)
    if collector.arg_count == 2:
        downstream = grouping_args[1]
        if not _is_collectors_mapping_to_list_identity(downstream, state.item_name, ctx):
            ctx.diagnostics.record(
                node,
                supported=False,
                reason=(
                    "Collectors.groupingBy with downstream collector requires manual translation"
                ),
            )
            return None
    key_mapper = state.item_name
    if grouping_args:
        key_arg = grouping_args[0]
        k = _stream_map_expression(key_arg, state.item_name, ctx)
        if k:
            key_mapper = k
    filter_conds = " and ".join(state.loops[0].filters)
    helper_id = len(ctx.pending_local_helpers) + 1
    helper_name = f"_j2py_groupby_{helper_id}"
    helper_lines = [
        f"        def {helper_name}(source):",
        "            from collections import defaultdict",
        "            groups = defaultdict(list)",
        f"            for {state.item_name} in source:",
    ]
    if filter_conds:
        helper_lines.append(f"                if not ({filter_conds}): continue")
    if state.current_expr != state.item_name:
        helper_lines.append(f"                mapped = {state.current_expr}")
        val = "mapped"
    else:
        val = state.item_name
    helper_lines.append(f"                key = {key_mapper}")
    helper_lines.append(f"                groups[key].append({val})")
    helper_lines.append("            return dict(groups)")
    ctx.pending_local_helpers.append(helper_lines)
    return f"{helper_name}({source})"


def _translate_to_map_collector(
    node: JavaNode,
    source: str,
    state: StreamPipelineState,
    terminal_arg: JavaNode | None,
    ctx: TranslationContext,
) -> str | None:
    if not ctx.allow_local_helpers:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="Collectors.toMap requires local helper scope",
        )
        return None
    if state.is_mapped or len(state.loops) > 1:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason=(
                "Collectors.toMap after map requires mapped-value helper"
                if state.is_mapped
                else "Collectors.toMap after flatMap requires flattened-value helper"
            ),
        )
        return None

    captured = _stream_helper_captures(node, ctx, state.step_arguments)
    if captured is None:
        ctx.diagnostics.record(
            node, supported=False, reason="Collectors.toMap capture requires a known Java type"
        )
        ctx.diagnostics.imports.need_todo_sentinel()
        return f"__j2py_todo__({node.text!r})"

    # Arity was checked on the argument list, which also excludes comments.
    key_arg, value_arg = _collector_invocation_arguments(terminal_arg)
    element_type = state.element_java_type
    # The mappers can introduce helpers that need the current loop variable.
    # Keep those helpers inside the collector, where the variable is bound.
    start = len(ctx.pending_local_helpers)
    bindings: dict[str, tuple[str, str]] = {}
    before_key: list[str] = []
    before_value: list[str] = []
    key_mapper = _to_map_mapper(key_arg, state, ctx, bindings, "key_mapper", before_key)
    value_mapper = _to_map_mapper(value_arg, state, ctx, bindings, "value_mapper", before_value)
    nested_helpers = ctx.pending_local_helpers[start:]
    del ctx.pending_local_helpers[start:]
    if key_mapper is None or value_mapper is None:
        for role, arg, mapper in (("key", key_arg, key_mapper), ("value", value_arg, value_mapper)):
            if mapper is None:
                ctx.diagnostics.record(
                    arg,
                    supported=False,
                    reason=f"Collectors.toMap {role} mapper requires manual translation",
                )
        # Re-translating a statement-valued lambda as a call argument can emit invalid Python.
        ctx.diagnostics.imports.need_todo_sentinel()
        return f"__j2py_todo__({node.text!r})"

    # The helper closes over the filters and both mappers. Its locals must not
    # hide their captures or the loop variable (for example, 'result' in 'results').
    items = state.unused_name("source")
    result = state.unused_name("result")
    key = state.unused_name("key")
    value = state.unused_name("value")
    null_error = implicit_exception_type(node, "NullPointerException", ctx)
    duplicate_error = implicit_exception_type(node, "IllegalStateException", ctx)
    filter_conds = " and ".join(state.loops[0].filters)
    helper_id = len(ctx.pending_local_helpers) + 1
    outer_names = {
        translate_field_name(name, snake_case=ctx.cfg.snake_case_fields)
        for name in ctx.param_names | ctx.local_names
    }
    helper_name = _unused_name(
        f"_j2py_to_map_{helper_id}", state.reserved | outer_names | {state.item_name}
    )
    parameter, returns = items, ""
    if ctx.cfg.emit_type_hints:
        element = translate_type_annotation(element_type, ctx) if element_type else "Any"
        parameter = f"{items}: Iterable[{element}]"
        output = _to_map_output_type(node, ctx)
        returns = f" -> {output}"
        ctx.diagnostics.imports.need_line("from collections.abc import Iterable")
        ctx.diagnostics.imports.need_type_annotation(element)
        ctx.diagnostics.imports.need_type_annotation(output)
    captures, arguments = captured
    if captures:
        parameter = f"{parameter}, {captures}"
        source = f"{source}, {arguments}"
    helper_lines = [
        f"        def {helper_name}({parameter}){returns}:",
        *("    " + line if line else "" for helper in nested_helpers for line in helper),
    ]
    # Java evaluates the bound references left to right when the collector
    # is created, even for an empty stream or when every item is filtered out.
    for mapper, (receiver, method) in bindings.items():
        target = state.unused_name(f"{mapper}_receiver")
        helper_lines.extend(
            [
                f"            {target} = {receiver}",
                f"            if {target} is None:",
                f'                raise {null_error}("null receiver in Collectors.toMap")',
                f"            {mapper} = {target}.{method}",
            ]
        )
    helper_lines.extend(
        [
            f"            {result} = {{}}",
            f"            for {state.item_name} in {items}:",
        ]
    )
    if filter_conds:
        helper_lines.append(f"                if not ({filter_conds}):")
        helper_lines.append("                    continue")
    helper_lines.extend(
        [
            *(f"                {line}" for line in before_key),
            f"                {key} = {key_mapper}",
            *(f"                {line}" for line in before_value),
            f"                {value} = {value_mapper}",
            f"                if {value} is None:",
            f'                    raise {null_error}("null value in Collectors.toMap")',
            f"                if {key} in {result}:",
            f'                    raise {duplicate_error}("duplicate key in Collectors.toMap")',
            f"                {result}[{key}] = {value}",
            f"            return {result}",
        ]
    )
    ctx.pending_local_helpers.append(helper_lines)
    return f"{helper_name}({source})"


def _to_map_output_type(node: JavaNode, ctx: TranslationContext) -> str:
    """Use the declared map type only when this collector supplies the whole value."""
    target = node.node.parent
    while target is not None and target.type == "parenthesized_expression":
        target = target.parent
    if target is not None and target.type == "return_statement":
        while target is not None and target.type not in {"method_declaration", "lambda_expression"}:
            target = target.parent
    elif target is not None and target.type == "variable_declarator":
        target = target.parent
    if target is not None and target.type in {"method_declaration", "local_variable_declaration"}:
        type_node = JavaNode(target, node.source).child_by_field("type")
        if type_node is not None:
            annotation = translate_type_annotation(type_node.text, ctx)
            if annotation.startswith("dict["):
                return annotation
    return "dict[Any, Any]"


_JDK_MAPPER_TYPES = {
    "Character": "java.lang.Character",
    "Double": "java.lang.Double",
    "Integer": "java.lang.Integer",
    "Long": "java.lang.Long",
    "Math": "java.lang.Math",
    "String": "java.lang.String",
    "System": "java.lang.System",
    "Arrays": "java.util.Arrays",
    "Collections": "java.util.Collections",
    "EnumSet": "java.util.EnumSet",
    "Objects": "java.util.Objects",
    "Optional": "java.util.Optional",
    "Function": "java.util.function.Function",
}


def _unsupported_mapper_call(
    arg: JavaNode, element_type: str | None, ctx: TranslationContext
) -> bool:
    """Check JDK owners and argument types before lowering a reference or lambda."""
    bindings = ctx.name_resolver.bindings
    parameters = arg.child_by_field("parameters")
    params = _lambda_parameters(parameters, ctx) if parameters else []
    parameter = params[0][0] if len(params) == 1 else None
    body = arg.child_by_field("body")
    direct = unwrap_parens(body) if body and _forwarding_mapper_call(arg, ctx) else arg
    for call in arg.find_all("method_reference", "method_invocation"):
        owner: JavaNode | None
        if call.type == "method_reference" and call.named_children:
            owner = unwrap_parens(call.named_children[0])
        else:
            owner = call.child_by_field("object")
        raw = owner.text if owner is not None else ""
        receiver_type = java_expression_type(owner, ctx) if owner else None
        target = (receiver_type or raw).partition("<")[0]
        if raw in {"", "this"}:
            target = ctx.containing_class_name or ""
        declaration = bindings.declared_classes.get(
            bindings.concrete_type_paths.get(target, target)
        )
        method = call.child_by_field("name")
        if owner is None and method and method.text in FLOATING_MATH_METHODS:
            imported = ctx.static_method_imports.get(method.text)
            local = declaration is not None and any(
                m.name == method.text and len(m.param_types) == 1 for m in declaration.methods
            )
            # A direct call goes through declared overload resolution below.
            if (
                not imported
                and "java.lang.Math" in ctx.wildcard_static_imports.values()
                and (not local or call.node.id != direct.node.id)
            ):
                return True
            if (
                local
                and imported == f"java.lang.Math.{method.text}"
                and call.node.id != direct.node.id
            ):
                return True
        # Only a direct call goes through the mapper's precision conversion.
        if (
            declaration is not None
            and call.node.id != direct.node.id
            and method
            and any(
                m.name == method.text
                and len(m.param_types) == 1
                and m.param_types[0] in {"float", "double"}
                for m in declaration.methods
            )
        ):
            return True
        expected = _JDK_MAPPER_TYPES.get(raw.rsplit(".", 1)[-1])
        if not expected or owner is None:
            continue
        if raw == parameter or has_local_type_before(owner, raw):
            return True
        if declaration is not None or receiver_type is not None:
            # Only direct references and forwarding lambdas bind a declared
            # owner. A composed expression could select a JDK rule by name.
            if call.node.id != direct.node.id:
                return True
            if call.type != "method_reference" and declaration is None:
                return True
            continue
        if raw in ctx.nested_class_names:
            # Several declarations with the same name have no unique file path.
            return True
        actual = bindings.java_type_imports.get(raw, raw if "." in raw else expected)
        if actual != expected:
            return True
        if actual not in {"java.lang.String", "java.lang.Math"}:
            continue
        conversion = "abs" if actual == "java.lang.Math" else "valueOf"
        if call.type == "method_reference":
            if call.node.id != arg.node.id or call.children[-1].text != conversion:
                continue
            value_type = element_type
        else:
            args = _collector_invocation_arguments(call)
            if method is None or method.text != conversion or len(args) != 1:
                continue
            value = unwrap_parens(args[0])
            if value.text != parameter:
                # A computed argument has its own type, independent of the
                # stream's element type. Leave arithmetic to the expression rule.
                value_type = java_expression_type(value, ctx)
                if value_type is None:
                    continue
            else:
                value_type = element_type
        if value_type is None:
            return True
        # Lists and char[] both lower to Python lists. Only the latter
        # selects the String.valueOf overload that joins characters.
        if conversion == "valueOf" and java_type_shape(value_type, ctx.cfg).category in {
            "collection",
            "map",
        }:
            return True
    return False


def _to_map_mapper(
    arg: JavaNode,
    state: StreamPipelineState,
    ctx: TranslationContext,
    bindings: dict[str, tuple[str, str]],
    role: str,
    before: list[str],
) -> str | None:
    arg = unwrap_parens(arg)
    item = state.item_name
    element_type = state.element_java_type
    # Keep the pre-erasure item type for collection and array rendering checks.
    source_type = element_type or _stream_parameter_type(arg, None)
    if _unsupported_mapper_call(arg, source_type, ctx):
        return None
    if arg.type == "method_invocation" and _is_function_identity(arg, ctx):
        return item
    if arg.type == "lambda_expression":
        if any(arg.find_all("assignment_expression", "update_expression")):
            return None
        forwarded = _forwarding_mapper_call(arg, ctx)
        if forwarded is not None:
            receiver, method_name = forwarded
            return _to_map_forwarding_call(arg, receiver, method_name, state, ctx, before)
    if arg.type == "method_reference" and arg.named_children:
        owner = unwrap_parens(arg.named_children[0])
        receiver_type = (
            ctx.containing_class_name if owner.type == "this" else java_expression_type(owner, ctx)
        )
        if owner.type == "this" or (
            owner.type == "identifier"
            and (
                receiver_type is not None
                or owner.text in ctx.expression_aliases
                or owner.text in ctx.local_names
                or owner.text in ctx.param_names
            )
        ):
            types = ctx.name_resolver.bindings
            raw = (receiver_type or "").split("<", 1)[0]
            target = types.concrete_type_paths.get(raw, raw)
            simple = java_type_simple_name(raw)
            if target in types.declared_classes:
                call = _declared_mapper_binding(
                    arg, target, state, ctx, arg.children[-1].text, is_static=False
                )
                if call is None:
                    return None
                method, argument = call
            elif simple in ctx.cfg.type_map or simple in ctx.cfg.collection_map:
                # A lowered receiver such as str has no Java charAt method to bind.
                return None
            else:
                method = translate_method_name(
                    arg.children[-1].text, snake_case=ctx.cfg.snake_case_methods
                )
                argument = item
            name = state.unused_name(role)
            bindings[name] = (translate_expression(owner, ctx), method)
            return f"{name}({argument})"
        return _to_map_method_reference(arg, state, ctx)
    return _stream_map_expression(arg, item, ctx, element_type)


def _forwarding_mapper_call(
    arg: JavaNode, ctx: TranslationContext
) -> tuple[JavaNode | None, str] | None:
    """Recognise x -> f(x) without erasing casts, extra operations or other arguments."""
    parameters = arg.child_by_field("parameters")
    body = arg.child_by_field("body")
    if parameters is None or body is None:
        return None
    call = unwrap_parens(body)
    if call.type != "method_invocation":
        return None
    args = _collector_invocation_arguments(call)
    params = _lambda_parameters(parameters, ctx)
    if len(args) != 1 or len(params) != 1 or unwrap_parens(args[0]).text != params[0][0]:
        return None
    owner = call.child_by_field("object")
    if owner is not None and any(
        node.text == params[0][0] for node in owner.find_all("identifier")
    ):
        # An expression such as x -> x.compareTo(x) requires the lambda's alias scope.
        return None
    method = call.child_by_field("name")
    return (owner, method.text) if method is not None else None


def _to_map_forwarding_call(
    arg: JavaNode,
    owner: JavaNode | None,
    method: str,
    state: StreamPipelineState,
    ctx: TranslationContext,
    before: list[str],
) -> str | None:
    """Use the reference rules, but evaluate a lambda's receiver on each call."""
    types = ctx.name_resolver.bindings
    owner = unwrap_parens(owner) if owner else None
    raw = owner.text if owner else ""
    current = ctx.containing_class_name or ""
    receiver_type = java_expression_type(owner, ctx) if owner else None
    if owner and owner.type == "method_invocation" and receiver_type is None:
        # A declared factory can return null. A static method still resolves
        # against its declared return type, without dereferencing the result.
        factory = owner.child_by_field("name")
        qualifier = owner.child_by_field("object")
        declared = current
        if qualifier and qualifier.type != "this":
            declared = java_expression_type(qualifier, ctx) or qualifier.text
        declared = types.concrete_type_paths.get(declared, declared)
        if factory and declared in types.declared_classes:
            arity = len(_collector_invocation_arguments(owner))
            returns = {
                m.return_type
                for m in types.declared_classes[declared].methods
                if m.name == factory.text and len(m.param_types) == arity
            }
            if len(returns) > 1:
                return None
            if returns:
                receiver_type = returns.pop()
    target = (receiver_type or raw).split("<", 1)[0] if raw not in {"", "this"} else current
    target = types.concrete_type_paths.get(target, target)
    if target in types.declared_classes:
        candidates = {
            m.is_static
            for m in types.declared_classes[target].methods
            if m.name == method and len(m.param_types) == 1
        }
        if len(candidates) == 1:
            is_static = candidates.pop()
            call = _declared_mapper_binding(arg, target, state, ctx, method, is_static=is_static)
            if call is None:
                return None
            name, argument = call
            receiver = target
            if not is_static:
                receiver = translate_expression(owner, ctx) if owner is not None else "self"
            elif owner is not None and receiver_type is not None:
                # Evaluate the expression after the filter and before unboxing
                # this argument. Java discards even a null qualifier here.
                start = len(ctx.hoisted_pre_stmts)
                expression = translate_expression(owner, ctx)
                before.extend(ctx.hoisted_pre_stmts[start:])
                del ctx.hoisted_pre_stmts[start:]
                before.append(f"{state.unused_name('_receiver')} = {expression}")
            return f"{receiver}.{name}({argument})"
        if raw.rsplit(".", 1)[-1] in _JDK_MAPPER_TYPES:
            # An inherited or ambiguous project method must not fall back to the JDK.
            return None
    elif receiver_type is None and raw.removeprefix("java.lang.") in {
        "Math",
        "Integer",
        "Long",
        "Double",
    }:
        return translate_known_static_method_invocation(
            arg,
            raw_receiver=raw,
            method_name=method,
            arg_nodes=[],
            args=[state.item_name],
            ctx=ctx,
            reference_arg_type=_stream_parameter_type(arg, state.element_java_type),
        )
    return _stream_map_expression(arg, state.item_name, ctx, state.element_java_type)


def _declared_mapper_binding(
    arg: JavaNode,
    target: str,
    state: StreamPipelineState,
    ctx: TranslationContext,
    method: str,
    *,
    is_static: bool,
) -> tuple[str, str] | None:
    """Resolve a unary mapper and its argument before Python erases Java widths."""
    declaration = ctx.name_resolver.bindings.declared_classes[target]
    unary = [
        m
        for m in declaration.methods
        if m.name == method and m.is_static == is_static and len(m.param_types) == 1
    ]
    if not unary:
        return None
    element_type = _stream_parameter_type(arg, state.element_java_type)
    targets = ctx.overload_call_targets.get(method) if target == ctx.containing_class_name else None
    parameter = ""
    if targets or len(unary) > 1:
        if not targets or not element_type:
            return None
        match = source_overload_target(targets, [element_type], ctx.cfg)
        if match is None:
            return None
        branch, unbox = match
        if branch.is_static != is_static:
            return None
        name = branch.helper_name
    else:
        name = translate_method_name(method, snake_case=ctx.cfg.snake_case_methods)
        if is_static:
            aliases = ctx.module_static_instance_static_aliases.get(declaration.name, {})
            name = aliases.get(name, name)
        parameter = unary[0].param_types[0]
        unbox = parameter in {"boolean", "byte", "char", "short", "int", "long", "float", "double"}
    argument = state.item_name
    if unbox:
        argument = _unbox_argument(
            arg, argument, element_type, ctx, promote_char=parameter != "char"
        )
        if parameter in {"float", "double"}:
            if not element_type:
                return None
            if java_type_simple_name(element_type) in {"float", "Float", "double", "Double"}:
                argument = f"float({argument})"
            else:
                argument = _widen_integral(argument, parameter, ctx)
    return name, argument


def _to_map_method_reference(
    arg: JavaNode, state: StreamPipelineState, ctx: TranslationContext
) -> str | None:
    item = state.item_name
    element_type = state.element_java_type
    owner = arg.named_children[0]
    method = arg.children[-1].text
    # Binding computed receivers once (even for an empty stream) requires
    # an additional temporary outside the loop.
    if method == "new" or any(
        owner.find_all("method_invocation", "object_creation_expression", "array_access")
    ):
        return None
    if is_class_literal_reference(arg):
        return _stream_map_expression(arg, item, ctx)

    # A qualified type such as java.lang.String is not a bound expression.
    package, _, simple = owner.text.rpartition(".")
    qualified_jdk = package == "java.lang" or owner.text == "java.util.Objects"
    if not qualified_jdk and not owner.text[:1].isupper():
        return None

    bindings = ctx.name_resolver.bindings
    target = bindings.concrete_type_paths.get(owner.text, owner.text)
    declaration = bindings.declared_classes.get(target)
    if declaration is not None:
        if declaration.is_record:
            return record_component_read(arg, declaration, method, item, ctx)
        methods = [m for m in declaration.methods if m.name == method]
        if any(m.is_static and len(m.param_types) == 1 for m in methods):
            if any(not m.is_static and not m.param_types for m in methods):
                return None
            call = _declared_mapper_binding(arg, target, state, ctx, method, is_static=True)
            if call is None:
                return None
            name, argument = call
            return f"{target}.{name}({argument})"
    elif (not package or qualified_jdk) and simple in {
        "String",
        "Integer",
        "Long",
        "Double",
        "Math",
        "Objects",
    }:
        # A JDK reference can be a one-argument static (String::valueOf)
        # or a zero-argument instance method (String::length).
        if simple != "String" or method == "valueOf":
            return translate_known_static_method_invocation(
                arg,
                raw_receiver=owner.text,
                method_name=method,
                arg_nodes=[],
                args=[item],
                ctx=ctx,
                reference_arg_type=element_type,
            )
        if method in {"length", "isEmpty"}:
            length = _checked_read(arg, "_j2py_utf16_length", [item], ctx)
            return length if method == "length" else f"{length} == 0"
        # str(None) would accept a null receiver, and strip() removes
        # different characters from Java trim(). Leave both for review.
        if method not in {"toUpperCase", "toLowerCase"}:
            return None
        return translate_jdk_instance_method_invocation(
            arg,
            method_name=method,
            receiver=item,
            raw_receiver=owner.text,
            receiver_nodes=[],
            arg_nodes=[],
            arg_expressions=[],
            args="",
            ctx=ctx,
        )
    if qualified_jdk or (
        element_type and java_type_simple_name(element_type) != java_type_simple_name(owner.text)
    ):
        # An unrelated type may declare a static mapper, not an instance
        # method on the element.
        return None
    return _stream_map_expression(arg, item, ctx)


def _is_collectors_to_list(node: JavaNode | None) -> bool:
    return _is_collectors_call(node, "toList")


def _is_collectors_to_set(node: JavaNode | None) -> bool:
    return _is_collectors_call(node, "toSet")


def _is_collectors_joining(node: JavaNode | None) -> bool:
    return _is_collectors_call(node, "joining")


def _is_collectors_grouping_by(node: JavaNode | None) -> bool:
    return _is_collectors_call(node, "groupingBy")


def _is_collectors_mapping(node: JavaNode | None) -> bool:
    return _is_collectors_call(node, "mapping")


def _is_collectors_to_map(node: JavaNode | None) -> bool:
    return _is_collectors_call(node, "toMap")


def _is_collectors_call(node: JavaNode | None, method_name: str) -> bool:
    if node is None or node.type != "method_invocation":
        return False
    receiver = node.child_by_field("object")
    name = node.child_by_field("name")
    return (
        receiver is not None
        and receiver.text == "Collectors"
        and name is not None
        and name.text == method_name
    )


def _is_stream_identity_mapper(
    arg: JavaNode,
    item_name: str,
    ctx: TranslationContext,
) -> bool:
    if arg.type == "lambda_expression":
        mapped = _lambda_body_expression(arg, ctx, default_alias=item_name)
        return mapped == item_name
    return _is_function_identity(arg, ctx)


def _is_function_identity(arg: JavaNode, ctx: TranslationContext) -> bool:
    if arg.type == "method_invocation":
        receiver = arg.child_by_field("object")
        name = arg.child_by_field("name")
        if receiver is not None and receiver.text == "Function":
            # A member type shadows even an explicit import of the JDK class.
            if "Function" in ctx.nested_class_names:
                return False
            resolved = ctx.name_resolver.resolve_identifier("Function", scope_from_context(ctx))
            imported = ctx.name_resolver.bindings.imported_types.get("Function")
            if resolved.kind == "imported_type":
                if not imported or imported.java_name != "java.util.function.Function":
                    return False
            elif resolved.kind not in {"unknown", "package_type"}:
                return False
        return (
            receiver is not None
            and receiver.text in {"Function", "java.util.function.Function"}
            and name is not None
            and name.text == "identity"
            and _method_invocation_arg_count(arg) == 0
        )
    if arg.type == "method_reference":
        named = arg.named_children
        return len(named) >= 2 and named[0].text == "Function" and named[-1].text == "identity"
    return False


def _is_collectors_mapping_to_list_identity(
    node: JavaNode,
    item_name: str,
    ctx: TranslationContext,
) -> bool:
    """True for Collectors.mapping(identity, Collectors.toList())."""
    if not _is_collectors_mapping(node):
        return False
    mapping_args = _collector_invocation_arguments(node)
    if len(mapping_args) != 2:
        return False
    mapper, downstream = mapping_args
    if not _is_collectors_to_list(downstream):
        return False
    return _is_stream_identity_mapper(mapper, item_name, ctx)


def _method_invocation_arg_count(node: JavaNode | None) -> int | None:
    if node is None or node.type != "method_invocation":
        return None
    args_node = node.child_by_field("arguments") or first_child_by_type(node, "argument_list")
    if args_node is None:
        return 0
    return len(_argument_list_nodes(args_node))


def _collector_invocation_arguments(node: JavaNode | None) -> list[JavaNode]:
    if node is None or node.type != "method_invocation":
        return []
    args_node = node.child_by_field("arguments") or first_child_by_type(node, "argument_list")
    if args_node is None:
        return []
    return _argument_list_nodes(args_node)


def _argument_list_nodes(args_node: JavaNode) -> list[JavaNode]:
    return [child for child in args_node.named_children if not is_comment(child)]
