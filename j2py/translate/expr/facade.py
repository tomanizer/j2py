"""Expression facade and router for the rule-based skeleton translator."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.types import infer_expression_py_type
from j2py.translate.rules.literals import translate_literal, translate_string_literal
from j2py.translate.rules.naming import translate_class_name
from j2py.translate.rules.types import translate_type

__all__ = ["infer_expression_py_type", "translate_expression"]

_ExpressionHandler = Callable[[JavaNode, TranslationContext], str]

_LITERAL_NODE_TYPES = {
    "decimal_integer_literal",
    "hex_integer_literal",
    "binary_integer_literal",
    "octal_integer_literal",
    "decimal_floating_point_literal",
    "true",
    "false",
    "null_literal",
    "character_literal",
}

_TYPE_NAME_NODE_TYPES = {"type_identifier", "scoped_type_identifier"}
_PRIMITIVE_TYPE_NODE_TYPES = {"boolean_type", "integral_type", "floating_point_type", "void_type"}


def translate_expression(node: JavaNode | None, ctx: TranslationContext) -> str:
    result = _translate_expression(node, ctx)
    if result.startswith("__j2py_todo__("):
        ctx.diagnostics.imports.need_todo_sentinel()
    return result


def _save_before(
    expression: str, ctx: TranslationContext, position: int, *, name: str = "operand"
) -> str:
    """Evaluate an earlier operand before statements introduced by a later one."""
    from j2py.translate.expr.assignments import _next_temp_id

    saved = f"_j2py_{name}_{_next_temp_id(ctx)}"
    ctx.hoisted_pre_stmts.insert(position, f"{saved} = {expression}")
    return saved


def _ordered_expressions(
    nodes: Iterable[JavaNode],
    ctx: TranslationContext,
    render: _ExpressionHandler = translate_expression,
) -> list[str]:
    """Keep earlier argument values even when later arguments update their variables."""
    expressions: list[str] = []
    saved = 0
    for node in nodes:
        before = len(ctx.hoisted_pre_stmts)
        expression = render(node, ctx)
        if len(ctx.hoisted_pre_stmts) > before:
            for i in range(saved, len(expressions)):
                expressions[i] = _save_before(expressions[i], ctx, before)
                before += 1
            saved = len(expressions)
        expressions.append(expression)
    return expressions


def _translate_expression(node: JavaNode | None, ctx: TranslationContext) -> str:
    if node is None:
        return "None"
    if is_comment(node):
        return ""
    handler = _EXPRESSION_HANDLERS.get(node.type)
    if handler is not None:
        return handler(node, ctx)
    ctx.diagnostics.record(node, supported=False, reason=f"unsupported expression {node.type}")
    return f"__j2py_todo__({node.text!r})"


def _translate_literal_node(node: JavaNode, ctx: TranslationContext) -> str:
    return translate_literal(node.text, ctx.cfg)


def _translate_string_literal_node(node: JavaNode, _ctx: TranslationContext) -> str:
    return translate_string_literal(node.text)


def _translate_identifier_node(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_identifier

    return _translate_identifier(node.text, ctx)


def _translate_type_name_node(node: JavaNode, _ctx: TranslationContext) -> str:
    return translate_class_name(node.text)


def _translate_type_node(node: JavaNode, ctx: TranslationContext) -> str:
    return translate_type(node.text, ctx.cfg)


def _translate_this_node(_node: JavaNode, _ctx: TranslationContext) -> str:
    return "self"


def _translate_super_node(node: JavaNode, ctx: TranslationContext) -> str:
    ctx.diagnostics.record(node, supported=True, reason="translated super expression")
    return "super()"


def _translate_argument_list_node(node: JavaNode, ctx: TranslationContext) -> str:
    args = (child for child in node.named_children if not is_comment(child))
    return ", ".join(_ordered_expressions(args, ctx))


def _translate_parenthesized_node(node: JavaNode, ctx: TranslationContext) -> str:
    named_children = node.named_children
    if len(named_children) == 1:
        return translate_expression(named_children[0], ctx)
    ctx.diagnostics.record(node, supported=False, reason=f"unsupported expression {node.type}")
    return f"__j2py_todo__({node.text!r})"


def _field_access_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_field_access

    return _translate_field_access(node, ctx)


def _array_access_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_array_access

    return _translate_array_access(node, ctx)


def _array_initializer_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_array_initializer

    return _translate_array_initializer(node, ctx)


def _array_creation_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_array_creation

    return _translate_array_creation(node, ctx)


def _class_literal_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_class_literal

    return _translate_class_literal(node, ctx)


def _cast_expression_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_cast_expression

    return _translate_cast_expression(node, ctx)


def _instanceof_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.access import _translate_instanceof_expression

    return _translate_instanceof_expression(node, ctx)


def _assignment_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.ops import _translate_assignment_expression

    return _translate_assignment_expression(node, ctx)


def _update_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.ops import _translate_update_expression

    return _translate_update_expression(node, ctx)


def _method_invocation_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.calls import _translate_method_invocation

    return _translate_method_invocation(node, ctx)


def _lambda_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.lambdas import _translate_lambda_expression

    return _translate_lambda_expression(node, ctx)


def _method_reference_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.lambdas import _translate_method_reference

    return _translate_method_reference(node, ctx)


def _object_creation_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.objects import _translate_object_creation

    return _translate_object_creation(node, ctx)


def _unary_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.ops import _translate_unary_expression

    return _translate_unary_expression(node, ctx)


def _ternary_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.ops import _translate_ternary_expression

    return _translate_ternary_expression(node, ctx)


def _switch_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.ops import _translate_switch_expression

    return _translate_switch_expression(node, ctx)


def _binary_handler(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.expr.ops import _translate_binary_expression

    return _translate_binary_expression(node, ctx)


_EXPRESSION_HANDLERS: dict[str, _ExpressionHandler] = {
    **dict.fromkeys(_LITERAL_NODE_TYPES, _translate_literal_node),
    **dict.fromkeys(_TYPE_NAME_NODE_TYPES, _translate_type_name_node),
    **dict.fromkeys(_PRIMITIVE_TYPE_NODE_TYPES, _translate_type_node),
    "string_literal": _translate_string_literal_node,
    "identifier": _translate_identifier_node,
    "array_type": _translate_type_node,
    "this": _translate_this_node,
    "super": _translate_super_node,
    "field_access": _field_access_handler,
    "array_access": _array_access_handler,
    "array_initializer": _array_initializer_handler,
    "array_creation_expression": _array_creation_handler,
    "class_literal": _class_literal_handler,
    "cast_expression": _cast_expression_handler,
    "instanceof_expression": _instanceof_handler,
    "assignment_expression": _assignment_handler,
    "update_expression": _update_handler,
    "method_invocation": _method_invocation_handler,
    "lambda_expression": _lambda_handler,
    "method_reference": _method_reference_handler,
    "argument_list": _translate_argument_list_node,
    "object_creation_expression": _object_creation_handler,
    "parenthesized_expression": _translate_parenthesized_node,
    "unary_expression": _unary_handler,
    "ternary_expression": _ternary_handler,
    "switch_expression": _switch_handler,
    "binary_expression": _binary_handler,
}
