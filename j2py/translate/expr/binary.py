"""Binary operator, shift, division, char, null, and string-concat helpers."""

from __future__ import annotations

import ast

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.access import (
    _checked_read,
    _runtime_helper_name,
    _unbox_argument,
    _widen_integral,
    is_boolean_constant,
)
from j2py.translate.expr.assignments import (
    _ASSIGN_OR_UPDATE,
    _conditional_value,
    _desugar_embedded_assign,
)
from j2py.translate.expr.facade import _ordered_expressions, _save_before, translate_expression
from j2py.translate.expr.types import _expression_py_type
from j2py.translate.java_types import (
    is_type_parameter,
    java_expression_type,
    java_integral_width,
    java_type_simple_name,
    reference_type_name,
    resolved_reference_type,
)
from j2py.translate.node_utils import (
    is_get_class_call,
    ternary_expression_operands,
    unwrap_parens,
)
from j2py.translate.rules.literals import java_string_literal_value
from j2py.translate.rules.naming import translate_field_name
from j2py.translate.rules.types import translate_type


def _translate_binary_expression(
    node: JavaNode, ctx: TranslationContext, *, return_indent: str | None = None
) -> str:
    f_string = _translate_string_concat(node, ctx)
    if f_string is not None:
        return f_string
    parts = _binary_parts(node)
    if parts is not None:
        left_node, operator_node, right_node = parts
        operator_text = operator_node.text
        if operator_text in {"==", "!="}:
            test = _translate_class_comparison(node, left_node, right_node, operator_text, ctx)
            if test is not None:
                return test
        if operator_text in {"/", "%"}:
            return _translate_division(node, left_node, right_node, operator_text, ctx)
        if operator_text == ">>>":
            return _translate_unsigned_right_shift(node, left_node, right_node, ctx)
        char_arithmetic = _translate_char_arithmetic(
            node, left_node, right_node, operator_text, ctx
        )
        if char_arithmetic is not None:
            return char_arithmetic
        binary_operator: str | None
        binary_operator = _translate_binary_operator(operator_text)
        if binary_operator is None:
            ctx.diagnostics.record(
                node,
                supported=False,
                reason=f"unsupported binary operator {operator_node.text}",
            )
            return f"__j2py_todo__({node.text!r})"
        null_comparison = _translate_null_comparison(
            left_node,
            right_node,
            binary_operator,
            ctx,
        )
        if null_comparison is not None:
            return null_comparison
        if binary_operator in {"==", "!="} and any(
            unwrap_parens(side).type == "this" or is_boolean_constant(side, ctx)
            for side in (left_node, right_node)
        ):
            binary_operator = "is" if binary_operator == "==" else "is not"
        compares_objects, identity = False, None
        if binary_operator in {"==", "!="}:
            identity = _reference_comparison(left_node, right_node, ctx)
            compares_objects = identity in {"erased", "unknown"}
            if identity == "project":
                binary_operator = "is" if binary_operator == "==" else "is not"
        left = _translate_binary_operand(left_node, operator_text, ctx, is_right=False)
        before_right = len(ctx.hoisted_pre_stmts)
        right = _translate_binary_operand(right_node, operator_text, ctx, is_right=True)
        after_right = len(ctx.hoisted_pre_stmts)
        if operator_text in _COMPARISON_OPERATORS:
            left = _promote_comparison_operand(left_node, left, right_node, ctx)
            right = _promote_comparison_operand(right_node, right, left_node, ctx)
        if after_right > before_right:
            if operator_text == "&&":
                return _conditional_value(ctx, left, right, "False", before_right, after_right)
            if operator_text == "||":
                return _conditional_value(ctx, left, "True", right, before_right, before_right)
            left = _save_before(left, ctx, before_right)
        if compares_objects:
            helper = _runtime_helper_name("_j2py_same_reference", ctx)
            negation = "not " if binary_operator == "!=" else ""
            widen = ", primitive=True" if identity == "unknown" else ""
            return f"{negation}{helper}({left}, {right}{widen})"
        expression = f"{left} {binary_operator} {right}"
        if (
            return_indent is not None
            and operator_text in {"&&", "||"}
            and len(f"{return_indent}return {expression}") > 88
        ):
            pad = return_indent + "    "
            return f"(\n{pad}{left}\n{pad}{binary_operator} {right}\n{return_indent})"
        if operator_text in {"+", "-", "*"}:
            width = java_integral_width(node, ctx)
            if width:
                ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_signed")
                return f"_j2py_signed({expression}, {width})"
            if _expression_py_type(node, ctx) == "int":
                ctx.diagnostics.warn(
                    node, reason="unknown Java arithmetic width; verify signed overflow"
                )
        return expression

    ctx.diagnostics.record(node, supported=False, reason="malformed binary expression")
    return f"__j2py_todo__({node.text!r})"


def _binary_parts(node: JavaNode) -> tuple[JavaNode, JavaNode, JavaNode] | None:
    if node.type != "binary_expression":
        return None
    children = [child for child in node.children if not is_comment(child)]
    if len(children) < 3:
        return None
    return children[0], children[1], children[2]


def _translate_binary_operator(operator: str) -> str | None:
    operators = {
        "&&": "and",
        "||": "or",
        "==": "==",
        "!=": "!=",
        ">": ">",
        ">=": ">=",
        "<": "<",
        "<=": "<=",
        "+": "+",
        "-": "-",
        "*": "*",
        "%": "%",
        "&": "&",
        "|": "|",
        "^": "^",
        "<<": "<<",
        ">>": ">>",
    }
    return operators.get(operator)


_BINARY_PRECEDENCE: dict[str, int] = {
    "||": 1,
    "&&": 2,
    "|": 3,
    "^": 4,
    "&": 5,
    "==": 6,
    "!=": 6,
    "<": 7,
    "<=": 7,
    ">": 7,
    ">=": 7,
    "<<": 8,
    ">>": 8,
    ">>>": 8,
    "+": 9,
    "-": 9,
    "*": 10,
    "/": 10,
    "%": 10,
}


def _translate_binary_operand(
    node: JavaNode,
    parent_operator: str,
    ctx: TranslationContext,
    *,
    is_right: bool,
) -> str:
    # Assignment/update nodes - whether bare or wrapped in parens - must be desugared.
    inner = unwrap_parens(node)
    if inner.type in _ASSIGN_OR_UPDATE:
        return _desugar_embedded_assign(inner, ctx)
    if node.type != "parenthesized_expression" or len(node.named_children) != 1:
        expression = translate_expression(node, ctx)
        if _binary_operand_needs_parentheses(parent_operator, node, expression):
            return f"({expression})"
        return expression
    # Parenthesized non-assignment: decide whether to keep parens for precedence.
    expression = translate_expression(inner, ctx)
    if _binary_operand_needs_parentheses(parent_operator, inner, expression):
        return f"({expression})"
    if inner.type in {"switch_expression", "ternary_expression"}:
        return f"({expression})"
    inner_parts = _binary_parts(inner)
    if inner_parts is None:
        return expression
    inner_operator = inner_parts[1].text
    if _binary_parentheses_change_meaning(
        parent_operator,
        inner_operator,
        is_right=is_right,
    ):
        return f"({expression})"
    return expression


def _binary_operand_needs_parentheses(
    parent_operator: str, node: JavaNode, expression: str
) -> bool:
    if parent_operator not in {"&", "|", "^", "==", "!="}:
        return False
    # Python's `not` binds below both comparisons and bitwise operators.
    if node.type == "unary_expression" and node.text.startswith("!"):
        return True
    # A method such as equals or contains can itself become a Python comparison.
    if node.type == "method_invocation":
        try:
            parsed = ast.parse(expression, mode="eval").body
        except SyntaxError:
            return True
        return isinstance(parsed, ast.Compare | ast.BoolOp | ast.IfExp) or (
            isinstance(parsed, ast.UnaryOp) and isinstance(parsed.op, ast.Not)
        )
    # A comparison is a boolean operand in Java. Python would either chain it
    # with another comparison or evaluate a neighboring bitwise operator first.
    parts = _binary_parts(node)
    return parts is not None and parts[1].text in {"==", "!=", "<", "<=", ">", ">="}


def _binary_parentheses_change_meaning(
    parent_operator: str,
    inner_operator: str,
    *,
    is_right: bool,
) -> bool:
    parent_precedence = _BINARY_PRECEDENCE.get(parent_operator)
    inner_precedence = _BINARY_PRECEDENCE.get(inner_operator)
    if parent_precedence is None or inner_precedence is None:
        return True
    if inner_precedence < parent_precedence:
        return True
    return (
        is_right
        and inner_precedence == parent_precedence
        and (parent_operator in {"-", "/", "%"} or inner_operator in {"/", "%"})
    )


def _translate_unsigned_right_shift(
    node: JavaNode,
    left_node: JavaNode,
    right_node: JavaNode,
    ctx: TranslationContext,
) -> str:
    width = java_integral_width(left_node, ctx)
    if width is None:
        width = 32
        ctx.diagnostics.warn(
            node,
            reason="unsigned right shift assumed 32-bit int width; verify operand type",
        )
    mask = "0xFFFFFFFFFFFFFFFF" if width == 64 else "0xFFFFFFFF"
    left, right = _ordered_expressions((left_node, right_node), ctx)
    return f"({left} & {mask}) >> {_masked_shift_distance(right, width)}"


def _is_simple_lvalue(node: JavaNode) -> bool:
    return node.type == "identifier"


def _translate_unsigned_right_shift_assign(
    node: JavaNode,
    left_node: JavaNode,
    right_node: JavaNode,
    ctx: TranslationContext,
) -> str:
    width = java_integral_width(left_node, ctx)
    if width is None:
        width = 32
        ctx.diagnostics.warn(
            node,
            reason="unsigned right shift assumed 32-bit int width; verify operand type",
        )
    mask = "0xFFFFFFFFFFFFFFFF" if width == 64 else "0xFFFFFFFF"
    right = translate_expression(right_node, ctx)

    if _is_simple_lvalue(left_node):
        left = translate_expression(left_node, ctx)
        return f"{left} = ({left} & {mask}) >> {_masked_shift_distance(right, width)}"

    if left_node.type == "array_access" and len(left_node.named_children) >= 2:
        from j2py.translate.expr.assignments import _stable_target

        left = _stable_target(left_node, ctx)
        return f"{left} = ({left} & {mask}) >> {_masked_shift_distance(right, width)}"

    if left_node.type == "field_access" and len(left_node.named_children) == 2:
        target = translate_expression(left_node.named_children[0], ctx)
        field = translate_field_name(left_node.named_children[1].text)
        distance = _masked_shift_distance(right, width)
        return (
            f"_j2py_val = {target}.{field}; {target}.{field} = (_j2py_val & {mask}) >> {distance}"
        )

    left = translate_expression(left_node, ctx)
    ctx.diagnostics.warn(
        node,
        reason="unsigned right shift assignment on complex left-hand side may evaluate twice",
    )
    return f"{left} = ({left} & {mask}) >> {_masked_shift_distance(right, width)}"


def _masked_shift_distance(right: str, width: int) -> str:
    distance_mask = "0x3F" if width == 64 else "0x1F"
    return f"({right} & {distance_mask})"


def _integral_division_call(
    left_node: JavaNode,
    right_node: JavaNode,
    left: str,
    right: str,
    operator: str,
    ctx: TranslationContext,
) -> str:
    if operator == "%":
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_irem")
        return f"_j2py_irem({left}, {right})"
    ctx.diagnostics.imports.need_idiv()
    wide = 64 in (java_integral_width(left_node, ctx), java_integral_width(right_node, ctx))
    suffix = ", 64" if wide else ""
    return f"_j2py_idiv({left}, {right}{suffix})"


def _translate_division(
    node: JavaNode,
    left_node: JavaNode,
    right_node: JavaNode,
    operator: str,
    ctx: TranslationContext,
) -> str:
    left_type = _expression_py_type(left_node, ctx)
    right_type = _expression_py_type(right_node, ctx)
    left = _translate_binary_operand(left_node, operator, ctx, is_right=False)
    before_right = len(ctx.hoisted_pre_stmts)
    right = _translate_binary_operand(right_node, operator, ctx, is_right=True)
    if len(ctx.hoisted_pre_stmts) > before_right:
        left = _save_before(left, ctx, before_right)
    if _is_char_operand(left_node, ctx):
        left_type, left = "int", f"ord({left})"
    if _is_char_operand(right_node, ctx):
        right_type, right = "int", f"ord({right})"
    if left_type == right_type == "int":
        if operator == "/":
            ctx.diagnostics.warn(
                node,
                reason="integer division truncates toward zero; zero raises ZeroDivisionError",
            )
        return _integral_division_call(left_node, right_node, left, right, operator, ctx)
    if operator == "%":
        ctx.diagnostics.warn(
            node,
            reason="non-integral or unknown remainder operands; verify signed remainder semantics",
        )
        return f"{left} % {right}"
    if left_type == "float" or right_type == "float":
        return f"{left} / {right}"
    ctx.diagnostics.record(node, supported=False, reason="division requires numeric type certainty")
    return f"__j2py_todo__({node.text!r})"


_CHAR_JAVA_TYPES = {"char", "Character"}
# Operators that are numeric in Java when applied to char operands.
_CHAR_NUMERIC_OPERATORS = {"+", "-", "*", "%", "&", "|", "^", "<<", ">>"}
_COMPARISON_OPERATORS = {"==", "!=", "<", "<=", ">", ">="}
# The simple names of types whose values Python compares by content. See #1012 for collections.
_VALUE_TYPES = {
    *("boolean", "byte", "char", "double", "float", "int", "long", "short"),
    *("Boolean", "Byte", "Character", "Double", "Float", "Integer", "Long", "Short"),
    *("CharSequence", "Class", "Number", "String"),
    *("Collection", "List", "Map", "Set"),
}


def _promote_comparison_operand(
    node: JavaNode, expression: str, other: JavaNode, ctx: TranslationContext
) -> str:
    """Python compares integers exactly. Java first rounds to the other operand's width."""
    target = java_expression_type(other, ctx)
    if target not in {"float", "double"}:
        return expression
    width = java_integral_width(node, ctx)
    if not width:
        return expression
    source = java_expression_type(node, ctx)
    if source and java_type_simple_name(source) in {"Byte", "Short", "Integer", "Long"}:
        expression = _unbox_argument(node, expression, source, ctx)
    if target == "double" and width == 32:
        return expression  # All 32-bit integers are exactly representable.
    return _widen_integral(expression, target, ctx)


def _is_char_operand(node: JavaNode, ctx: TranslationContext) -> bool:
    while node.type == "parenthesized_expression" and len(node.named_children) == 1:
        node = node.named_children[0]
    if node.type == "character_literal":
        return True
    java_type = java_expression_type(node, ctx)
    if java_type is None:
        return False
    return java_type_simple_name(java_type) in _CHAR_JAVA_TYPES


def _translate_char_arithmetic(
    node: JavaNode,
    left_node: JavaNode,
    right_node: JavaNode,
    operator: str,
    ctx: TranslationContext,
) -> str | None:
    """Translate numeric binary expressions involving a Java ``char``.

    Java ``char`` is a 16-bit numeric type, so ``c + 1`` is integer arithmetic. The
    rule layer maps ``char`` to Python ``str``, where ``"a" + 1`` raises ``TypeError``.
    Wrap each char operand in ``ord()`` for arithmetic/bitwise operators, and for
    comparisons against non-char numeric operands. A char result that is meant to
    round-trip back to a char is wrapped in ``chr()`` by the enclosing cast (see
    ``_translate_cast_expression``); the warning flags arithmetic sites for reviewers.
    """
    is_numeric_op = operator in _CHAR_NUMERIC_OPERATORS
    is_comparison_op = operator in _COMPARISON_OPERATORS
    if not (is_numeric_op or is_comparison_op):
        return None
    if left_node.type == "null_literal" or right_node.type == "null_literal":
        return None
    left_is_char = _is_char_operand(left_node, ctx)
    right_is_char = _is_char_operand(right_node, ctx)
    if not (left_is_char or right_is_char):
        return None
    if is_comparison_op and left_is_char and right_is_char:
        return None

    def render(operand: JavaNode, is_char: bool) -> str:
        expr = translate_expression(operand, ctx)
        return f"ord({expr})" if is_char else expr

    left = render(left_node, left_is_char)
    before_right = len(ctx.hoisted_pre_stmts)
    right = render(right_node, right_is_char)
    if len(ctx.hoisted_pre_stmts) > before_right:
        left = _save_before(left, ctx, before_right)
    if is_numeric_op:
        ctx.diagnostics.warn(
            node,
            reason=(
                "char arithmetic translated with ord(); wrap result in chr() if a char is expected"
            ),
        )
    return f"{left} {operator} {right}"


def _reference_comparison(left: JavaNode, right: JavaNode, ctx: TranslationContext) -> str | None:
    """Tell a comparison of project objects from one whose operands may be boxed values."""
    declared = ctx.name_resolver.bindings.declared_classes
    kinds: set[str] = set()
    for side in (left, right):
        side = unwrap_parens(side)
        name = (resolved_reference_type(side, ctx) or "").partition("<")[0]
        if name in {"Object", "java.lang.Object"} or (name and is_type_parameter(side, name)):
            kinds.add("erased")
        elif name in declared:
            # Enum constants are single objects, so their == needs no change.
            kinds.add("enum" if declared[name].is_enum else "project")
        else:
            kinds.add(_undeclared_operand_kind(side, name, ctx))
    if "enum" in kinds or "value" in kinds:
        return None
    if "project" in kinds:
        return "project"
    return "erased" if "erased" in kinds else "unknown"


def _undeclared_operand_kind(side: JavaNode, resolved: str, ctx: TranslationContext) -> str:
    """Classify an operand whose type is not declared in this file."""
    if side.type.endswith("_literal") or side.type in {
        "true",
        "false",
        "binary_expression",
        "unary_expression",
        "update_expression",
        "instanceof_expression",
        "class_literal",
    }:
        return "value"
    declared = resolved or java_expression_type(side, ctx) or ""
    simple = java_type_simple_name(declared)
    if (
        declared.endswith("[]")
        or simple in _VALUE_TYPES
        or (not declared and _has_python_value(side, ctx))
    ):
        return "value"
    bindings = ctx.name_resolver.bindings
    # A wildcard import can supply a JDK type such as Duration, which has a Python value.
    from_project = simple in bindings.java_type_imports or not bindings.wildcard_packages
    # These can stand for an int or a string: var, Comparable, a type parameter, a mapped type.
    can_be_value = (
        simple in {"", "var", "Comparable"}
        or declared.startswith(("java.", "javax."))
        or any(simple in names for names in bindings.type_parameters.values())
        or simple in ctx.cfg.type_map
        or declared in ctx.cfg.type_map
    )
    return "project" if from_project and not can_be_value else "unknown"


def _has_python_value(side: JavaNode, ctx: TranslationContext) -> bool:
    """Is this certainly a number or a string? A method name such as size() is only a guess."""
    side = unwrap_parens(side)
    if side.type == "ternary_expression":
        branches = ternary_expression_operands(side)
        return branches is not None and all(
            _undeclared_operand_kind(branch, resolved_reference_type(branch, ctx) or "", ctx)
            == "value"
            for branch in map(unwrap_parens, branches[1:])
        )
    if side.type == "method_invocation":
        receiver = side.child_by_field("object")
        if receiver is None:
            return False
        owner = resolved_reference_type(receiver, ctx) or ""
        known = owner.startswith("java.") or java_type_simple_name(owner) in _VALUE_TYPES
        if not known and _expression_py_type(receiver, ctx) != "str":
            return False
    return _expression_py_type(side, ctx) in {"int", "float", "bool", "str"}


def _translate_class_comparison(
    node: JavaNode, left: JavaNode, right: JavaNode, operator: str, ctx: TranslationContext
) -> str | None:
    """Compare exact runtime types only when Python retains the Java distinction."""
    left, right = unwrap_parens(left), unwrap_parens(right)
    left_call, right_call = is_get_class_call(left), is_get_class_call(right)
    if not (left_call or right_call):
        return None
    bindings = ctx.name_resolver.bindings

    def class_name(operand: JavaNode, is_call: bool) -> str | None:
        if is_call:
            receiver = operand.child_by_field("object")
            if receiver is None or unwrap_parens(receiver).type in {"this", "super"}:
                # Only the enclosing class itself can use its simple-name alias.
                return bindings.concrete_type_paths.get(ctx.containing_class_name or "")
            name = resolved_reference_type(receiver, ctx)
            if name and is_type_parameter(receiver, name):
                return None
        elif operand.type == "class_literal" and operand.named_children:
            name = reference_type_name(operand.named_children[0].text, ctx)
        else:
            return None
        if name in {"Character", "CharSequence"} and name not in bindings.declared_classes:
            return f"java.lang.{name}"
        return name

    first, second = class_name(left, left_call), class_name(right, right_call)
    # Use canonical paths. A simple alias for a nested class in another
    # scope is not a type proof. Enum constants can have distinct classes.
    concrete = {
        name: path
        for name, path in bindings.concrete_type_paths.items()
        if name == path
        and name in bindings.declared_classes
        and not bindings.declared_classes[name].is_enum
    }
    # One project class gives the comparison a distinct Python type, even
    # against an erased base. The other operand must still read a runtime class.
    nominal = (first in concrete and right_call) or (second in concrete and left_call)
    # String and StringBuilder retain distinct types. Character also becomes
    # str, but cannot be a CharSequence. The interface literal itself is not str.
    sequences = left_call and right_call and first == second == "java.lang.CharSequence"
    same_final = first == second and first in {
        "java.lang.String",
        "java.lang.Boolean",
        "java.lang.Byte",
        "java.lang.Short",
        "java.lang.Integer",
        "java.lang.Long",
        "java.lang.Float",
        "java.lang.Double",
        "java.lang.Character",
    }
    if not (nominal or sequences or same_final or "null_literal" in {left.type, right.type}):
        ctx.diagnostics.record(
            node, supported=False, reason="getClass comparison requires distinct runtime types"
        )
        return f"__j2py_todo__({node.text!r})"

    def render(operand: JavaNode, ctx: TranslationContext) -> str:
        if operand.type == "null_literal":
            return "None"
        if operand.type == "class_literal":
            name = first if operand is left else second
            assert name is not None
            literal = concrete.get(name)
            if literal is None:
                return translate_type(name, ctx.cfg)
            root, dot, path = literal.partition(".")
            # Java class literals occupy a separate namespace from local values.
            if any(
                translate_field_name(raw, snake_case=ctx.cfg.snake_case_fields) == root
                for raw in ctx.local_names | ctx.param_names
            ):
                return f"globals()[{root!r}]{dot}{path}"
            return literal
        receiver = operand.child_by_field("object")
        target = "self"
        if receiver is not None and unwrap_parens(receiver).type not in {"this", "super"}:
            target = translate_expression(receiver, ctx)
        return _checked_read(operand, "_j2py_get_class", [target], ctx)

    # Save the checked left type before any update hoisted from the right.
    lhs, rhs = _ordered_expressions((left, right), ctx, render)
    return f"{lhs} {'is' if operator == '==' else 'is not'} {rhs}"


def _translate_null_comparison(
    left_node: JavaNode,
    right_node: JavaNode,
    operator: str,
    ctx: TranslationContext,
) -> str | None:
    if operator not in {"==", "!="}:
        return None
    null_op = "is" if operator == "==" else "is not"
    if right_node.type == "null_literal":
        inner = unwrap_parens(left_node)
        if inner.type in _ASSIGN_OR_UPDATE:
            expr = _desugar_embedded_assign(inner, ctx)
        else:
            expr = translate_expression(left_node, ctx)
        return f"{expr} {null_op} None"
    if left_node.type == "null_literal":
        inner = unwrap_parens(right_node)
        if inner.type in _ASSIGN_OR_UPDATE:
            expr = _desugar_embedded_assign(inner, ctx)
        else:
            expr = translate_expression(right_node, ctx)
        return f"{expr} {null_op} None"
    return None


def _translate_string_concat(node: JavaNode, ctx: TranslationContext) -> str | None:
    # Only split the left spine. A parenthesized sum remains one operand.
    terms: list[JavaNode] = []
    first = node
    while (parts := _binary_parts(first)) and parts[1].text == "+":
        terms.append(parts[2])
        first = parts[0]
    if not terms:
        return None
    terms.append(first)
    terms.reverse()
    start = next(
        (
            i
            for i, term in enumerate(terms)
            if term.type == "string_literal"
            or (_expression_py_type(term, ctx) == "str" and not _is_char_operand(term, ctx))
        ),
        None,
    )
    if start is None:
        return None
    # Everything before Java's first string is one numeric expression.
    if start > 1:
        prefix = node
        for _ in terms[start:]:
            prefix = prefix.children[0]
        terms = [prefix, *terms[start:]]

    operands = (term for term in terms if term.type not in {"string_literal", "null_literal"})
    values = iter(_ordered_expressions(operands, ctx))
    fragments: list[str] = []
    additions: list[str] = []
    use_addition = False
    for term in terms:
        if term.type == "string_literal":
            literal = _string_literal_value(term)
            use_addition |= "\n" in literal
            fragments.append(literal.replace("{", "{{").replace("}", "}}"))
            additions.append(repr(literal))
            continue
        if term.type == "null_literal":
            fragments.append("null")
            additions.append("'null'")
            continue
        expression = next(values)
        if java_expression_type(term, ctx) in {
            "int",
            "short",
            "long",
            "char",
            "byte",
            "float",
            "double",
        } or (
            term.type == "binary_expression" and _expression_py_type(term, ctx) in {"int", "float"}
        ):
            additions.append(f"str({expression})")
        else:
            ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_string_value")
            expression = f"_j2py_string_value({expression})"
            additions.append(expression)
        use_addition |= '"' in expression or "\\" in expression
        fragments.append(f"{{{expression}}}")
    if use_addition:
        return " + ".join(additions)
    content = "".join(fragments).replace("\\", "\\\\").replace('"', '\\"')
    return f'f"{content}"'


def _string_literal_value(node: JavaNode) -> str:
    return java_string_literal_value(node.text)
