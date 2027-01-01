"""Statement emission for the rule-based skeleton translator."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_types import translate_type_annotation
from j2py.translate.comments import is_comment, translate_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.facade import infer_expression_py_type, translate_expression
from j2py.translate.java_types import (
    BOXED_JAVA_TYPES,
    container_owner,
    java_expression_type,
    resolved_reference_type,
)
from j2py.translate.node_utils import direct_children_by_type, first_child_by_type, unwrap_parens
from j2py.translate.rules.naming import translate_field_name
from j2py.translate.rules.types import is_var_type

TYPE_DECLARATION_NODES = {
    "class_declaration",
    "interface_declaration",
    "enum_declaration",
    "record_declaration",
    "annotation_type_declaration",
}

INSTANCE_LOCK_ATTR = "_j2py_lock"
_StatementHandler = Callable[[JavaNode, TranslationContext, str], list[str]]


def lock_expression_is_this(lock_node: JavaNode) -> bool:
    """Return True when a synchronized lock expression is Java ``this``."""
    if lock_node.type == "this":
        return True
    if lock_node.type == "parenthesized_expression":
        inner = first_child_by_type(lock_node, "this")
        return inner is not None
    return lock_node.text.strip() in {"this", "(this)"}


def class_uses_synchronized_this(class_node: JavaNode) -> bool:
    """Return True when current-class instance members use ``synchronized (this)``."""
    body = class_node.child_by_field("body")
    if body is None:
        return False
    for member in body.named_children:
        if member.type == "constructor_declaration":
            if _member_uses_synchronized_this(member):
                return True
            continue
        if (
            member.type == "method_declaration"
            and not _has_static_modifier(member)
            and _member_uses_synchronized_this(member)
        ):
            return True
    return False


def instance_lock_init_line(*, indent: str = "        ") -> str:
    return f"{indent}self.{INSTANCE_LOCK_ATTR} = threading.Lock()"


def _has_static_modifier(node: JavaNode) -> bool:
    for modifiers in node.children_by_type("modifiers"):
        if "static" in modifiers.text.split():
            return True
    return False


def _member_uses_synchronized_this(member: JavaNode) -> bool:
    body = member.child_by_field("body")
    if body is None:
        body = first_child_by_type(member, "block", "constructor_body")
    return body is not None and _node_uses_synchronized_this(body)


def _node_uses_synchronized_this(node: JavaNode) -> bool:
    if node.type in TYPE_DECLARATION_NODES or node.type == "class_body":
        return False
    if node.type == "synchronized_statement":
        lock = first_child_by_type(node, "parenthesized_expression")
        return lock is not None and lock_expression_is_this(lock)
    return any(_node_uses_synchronized_this(child) for child in node.named_children)


@contextmanager
def _local_scope(ctx: TranslationContext) -> Iterator[None]:
    """Keep Java locals from shadowing types or fields after their scope ends."""
    previous = ctx.local_names, ctx.variable_types, ctx.variable_java_types
    ctx.local_names = ctx.local_names.copy()
    ctx.variable_types = ctx.variable_types.copy()
    ctx.variable_java_types = ctx.variable_java_types.copy()
    try:
        yield
    finally:
        ctx.local_names, ctx.variable_types, ctx.variable_java_types = previous


def translate_body(body: JavaNode, ctx: TranslationContext, *, indent: str) -> list[str]:
    lines: list[str] = []
    with _local_scope(ctx):
        for statement in body.named_children:
            lines.extend(translate_statement(statement, ctx, indent=indent))
    if _body_needs_pass(lines):
        lines.append(f"{indent}pass")
    return lines


def _body_needs_pass(lines: list[str]) -> bool:
    if not lines:
        return True
    return all(not line.strip() or line.lstrip().startswith("#") for line in lines)


def _with_expression_comments(line: str, ctx: TranslationContext) -> str:
    if not ctx.pending_expression_comments:
        return line
    comment = "; ".join(ctx.pending_expression_comments)
    ctx.pending_expression_comments.clear()
    return f"{line}  # {comment}"


def _flush_hoisted_pre_stmts(ctx: TranslationContext, indent: str) -> list[str]:
    """Return indented pre-statements accumulated during expression translation and clear."""
    if not ctx.hoisted_pre_stmts:
        return []
    stmts = [f"{indent}{s}" for s in ctx.hoisted_pre_stmts]
    ctx.hoisted_pre_stmts.clear()
    return stmts


def translate_statement(node: JavaNode, ctx: TranslationContext, *, indent: str) -> list[str]:
    if is_comment(node):
        ctx.diagnostics.warn(node, reason="preserved comment")
        if not ctx.cfg.emit_line_comments:
            return []
        return translate_comment(node, indent=indent)

    handler = _STATEMENT_HANDLERS.get(node.type)
    if handler is not None:
        return handler(node, ctx, indent)
    ctx.diagnostics.record(node, supported=False, reason=f"unsupported statement {node.type}")
    return [f"{indent}# TODO(j2py): unsupported {node.type}", f"{indent}pass"]


def _translate_expression_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    ctx.diagnostics.record(node, supported=True, reason="translated expression statement")
    expr = node.named_children[0] if node.named_children else node
    line = _with_expression_comments(f"{indent}{translate_expression(expr, ctx)}", ctx)
    pre = _flush_hoisted_pre_stmts(ctx, indent)
    return pre + [line]


def _translate_return_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    ctx.diagnostics.record(node, supported=True, reason="translated return statement")
    if not node.named_children:
        return [f"{indent}return"]
    value_expr = _return_value_expression(node.named_children[0], ctx, indent)
    pre = _flush_hoisted_pre_stmts(ctx, indent)
    return pre + [_with_expression_comments(f"{indent}return {value_expr}", ctx)]


def _return_value_expression(node: JavaNode, ctx: TranslationContext, indent: str) -> str:
    if node.type == "binary_expression":
        operator = node.child_by_field("operator")
        if operator is not None and operator.text in {"&&", "||"}:
            from j2py.translate.expr.binary import _translate_binary_expression

            return _translate_binary_expression(node, ctx, return_indent=indent)
    if node.type == "ternary_expression":
        from j2py.translate.expr.ops import _translate_ternary_expression

        return _translate_ternary_expression(node, ctx, return_indent=indent)
    inner = unwrap_parens(node)
    if inner.type in {"assignment_expression", "update_expression"}:
        from j2py.translate.expr.ops import _desugar_embedded_assign

        return _desugar_embedded_assign(inner, ctx)
    return translate_expression(node, ctx)


def _translate_enhanced_for_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    from j2py.translate.stmt.control import _translate_enhanced_for

    return _translate_enhanced_for(node, ctx, indent=indent)


def _translate_if_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.control import _translate_if

    return _translate_if(node, ctx, indent=indent)


def _translate_for_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.control import _translate_for

    with _local_scope(ctx):
        return _translate_for(node, ctx, indent=indent)


def _translate_while_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.control import _translate_while

    return _translate_while(node, ctx, indent=indent)


def _translate_do_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.control import _translate_do_while

    return _translate_do_while(node, ctx, indent=indent)


def _translate_try_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.exceptions import _translate_try

    return _translate_try(node, ctx, indent=indent)


def _translate_try_with_resources_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    from j2py.translate.stmt.exceptions import _translate_try_with_resources

    return _translate_try_with_resources(node, ctx, indent=indent)


def _translate_synchronized_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    from j2py.translate.stmt.sync import _translate_synchronized

    return _translate_synchronized(node, ctx, indent=indent)


def _translate_switch_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.switch import _translate_switch

    with _local_scope(ctx):
        return _translate_switch(node, ctx, indent=indent)


def _translate_throw_statement(node: JavaNode, ctx: TranslationContext, indent: str) -> list[str]:
    from j2py.translate.stmt.exceptions import _translate_throw

    return _translate_throw(node, ctx, indent=indent)


def _translate_break_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    ctx.diagnostics.record(node, supported=True, reason="translated break statement")
    return [f"{indent}break"]


def _translate_continue_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    ctx.diagnostics.record(node, supported=True, reason="translated continue statement")
    return [f"{indent}continue"]


def _translate_type_declaration_statement(
    node: JavaNode,
    ctx: TranslationContext,
    indent: str,
) -> list[str]:
    from j2py.translate.classes.environment import ClassTranslationEnvironment
    from j2py.translate.classes.facade import translate_class
    from j2py.translate.classes.members import captured_siblings, type_name_of

    type_name = type_name_of(node=node)
    requires_outer_self = (
        node.type == "class_declaration"
        and type_name is not None
        and ctx.in_instance_method
        and type_name in captured_siblings(node)
    )
    if requires_outer_self and type_name is not None:
        ctx.local_class_names_requiring_outer.add(type_name)
    env = ClassTranslationEnvironment(
        inherited_class_field_types=ctx.class_field_types,
        inherited_class_field_java_types=ctx.class_field_java_types,
        inherited_declared_type_fields=ctx.declared_type_fields,
        inherited_declared_type_java_fields=ctx.declared_type_java_fields,
        inherited_declared_type_method_return_types=ctx.declared_type_method_return_types,
        static_field_aliases=ctx.static_field_aliases,
        static_method_imports=ctx.static_method_imports,
        static_member_bindings=ctx.static_member_bindings,
        name_resolver=ctx.name_resolver,
        outer_self_alias="self._outer_self" if requires_outer_self else None,
        requires_outer_self=requires_outer_self,
        enclosing_static_dispatch=ctx.enclosing_static_dispatch,
    )
    return [
        f"{indent}{line}" if line else line
        for line in translate_class(node, ctx.cfg, ctx.diagnostics, env=env)
    ]


_STATEMENT_HANDLERS: dict[str, _StatementHandler] = {
    **dict.fromkeys(TYPE_DECLARATION_NODES, _translate_type_declaration_statement),
    "expression_statement": _translate_expression_statement,
    "return_statement": _translate_return_statement,
    "assert_statement": lambda node, ctx, indent: _translate_assert_statement(
        node,
        ctx,
        indent=indent,
    ),
    "labeled_statement": lambda node, ctx, indent: _translate_labeled_statement(
        node,
        ctx,
        indent=indent,
    ),
    "local_variable_declaration": lambda node, ctx, indent: _translate_local_variable_declaration(
        node,
        ctx,
        indent=indent,
    ),
    "enhanced_for_statement": _translate_enhanced_for_statement,
    "if_statement": _translate_if_statement,
    "for_statement": _translate_for_statement,
    "while_statement": _translate_while_statement,
    "do_statement": _translate_do_statement,
    "try_statement": _translate_try_statement,
    "try_with_resources_statement": _translate_try_with_resources_statement,
    "synchronized_statement": _translate_synchronized_statement,
    "switch_expression": _translate_switch_statement,
    "explicit_constructor_invocation": lambda node, ctx, indent: (
        _translate_explicit_constructor_invocation(node, ctx, indent=indent)
    ),
    "throw_statement": _translate_throw_statement,
    "break_statement": _translate_break_statement,
    "continue_statement": _translate_continue_statement,
}


def _translate_labeled_statement(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    indent: str,
) -> list[str]:
    label_node = first_child_by_type(node, "identifier")
    label = label_node.text if label_node is not None else ""
    body = node.named_children[1] if len(node.named_children) > 1 else None
    if body is None:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="unsupported labeled statement without body",
        )
        return [f"{indent}# TODO(j2py): unsupported labeled_statement", f"{indent}pass"]

    if label and _has_labeled_jump_target(body, label):
        ctx.diagnostics.record(
            node,
            supported=False,
            reason=f"unsupported labeled break/continue target {label}",
        )
        return [
            f"{indent}# TODO(j2py): unsupported labeled_statement target {label}",
            f"{indent}pass",
        ]

    ctx.diagnostics.record(node, supported=True, reason="translated label-only statement")
    return [f"{indent}# label: {label}"] + translate_statement(body, ctx, indent=indent)


def _has_labeled_jump_target(node: JavaNode, label: str) -> bool:
    if node.type in TYPE_DECLARATION_NODES or node.type == "class_body":
        return False
    if node.type in {"break_statement", "continue_statement"}:
        return any(
            child.type == "identifier" and child.text == label for child in node.named_children
        )
    return any(_has_labeled_jump_target(child, label) for child in node.named_children)


def _translate_assert_statement(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    indent: str,
) -> list[str]:
    if not node.named_children:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="unsupported assert statement without condition",
        )
        return [f"{indent}# TODO(j2py): unsupported assert_statement", f"{indent}pass"]

    ctx.diagnostics.record(node, supported=True, reason="translated assert statement")
    condition = translate_expression(node.named_children[0], ctx)
    if len(node.named_children) > 1:
        message = translate_expression(node.named_children[1], ctx)
        return [_with_expression_comments(f"{indent}assert {condition}, {message}", ctx)]
    return [_with_expression_comments(f"{indent}assert {condition}", ctx)]


def _translate_local_variable_declaration(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    indent: str,
) -> list[str]:
    ctx.diagnostics.record(
        node,
        supported=True,
        reason="translated local variable declaration",
    )
    type_node = node.child_by_field("type")
    java_type = type_node.text if type_node is not None else "Object"

    lines: list[str] = []
    for declarator in direct_children_by_type(node, "variable_declarator"):
        name_node = declarator.child_by_field("name")
        if name_node is None:
            continue
        raw_name = name_node.text
        py_name = translate_field_name(raw_name, snake_case=ctx.cfg.snake_case_fields)
        ctx.local_names.add(raw_name)
        value_node = declarator.child_by_field("value")
        if is_var_type(java_type):
            inferred = infer_expression_py_type(value_node, ctx) if value_node is not None else None
            py_type = inferred or "object"
            if value_node is not None:
                # Preserve the resolved Java type when Python erases distinct
                # receivers such as Character and String to the same str.
                reference = resolved_reference_type(value_node, ctx)
                if (
                    reference == "java.lang.String"
                    or reference in BOXED_JAVA_TYPES
                    or reference in ctx.name_resolver.bindings.declared_classes
                ):
                    java_type = reference
                elif (container_owner(value_node, ctx) or "").startswith("java.util."):
                    java_type = java_expression_type(value_node, ctx) or reference or java_type
        else:
            py_type = translate_type_annotation(java_type, ctx)
        if ctx.cfg.emit_type_hints:
            ctx.diagnostics.imports.need_type_annotation(py_type)
        ctx.variable_types[raw_name] = py_type
        ctx.variable_java_types[raw_name] = java_type
        if value_node is None:
            value = "None"
        else:
            inner_val = unwrap_parens(value_node)
            if inner_val.type in {"assignment_expression", "update_expression"}:
                from j2py.translate.expr.ops import _desugar_embedded_assign

                value = _desugar_embedded_assign(inner_val, ctx)
            else:
                value = translate_expression(value_node, ctx)
        pre = _flush_hoisted_pre_stmts(ctx, indent)
        lines.extend(pre)
        if not ctx.cfg.emit_type_hints:
            lines.append(_with_expression_comments(f"{indent}{py_name} = {value}", ctx))
        elif value in {"[]", "{}", "set()"}:
            lines.append(_with_expression_comments(f"{indent}{py_name}: {py_type} = {value}", ctx))
        else:
            lines.append(_with_expression_comments(f"{indent}{py_name} = {value}", ctx))
    return lines


def _translate_explicit_constructor_invocation(
    node: JavaNode,
    ctx: TranslationContext,
    *,
    indent: str,
) -> list[str]:
    from j2py.translate.classes.members import (
        own_class_path,
        own_outer_argument,
        superclass_outer_argument,
    )

    args_node = first_child_by_type(node, "argument_list")
    args = translate_expression(args_node, ctx) if args_node is not None else ""

    if direct_children_by_type(node, "super"):
        if outer := superclass_outer_argument(node):
            args = f"{outer}, {args}" if args else outer
        ctx.diagnostics.record(node, supported=True, reason="translated super constructor call")
        initializers, ctx.field_initializer_lines = ctx.field_initializer_lines, []
        return [f"{indent}super().__init__({args})", *initializers]

    # this(...) bodies are only emitted for @overloaded dispatch groups (ADR 0009);
    # mergeable delegations were already rewritten into default parameters.
    ctx.diagnostics.record(node, supported=True, reason="translated constructor delegation call")
    path = own_class_path(node)
    if path is None:
        return [f"{indent}self.__init__({args})"]
    # self.__init__ would start the constructor of a subclass again.
    operands = ", ".join(filter(None, ["self", own_outer_argument(node), args]))
    return [f"{indent}{path}.__init__({operands})"]
