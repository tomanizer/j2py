"""Stream intermediate-operation lowering helpers."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import TypeAlias

from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_types import translate_type_annotation
from j2py.translate.diagnostics import ImportSet, TranslationContext
from j2py.translate.expr.access import _checked_read
from j2py.translate.expr.facade import translate_expression
from j2py.translate.expr.lambdas import (
    _lambda_body_expression,
    _lambda_parameters,
    _method_reference_target,
    is_class_literal_reference,
    translate_class_literal_reference,
)
from j2py.translate.java_types import FLOATING_MATH_METHODS
from j2py.translate.name_resolution import has_local_type_before, scope_from_context
from j2py.translate.node_utils import first_child_by_type, unwrap_parens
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
    raw_filters: tuple[str, ...] = ()

    @property
    def filters(self) -> tuple[str, ...]:
        """Group each predicate for the join used by comprehensions and collectors."""
        from j2py.translate.expr.switch import conditional_operand

        return tuple(
            conditional_operand(predicate, joined_by_and=len(self.raw_filters) > 1)
            for predicate in self.raw_filters
        )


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
            loops=(*self.loops[:-1], replace(last, raw_filters=(*last.raw_filters, predicate))),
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
    if arg is None:
        return replace(state, post_ops=[*state.post_ops, ("sorted", None)])

    captures = _stream_helper_captures(arg, ctx, (arg,)) if ctx.allow_local_helpers else None
    comparator = (
        _stream_comparator(unwrap_parens(arg), state, ctx) if captures is not None else None
    )
    if comparator is None or captures is None:
        ctx.diagnostics.record(
            arg, supported=False, reason="stream sorted comparator requires manual translation"
        )
        ctx.diagnostics.imports.need_todo_sentinel()
        key = f"__j2py_todo__({arg.text!r})"
    else:
        left, right, element, comparison = comparator
        taken = state.reserved | {
            translate_field_name(name, snake_case=ctx.cfg.snake_case_fields)
            for name in ctx.param_names | ctx.local_names
        }
        adapter = _unused_name("_j2py_cmp_to_key", taken)
        ctx.diagnostics.imports.need_line(f"from functools import cmp_to_key as {adapter}")

        # cmp_to_key needs an explicitly typed callable for type checkers to
        # resolve arithmetic on its otherwise generic operands.
        helper = _unused_name(f"_j2py_compare_{len(ctx.pending_local_helpers) + 1}", taken)
        annotation = returns = ""
        if ctx.cfg.emit_type_hints:
            py_type = translate_type_annotation(element, ctx)
            ctx.diagnostics.imports.need_type_annotation(py_type)
            annotation = f": {py_type}"
            returns = " -> int"
        parameters, arguments = captures
        compare = _unused_name("compare", taken) if parameters else helper
        lines = [
            f"        def {compare}({left}{annotation}, {right}{annotation}){returns}:",
            f"            return {comparison}",
        ]
        if parameters:
            # A comprehension variable exists only while its outer element
            # is being processed. Bind it when creating the sort key.
            key_type = ""
            if ctx.cfg.emit_type_hints:
                key_type = f" -> Callable[[{py_type}], Any]"
                ctx.diagnostics.imports.need_line("from collections.abc import Callable")
                ctx.diagnostics.imports.need_typing("Any")
            lines = [
                f"        def {helper}({parameters}){key_type}:",
                *("    " + line for line in lines),
                f"            return {adapter}({compare})",
            ]
            key = f"{helper}({arguments})"
        else:
            key = f"{adapter}({helper})"
        ctx.pending_local_helpers.append(lines)
    return replace(state, post_ops=[*state.post_ops, ("sorted", key)])


def _jdk_comparator_owner(node: JavaNode, name: str, ctx: TranslationContext) -> bool:
    """Distinguish a java.lang type from a bound receiver with the same spelling."""
    if name in {"java.lang.Integer", "java.lang.String"}:
        return True
    if name not in {"Integer", "String"} or has_local_type_before(node, name):
        return False
    resolved = ctx.name_resolver.resolve_identifier(name, scope_from_context(ctx))
    bindings = ctx.name_resolver.bindings
    imported = bindings.imported_types.get(name)
    return (
        resolved.kind == "imported_type"
        and name not in bindings.compilation_unit_types
        and name not in bindings.file_type_paths
        and bindings.java_type_imports.get(name, f"java.lang.{name}") == f"java.lang.{name}"
        and (imported is None or imported.java_name == f"java.lang.{name}")
    )


def _stream_comparator(
    arg: JavaNode, state: StreamPipelineState, ctx: TranslationContext
) -> tuple[str, str, str, str] | None:
    """Return two operand names, their Java type and the comparison expression."""
    if arg.type == "method_reference":
        target = arg.named_children[0].text
        method = arg.children[-1].text
        if not _jdk_comparator_owner(arg, target, ctx):
            return None
        if target in {"String", "java.lang.String"} and method == "compareTo":
            comparison = _checked_read(arg, "_j2py_utf16_compare", ["a", "b"], ctx)
        elif target in {"Integer", "java.lang.Integer"} and method == "compare":
            comparison = _checked_read(arg, "_j2py_integer_compare", ["a", "b"], ctx)
        else:
            return None
        return "a", "b", target, comparison

    if arg.type != "lambda_expression" or len(state.loops) != 1:
        return None
    params_node = arg.child_by_field("parameters")
    body = arg.child_by_field("body")
    if params_node is None or body is None or body.type == "block":
        return None
    params = _lambda_parameters(params_node, ctx)
    if len(params) != 2 or any(body.find_all("assignment_expression", "update_expression")):
        return None

    aliases: dict[str, str] = {}
    for raw, name, _ in params:
        stem = name if name.isidentifier() and not name.startswith("_j2py") else "item"
        aliases[raw] = _unused_name(stem, state.reserved | frozenset(aliases.values()))
    if len(aliases) != 2:
        return None
    left, right = aliases.values()
    # Both Comparator<T> operands have the same type. An explicit
    # Comparator<? super T> can select a different overloaded method.
    element = _stream_parameter_type(arg, state.element_java_type)
    if element is None:
        return None
    body = unwrap_parens(body)
    # Unbounded shifts and Java's signed shift results can reverse the order.
    # Defer these keys until the operator rules preserve both width and distance.
    for binary in body.find_all("binary_expression"):
        op = binary.child_by_field("operator")
        if op and op.text in {"<<", ">>", ">>>"}:
            return None
    # General compareTo lowering uses Python order. Only lower a direct
    # String comparison here, where the operand types are known.
    for call in body.find_all("method_invocation"):
        method_node = call.child_by_field("name")
        if method_node is None:
            return None
        method = method_node.text
        receiver = call.child_by_field("object")
        if (
            method == "compare"
            and receiver is not None
            and receiver.text.rsplit(".", 1)[-1] == "Integer"
            and (
                receiver.text in aliases or not _jdk_comparator_owner(receiver, receiver.text, ctx)
            )
        ):
            return None
        if method == "indexOf":
            arguments = call.child_by_field("arguments")
            if (
                receiver is None
                or receiver.text not in aliases
                or element not in {"String", "java.lang.String"}
                or not _jdk_comparator_owner(arg, element, ctx)
                or arguments is None
                or len(arguments.named_children) not in {1, 2}
            ):
                return None
        if method == "compareTo":
            arguments = call.child_by_field("arguments")
            if (
                call.node.id != body.node.id
                or element not in {"String", "java.lang.String"}
                or not _jdk_comparator_owner(arg, element, ctx)
                or receiver is None
                or arguments is None
                or len(arguments.named_children) != 1
            ):
                return None
            other = arguments.named_children[0]
            if receiver.text not in aliases or other.text not in aliases:
                return None
            comparison = _checked_read(
                body, "_j2py_utf16_compare", [aliases[receiver.text], aliases[other.text]], ctx
            )
            return left, right, element, comparison
        if method in {"compareToIgnoreCase", "lastIndexOf"}:
            return None

    scope = replace(
        ctx,
        expression_aliases={**ctx.expression_aliases, **aliases},
        local_names=ctx.local_names | set(aliases),
        variable_types=ctx.variable_types.copy(),
        variable_java_types=ctx.variable_java_types.copy(),
        # A helper emitted at method scope cannot see comparator parameters.
        # Keep generated code and its imports local until the body is accepted.
        diagnostics=replace(ctx.diagnostics, imports=ImportSet()),
        body_local_imports=set(),
        pending_local_helpers=[],
        hoisted_pre_stmts=[],
    )
    for raw in aliases:
        scope.variable_java_types[raw] = element
        scope.variable_types[raw] = translate_type(element, ctx.cfg)
    comparison = translate_expression(body, scope)
    if scope.hoisted_pre_stmts or scope.pending_local_helpers:
        return None
    ctx.diagnostics.imports.update(scope.diagnostics.imports)
    ctx.body_local_imports.update(scope.body_local_imports)
    return left, right, element, comparison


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
        if filters := loop.filters:
            clauses.append(f"if {' and '.join(filters)}")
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


def _apply_stream_post_ops(base: str, state: StreamPipelineState) -> str:
    for index, (operation, key) in enumerate(state.post_ops):
        if operation == "sorted":
            if key is None:
                base = f"sorted({base})"
                continue
            # sorted already materializes the sequence. Avoid emitting an
            # identity comprehension around an unfiltered comparator input.
            if (
                index == 0
                and len(state.loops) == 1
                and not state.loops[0].filters
                and not state.is_mapped
            ):
                base = state.loops[0].iterable
            base = f"sorted({base}, key={key})"
        elif operation == "distinct":
            base = f"list(dict.fromkeys({base}))"
    return base


def _stream_parameter_type(arg: JavaNode, inferred: str | None) -> str | None:
    """A mapper or comparator may explicitly accept a supertype of the item."""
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
