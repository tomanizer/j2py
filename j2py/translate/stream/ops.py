"""Stream intermediate-operation lowering helpers."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import TypeAlias

from j2py.parse.java_ast import JavaNode
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.lambdas import (
    _lambda_body_expression,
    _lambda_parameters,
    _method_reference_target,
    is_class_literal_reference,
    translate_class_literal_reference,
)
from j2py.translate.java_types import FLOATING_MATH_METHODS
from j2py.translate.node_utils import first_child_by_type
from j2py.translate.rules.naming import translate_field_name, translate_method_name
from j2py.translate.rules.types import translate_type

IntermediateHandler: TypeAlias = Callable[
    [JavaNode, JavaNode | None, "StreamPipelineState", TranslationContext],
    "StreamPipelineState | None",
]

# Names that translated expressions can use without a matching identifier in the Java source.
_GENERATED_NAMES = frozenset({"cast", "math", "self", "threading"})


@dataclass(frozen=True)
class StreamLoop:
    """One ``for`` clause and the filters that run before the next clause."""

    item_name: str
    iterable: str
    filters: tuple[str, ...] = ()


@dataclass(frozen=True)
class StreamPipelineState:
    item_name: str
    current_expr: str
    loops: tuple[StreamLoop, ...]
    post_ops: list[tuple[str, str | None]]
    # The collector runs the step arguments inside its helper, but the caller
    # evaluates the stream source before passing it to the helper.
    step_arguments: tuple[JavaNode, ...]
    # Names a loop variable must not reuse, because a later step can refer to them.
    reserved: frozenset[str]
    element_java_type: str | None = None
    # The current item is a mapped value bound by its own loop clause.
    is_bound: bool = False

    @property
    def is_mapped(self) -> bool:
        return self.is_bound or self.current_expr != self.item_name

    def mapper_type(self, arg: JavaNode) -> str | None:
        """Keep the source type for captures and type-sensitive mapper calls."""
        body = arg.child_by_field("body")
        if body is None:
            return None
        if _stream_parameter_type(arg, None):
            return self.element_java_type
        for node in body.find_all("lambda_expression", "method_invocation"):
            if node.type == "lambda_expression":
                return self.element_java_type
            name = node.child_by_field("name")
            if name and (name.text in FLOATING_MATH_METHODS or name.text == "valueOf"):
                return self.element_java_type
        return None

    def unused_name(self, stem: str) -> str:
        return _unused_name(stem, self.reserved | {loop.item_name for loop in self.loops})

    def with_loop(self, item_name: str, iterable: str, *, is_bound: bool) -> StreamPipelineState:
        return replace(
            self,
            item_name=item_name,
            current_expr=item_name,
            loops=(*self.loops, StreamLoop(item_name, iterable)),
            element_java_type=None,
            is_bound=is_bound,
        )

    def with_filter(self, predicate: str) -> StreamPipelineState:
        last = self.loops[-1]
        return replace(
            self,
            loops=(*self.loops[:-1], replace(last, filters=(*last.filters, predicate))),
        )


def initial_stream_state(
    source: str,
    element_java_type: str | None,
    item_stem: str,
    operations: list[tuple[str, JavaNode | None]],
    ctx: TranslationContext,
) -> StreamPipelineState:
    reserved = _reserved_loop_names(operations, ctx)
    item_name = _unused_name(item_stem, reserved)
    return StreamPipelineState(
        item_name=item_name,
        current_expr=item_name,
        loops=(StreamLoop(item_name, source),),
        post_ops=[],
        step_arguments=tuple(arg for _, arg in operations if arg is not None),
        reserved=reserved,
        element_java_type=element_java_type,
    )


def _unused_name(stem: str, taken: frozenset[str]) -> str:
    name = stem
    suffix = 2
    while name in taken:
        name = f"{stem}_{suffix}"
        suffix += 1
    return name


def _reserved_loop_names(
    operations: list[tuple[str, JavaNode | None]],
    ctx: TranslationContext,
) -> frozenset[str]:
    """Names that the steps of one pipeline can refer to besides their own item.

    A step's own lambda parameter is not reserved: it is replaced by the loop variable.
    """
    reserved = {*_GENERATED_NAMES, *ctx.expression_aliases.values()}
    variables = ctx.param_names | ctx.local_names
    for _operation, arg in operations:
        for mapper in _step_mappers(arg):
            names = set(_referenced_names(mapper))
            if mapper.type == "lambda_expression":
                params_node = mapper.child_by_field("parameters")
                if params_node is not None:
                    names -= {raw for raw, _name, _type in _lambda_parameters(params_node, ctx)}
            # Types and constants keep their capitals, so ``Status`` cannot clash with ``status``.
            # A parameter or local is always converted, even one declared as ``Limit``.
            reserved |= {
                name
                if name[:1].isupper() and name not in variables
                else translate_field_name(name, snake_case=ctx.cfg.snake_case_fields)
                for name in names
            }
    return frozenset(reserved)


def _step_mappers(arg: JavaNode | None) -> list[JavaNode]:
    """The step's argument, or each mapper inside a ``Collectors`` call."""
    if arg is None:
        return []
    receiver = arg.child_by_field("object") if arg.type == "method_invocation" else None
    if receiver is None or receiver.text != "Collectors":
        return [arg]
    args_node = arg.child_by_field("arguments")
    children = args_node.named_children if args_node is not None else []
    return [mapper for child in children for mapper in _step_mappers(child)]


def _referenced_names(node: JavaNode) -> Iterator[str]:
    """Identifiers under *node*, leaving out the member names in ``a.member``."""
    if node.type == "identifier":
        yield node.text
        return
    children = node.named_children
    if node.type == "method_reference":
        children = children[:1]
    member_field = {"method_invocation": "name", "field_access": "field"}.get(node.type)
    member = node.child_by_field(member_field) if member_field is not None else None
    for child in children:
        if member is None or child.node.id != member.node.id:
            yield from _referenced_names(child)


def _stream_helper_captures(
    node: JavaNode, ctx: TranslationContext, expressions: tuple[JavaNode, ...]
) -> tuple[str, str] | None:
    """Pass enclosing lambda values used by the helper's expressions into its scope."""
    referenced = {name for expr in expressions for name in _referenced_names(expr)}
    captures: dict[str, str] = {}
    parent = node.node.parent
    while parent is not None and parent.type not in {
        "method_declaration",
        "constructor_declaration",
    }:
        if parent.type == "lambda_expression":
            params = JavaNode(parent, node.source).child_by_field("parameters")
            if params is not None:
                for raw, name, hint in _lambda_parameters(params, ctx):
                    if raw in referenced:
                        # An earlier map or flatMap may have changed the element's
                        # Java width. Python annotations cannot distinguish int and long.
                        if raw not in ctx.variable_java_types:
                            return None
                        alias = ctx.expression_aliases.get(raw, name)
                        captures[alias] = hint or ctx.variable_types.get(raw, "Any")
        parent = parent.parent

    arguments = ", ".join(captures)
    if not captures or not ctx.cfg.emit_type_hints:
        return arguments, arguments
    for hint in captures.values():
        ctx.diagnostics.imports.need_type_annotation(hint)
    return ", ".join(f"{name}: {hint}" for name, hint in captures.items()), arguments


def translate_stream_intermediates(
    node: JavaNode,
    operations: list[tuple[str, JavaNode | None]],
    state: StreamPipelineState,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    current_state = state
    for operation, arg in operations:
        handler = _INTERMEDIATE_HANDLERS.get(operation)
        if handler is None:
            _record_unsupported_intermediate(node, operation, ctx)
            return None
        next_state = handler(node, arg, current_state, ctx)
        if next_state is None:
            return None
        current_state = next_state

    return current_state


def _translate_map_intermediate(
    node: JavaNode,
    arg: JavaNode | None,
    state: StreamPipelineState,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    if arg is None:
        _record_unsupported_intermediate(node, "map", ctx)
        return None
    if _reject_after_post_ops(node, "map", state.post_ops, ctx):
        return None
    bound = _bind_mapped_value(node, state, arg, ctx)
    if bound is None:
        return None
    state = bound
    mapped = _stream_map_expression(arg, state.item_name, ctx, state.mapper_type(arg))
    if mapped is None:
        return None
    return replace(state, current_expr=mapped)


def _translate_filter_intermediate(
    node: JavaNode,
    arg: JavaNode | None,
    state: StreamPipelineState,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    if arg is None:
        _record_unsupported_intermediate(node, "filter", ctx)
        return None
    if _reject_after_post_ops(node, "filter", state.post_ops, ctx):
        return None
    bound = _bind_mapped_value(node, state, arg, ctx)
    if bound is None:
        return None
    state = bound
    predicate = _stream_map_expression(arg, state.item_name, ctx, state.element_java_type)
    if predicate is None:
        return None
    return state.with_filter(predicate)


def _translate_flatmap_intermediate(
    node: JavaNode,
    arg: JavaNode | None,
    state: StreamPipelineState,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    if arg is None:
        _record_unsupported_intermediate(node, "flatMap", ctx)
        return None
    if _reject_after_post_ops(node, "flatMap", state.post_ops, ctx):
        return None
    if arg.type == "lambda_expression":
        bound = _bind_mapped_value(node, state, arg, ctx)
        if bound is None:
            return None
        state = bound
    binding = _stream_flatmap_binding(arg, state.item_name, state.current_expr, ctx)
    if binding is None:
        _record_unsupported_intermediate(node, "flatMap", ctx)
        return None
    inner_stem, inner_iterable = binding
    return state.with_loop(state.unused_name(inner_stem), inner_iterable, is_bound=False)


def _translate_distinct_intermediate(
    node: JavaNode,
    arg: JavaNode | None,
    state: StreamPipelineState,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    return replace(state, post_ops=[*state.post_ops, ("distinct", None)])


def _translate_sorted_intermediate(
    node: JavaNode,
    arg: JavaNode | None,
    state: StreamPipelineState,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    if arg is not None and state.is_mapped:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="sorted comparator after map requires mapped-value translation",
        )
        return None
    sorted_key = _stream_map_expression(arg, state.item_name, ctx) if arg is not None else None
    return replace(state, post_ops=[*state.post_ops, ("sorted", sorted_key)])


def _record_unsupported_intermediate(
    node: JavaNode,
    operation: str,
    ctx: TranslationContext,
) -> None:
    ctx.diagnostics.record(
        node,
        supported=False,
        reason=f"unsupported stream intermediate: {operation}",
    )


def _reject_after_post_ops(
    node: JavaNode,
    operation: str,
    post_ops: list[tuple[str, str | None]],
    ctx: TranslationContext,
) -> bool:
    if not post_ops:
        return False
    ctx.diagnostics.record(
        node,
        supported=False,
        reason=(f"stream {operation} after sorted/distinct requires order-preserving translation"),
    )
    return True


def _bind_mapped_value(
    node: JavaNode,
    state: StreamPipelineState,
    arg: JavaNode,
    ctx: TranslationContext,
) -> StreamPipelineState | None:
    """Give an earlier ``map`` result a name before the next step uses it.

    ``for y in [expr]`` evaluates the earlier mapper exactly once per element and keeps
    Java's grouping. Substituting the expression text would do neither.
    """
    if state.current_expr == state.item_name:
        return state
    if not _is_valid_loop_iterable(state.current_expr):
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="mapped value with an assignment cannot be reused by a later stream step",
        )
        return None
    stem = _lambda_parameter_name(arg, ctx) if arg.type == "lambda_expression" else None
    name = state.unused_name(stem or "mapped")
    return state.with_loop(name, f"[{state.current_expr}]", is_bound=True)


def _is_valid_loop_iterable(expression: str) -> bool:
    """Python rejects ``:=`` anywhere in a comprehension's iterable."""
    try:
        parsed = ast.parse(expression, mode="eval")
    except SyntaxError:
        return False
    return not any(isinstance(item, ast.NamedExpr) for item in ast.walk(parsed))


def _lambda_parameter_name(arg: JavaNode, ctx: TranslationContext) -> str | None:
    params_node = arg.child_by_field("parameters")
    params = _lambda_parameters(params_node, ctx) if params_node is not None else []
    if len(params) != 1:
        return None
    name = params[0][1]
    # Java allows ``$`` in names; Python does not. ``_j2py`` names are runtime helpers.
    return name if name.isidentifier() and not name.startswith("_j2py") else None


def _stream_comprehension_suffix(loops: tuple[StreamLoop, ...]) -> str:
    clauses: list[str] = []
    for loop in loops:
        clauses.append(f"for {loop.item_name} in {loop.iterable}")
        if loop.filters:
            clauses.append(f"if {' and '.join(loop.filters)}")
    return " ".join(clauses)


def _stream_flatmap_inner_item_name(outer_item_name: str, ctx: TranslationContext) -> str:
    for stem in (f"{outer_item_name}_item", f"{outer_item_name}_element", "item"):
        name = translate_field_name(stem, snake_case=ctx.cfg.snake_case_fields)
        if name != outer_item_name and name.isidentifier():
            return name
    return "item"


def _stream_flatmap_binding(
    arg: JavaNode,
    outer_item_name: str,
    current_expr: str,
    ctx: TranslationContext,
) -> tuple[str, str] | None:
    """Return (inner_loop_var, inner_iterable) for a supported flatMap mapper.

    Supports ``Type::stream`` instance-method references on stream elements
    (e.g. ``List::stream``), plus simple one-argument lambdas whose body
    returns a stream or iterable-like value. Bound references such as
    ``myList::stream`` are rejected so we fall back to the general translated
    chain.
    """
    if arg.type == "lambda_expression":
        inner_name = _stream_flatmap_inner_item_name(outer_item_name, ctx)
        inner_iterable = _lambda_body_expression(arg, ctx, default_alias=current_expr)
        if inner_iterable is None:
            return None
        inner_iterable = _strip_terminal_stream_call(inner_iterable)
        return inner_name, inner_iterable

    if arg.type == "method_reference":
        named = arg.named_children
        if len(named) >= 2 and named[-1].text == "stream" and named[0].text[:1].isupper():
            inner_name = _stream_flatmap_inner_item_name(outer_item_name, ctx)
            inner_iterable = current_expr
            return inner_name, inner_iterable
    return None


def _strip_terminal_stream_call(expression: str) -> str:
    suffix = ".stream()"
    if expression.endswith(suffix):
        return expression[: -len(suffix)]
    return expression


def _apply_stream_post_ops(
    base: str,
    post_ops: list[tuple[str, str | None]],
    item_name: str,
) -> str:
    for operation, key in post_ops:
        if operation == "sorted":
            base = f"sorted({base}, key=lambda {item_name}: {key})" if key else f"sorted({base})"
        elif operation == "distinct":
            base = f"list(dict.fromkeys({base}))"
    return base


def _stream_parameter_type(arg: JavaNode, inferred: str | None) -> str | None:
    """A Function<? super T, ...> lambda may declare a supertype of the item."""
    if arg.type != "lambda_expression":
        return inferred
    params = arg.child_by_field("parameters")
    formal = first_child_by_type(params, "formal_parameter") if params else None
    if formal is None:
        return inferred
    declared = formal.child_by_field("type")
    if declared is None or declared.text == "var":
        return inferred
    # Java also permits array dimensions after the parameter name.
    dims = formal.child_by_field("dimensions")
    return declared.text + (dims.text if dims else "")


def _stream_map_expression(
    arg: JavaNode, item_name: str, ctx: TranslationContext, element_type: str | None = None
) -> str | None:
    if arg.type == "lambda_expression":
        params = arg.child_by_field("parameters")
        parameter = _stream_parameter_type(arg, element_type)
        names = _lambda_parameters(params, ctx) if parameter and params is not None else []
        if parameter and len(names) == 1:
            raw = names[0][0]
            ctx = replace(
                ctx,
                expression_aliases=ctx.expression_aliases.copy(),
                stream_element_types={**ctx.stream_element_types, raw: element_type},
                variable_java_types={**ctx.variable_java_types, raw: parameter},
                variable_types={**ctx.variable_types, raw: translate_type(parameter, ctx.cfg)},
            )
        return _lambda_body_expression(arg, ctx, default_alias=item_name)
    if arg.type == "method_reference":
        if is_class_literal_reference(arg):
            return translate_class_literal_reference(arg, item_name, ctx)
        named = arg.named_children
        if len(named) == 1 and arg.children[-1].text == "new":
            return f"{_method_reference_target(named[0], ctx)}({item_name})"
        if len(named) >= 2 and named[0].text[:1].isupper():
            method_name = translate_method_name(
                named[-1].text,
                snake_case=ctx.cfg.snake_case_methods,
            )
            return f"{item_name}.{method_name}()"
        if len(named) >= 2:
            target = _method_reference_target(named[0], ctx)
            method_name = translate_method_name(
                named[-1].text,
                snake_case=ctx.cfg.snake_case_methods,
            )
            return f"{target}.{method_name}({item_name})"
    return None


_INTERMEDIATE_HANDLERS: dict[str, IntermediateHandler] = {
    "distinct": _translate_distinct_intermediate,
    "filter": _translate_filter_intermediate,
    "flatMap": _translate_flatmap_intermediate,
    "map": _translate_map_intermediate,
    "sorted": _translate_sorted_intermediate,
}
