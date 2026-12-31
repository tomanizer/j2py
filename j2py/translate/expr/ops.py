"""Operator, conditional, and unary expression helpers."""

from __future__ import annotations

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.assignments import _ASSIGN_OR_UPDATE as _ASSIGN_OR_UPDATE
from j2py.translate.expr.assignments import _conditional_value
from j2py.translate.expr.assignments import (
    _desugar_embedded_assign as _desugar_embedded_assign,
)
from j2py.translate.expr.assignments import (
    _translate_assignment_expression as _translate_assignment_expression,
)
from j2py.translate.expr.assignments import (
    _translate_update_expression as _translate_update_expression,
)
from j2py.translate.expr.binary import (
    _translate_binary_expression as _translate_binary_expression,
)
from j2py.translate.expr.facade import translate_expression
from j2py.translate.expr.switch import _switch_condition as _switch_condition
from j2py.translate.expr.switch import _switch_label_values as _switch_label_values
from j2py.translate.expr.switch import (
    _translate_switch_expression as _translate_switch_expression,
)
from j2py.translate.expr.switch import conditional_operand
from j2py.translate.java_types import java_integral_width
from j2py.translate.node_utils import ternary_expression_operands, unwrap_parens


def _translate_ternary_expression(
    node: JavaNode, ctx: TranslationContext, *, return_indent: str | None = None
) -> str:
    operands = ternary_expression_operands(node)
    if operands is None:
        ctx.diagnostics.record(node, supported=False, reason="malformed ternary expression")
        ctx.diagnostics.imports.need_todo_sentinel()
        return f"__j2py_todo__({node.text!r})"
    condition_node, true_node, false_node = operands
    cond_inner = unwrap_parens(condition_node)
    if cond_inner.type in _ASSIGN_OR_UPDATE:
        condition = _desugar_embedded_assign(cond_inner, ctx)
    else:
        condition = translate_expression(condition_node, ctx)
    before_true = len(ctx.hoisted_pre_stmts)
    true_inner = unwrap_parens(true_node)
    if true_inner.type in _ASSIGN_OR_UPDATE:
        if_true = _desugar_embedded_assign(true_inner, ctx)
    else:
        if_true = translate_expression(true_node, ctx)
    before_false = len(ctx.hoisted_pre_stmts)
    false_inner = unwrap_parens(false_node)
    if false_inner.type in _ASSIGN_OR_UPDATE:
        if_false = _desugar_embedded_assign(false_inner, ctx)
    else:
        if_false = translate_expression(false_node, ctx)
    if len(ctx.hoisted_pre_stmts) > before_true:
        return _conditional_value(ctx, condition, if_true, if_false, before_true, before_false)
    positive, test = conditional_operand(if_true), conditional_operand(condition)
    expression = f"{positive} if {test} else {if_false}"
    if return_indent is None or len(f"{return_indent}return {expression}") <= 88:
        return expression
    # Keep the three original operands intact, including any nested conditional.
    pad = return_indent + "    "
    return f"(\n{pad}{positive}\n{pad}if {test}\n{pad}else {if_false}\n{return_indent})"


def _translate_unary_expression(node: JavaNode, ctx: TranslationContext) -> str:
    children = [child for child in node.children if not is_comment(child)]
    named_children = [child for child in node.named_children if not is_comment(child)]
    if not children or not named_children:
        ctx.diagnostics.record(node, supported=False, reason="malformed unary expression")
        return f"__j2py_todo__({node.text!r})"

    operator = children[0].text
    operand_node = named_children[-1]
    if operator == "!":
        operand_inner = unwrap_parens(operand_node)
        if operand_inner.type in _ASSIGN_OR_UPDATE:
            expr = _desugar_embedded_assign(operand_inner, ctx)
            return f"not ({expr})"
        operand = _translate_unary_operand(operand_node, ctx)
        if operand.startswith("not "):
            return operand.removeprefix("not ")
        return f"not {operand}"
    if operator in {"+", "-", "~"}:
        operand = _translate_unary_operand(operand_node, ctx)
        # Nondecimal literals can already be negative at their Java width.
        # Negating MIN_VALUE wraps back to MIN_VALUE.
        if operator == "-" and operand_node.type != "decimal_integer_literal":
            if operand.startswith("-"):
                operand = f"({operand})"
            width = java_integral_width(operand_node, ctx)
            if width:
                ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_signed")
                return f"_j2py_signed(-{operand}, {width})"
        return f"{operator}{operand}"

    ctx.diagnostics.record(node, supported=False, reason=f"unsupported unary operator {operator}")
    return f"__j2py_todo__({node.text!r})"


def _translate_unary_operand(node: JavaNode, ctx: TranslationContext) -> str:
    operand = translate_expression(node, ctx)
    if _unary_operand_needs_parentheses(node):
        return f"({operand})"
    return operand


def _unary_operand_needs_parentheses(node: JavaNode) -> bool:
    while node.type == "parenthesized_expression" and len(node.named_children) == 1:
        node = node.named_children[0]
    return node.type in {"binary_expression", "switch_expression", "ternary_expression"}


__all__ = [
    "_desugar_embedded_assign",
    "_switch_condition",
    "_switch_label_values",
    "_translate_assignment_expression",
    "_translate_binary_expression",
    "_translate_switch_expression",
    "_translate_ternary_expression",
    "_translate_unary_expression",
    "_translate_update_expression",
]
