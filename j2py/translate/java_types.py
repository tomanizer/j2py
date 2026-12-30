"""Shared Java type lookup helpers used by expression lowering."""

from __future__ import annotations

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.node_utils import (
    ternary_expression_operands,
    type_parameter_names,
    unwrap_parens,
)

INTEGRAL_JAVA_TYPES: frozenset[str] = frozenset(
    {
        "Byte",
        "Character",
        "Integer",
        "Long",
        "Short",
        "byte",
        "char",
        "int",
        "long",
        "short",
    },
)


def java_type_of_value(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Return the Java type string for simple identifier/this-field expressions."""
    if node.type == "identifier":
        if node.text in ctx.variable_java_types:
            return ctx.variable_java_types[node.text]
        if node.text in ctx.class_field_java_types:
            return ctx.class_field_java_types[node.text]
        if (
            ctx.outer_self_alias
            and node.text in ctx.enclosing_class_field_java_types
            and node.text not in ctx.class_field_java_types
        ):
            return ctx.enclosing_class_field_java_types[node.text]
        return None
    if node.type == "field_access" and len(node.named_children) == 2:
        obj, field = node.named_children
        if obj.type == "this":
            return ctx.class_field_java_types.get(field.text)
    return None


def is_integral_java_type(java_type: str | None) -> bool:
    if java_type is None:
        return False
    return java_type_simple_name(java_type) in INTEGRAL_JAVA_TYPES


def java_integral_width(node: JavaNode, ctx: TranslationContext) -> int | None:
    if node.type == "parenthesized_expression" and len(node.named_children) == 1:
        return java_integral_width(node.named_children[0], ctx)
    if node.type == "binary_expression" and len(node.children) == 3:
        lhs, op, rhs = node.children
        if op.text in {"+", "-", "*", "/", "%", "&", "|", "^"}:
            left = java_integral_width(lhs, ctx)
            right = java_integral_width(rhs, ctx)
            if left and right:
                return max(left, right)
    if node.type == "field_access" and len(node.named_children) == 2:
        owner, field = node.named_children
        if field.text in {"MIN_VALUE", "MAX_VALUE"} and owner.text in {"Integer", "Long"}:
            return 64 if owner.text == "Long" else 32
    java_type = java_expression_type(node, ctx)
    if java_type is None or java_type.endswith("[]"):
        return None
    return java_type_width(java_type)


def java_expression_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    if (
        node.type == "unary_expression"
        and node.named_children
        and node.children[0].text in {"-", "+", "~"}
    ):
        return java_expression_type(node.named_children[-1], ctx)
    if node.type in {
        "decimal_integer_literal",
        "hex_integer_literal",
        "octal_integer_literal",
        "binary_integer_literal",
    }:
        return "long" if node.text.lower().endswith("l") else "int"
    if node.type == "decimal_floating_point_literal":
        return "float" if node.text.lower().endswith("f") else "double"
    if node.type == "string_literal":
        return "String"
    if node.type == "character_literal":
        return "char"
    if node.type in {"true", "false"}:
        return "boolean"
    if node.type == "identifier":
        if node.text in ctx.variable_java_types:
            return ctx.variable_java_types[node.text]
        if node.text in ctx.class_field_java_types:
            return ctx.class_field_java_types[node.text]
        if (
            ctx.outer_self_alias
            and node.text in ctx.enclosing_class_field_java_types
            and node.text not in ctx.class_field_java_types
        ):
            return ctx.enclosing_class_field_java_types[node.text]
        return None
    if node.type == "field_access":
        return field_access_java_type(node, ctx)
    if node.type == "array_access" and node.named_children:
        array_java_type = java_expression_type(node.named_children[0], ctx)
        if array_java_type is None:
            return None
        return java_type_strip_one_array_dimension(array_java_type)
    if node.type == "parenthesized_expression" and len(node.named_children) == 1:
        return java_expression_type(node.named_children[0], ctx)
    if node.type == "cast_expression" and node.named_children:
        return node.named_children[0].text
    if node.type == "object_creation_expression":
        type_node = node.child_by_field("type")
        if type_node is not None:
            return type_node.text
    if node.type == "method_invocation":
        char_at_type = method_invocation_java_type(node)
        if char_at_type is not None:
            return char_at_type
        return _method_invocation_java_return_type(node, ctx)
    return None


def _method_invocation_java_return_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    from j2py.translate.node_utils import first_child_by_type
    from j2py.translate.rules.types import (
        is_list_like_java_type,
        java_element_type_from_java_container,
    )

    args_node = first_child_by_type(node, "argument_list")
    named = node.named_children
    if args_node is None or args_node not in named:
        return None
    args_index = named.index(args_node)
    method_name = named[args_index - 1].text
    receiver_nodes = named[: args_index - 1]
    if method_name == "hashCode":
        arity = sum(not is_comment(arg) for arg in args_node.named_children)
        if arity == 0 or (arity == 1 and is_objects_hash_call(node, ctx)):
            return "int"
    if method_name != "get" or not receiver_nodes:
        return None
    java_receiver_type = java_expression_type(receiver_nodes[0], ctx)
    if java_receiver_type is None:
        return None
    if is_list_like_java_type(java_receiver_type):
        return java_element_type_from_java_container(java_receiver_type) or java_receiver_type
    return None


def declares_hash_code(
    owner: str | None, arity: int, ctx: TranslationContext, *, start_at_super: bool = False
) -> bool | None:
    """Find a project method, distinguishing an unknown base from Object's identity hash."""
    bindings = ctx.name_resolver.bindings
    seen: set[str] = set()
    while owner and owner not in seen:
        seen.add(owner)
        symbol = bindings.declared_classes.get(owner.partition("<")[0])
        if symbol is None:
            return False if owner in {"Object", "java.lang.Object"} else None
        if not start_at_super and any(
            m.name == "hashCode" and len(m.param_types) == arity for m in symbol.methods
        ):
            return True
        start_at_super = False
        if not symbol.superclass:
            return False
        owner = reference_type_name(symbol.superclass.partition("<")[0], ctx, scope=owner)
    return None


def is_objects_hash_call(node: JavaNode, ctx: TranslationContext) -> bool:
    """Resolve the owner of a single-argument hashCode call before Python naming."""
    receiver = node.child_by_field("object")
    if receiver is None:
        if declares_hash_code(ctx.containing_class_name, 1, ctx) is not False:
            return False
        imported = ctx.static_method_imports.get("hashCode")
        if imported:
            return imported == "java.util.Objects.hashCode"
        return "java.util.Objects" in ctx.wildcard_static_imports.values()
    if receiver.text == "java.util.Objects":
        return True
    if receiver.text != "Objects" or java_type_of_value(receiver, ctx) is not None:
        return False
    bindings = ctx.name_resolver.bindings
    owner = reference_type_name("Objects", ctx)
    return owner == "java.util.Objects" or (
        owner == "Objects"
        and owner not in bindings.compilation_unit_types
        and "java.util" in bindings.wildcard_packages
    )


def method_invocation_java_type(node: JavaNode) -> str | None:
    """Java return type for the JDK call patterns the rule layer lowers structurally.

    ``String``/``CharSequence#charAt(int)`` returns a Java ``char``; the rule layer
    lowers single-argument ``charAt`` to Python indexing (a 1-char ``str``), so the
    char model must agree here or a ``char == 'x'`` comparison wraps only the literal
    in ``ord()`` and silently compares ``str`` to ``int``.
    """
    name_node = node.child_by_field("name")
    if name_node is None or name_node.text != "charAt":
        return None
    arguments = node.child_by_field("arguments")
    if arguments is None:
        return None
    args = [c for c in arguments.named_children if c.type not in ("line_comment", "block_comment")]
    if len(args) != 1:
        return None
    return "char"


def java_type_strip_one_array_dimension(java_type: str) -> str | None:
    stripped = java_type.strip()
    if stripped.endswith("[]"):
        return stripped[:-2].strip()
    return None


def field_access_java_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    children = node.named_children
    if len(children) != 2:
        return None
    target_node, field_name_node = children
    field_name = field_name_node.text
    if target_node.type == "this":
        return ctx.class_field_java_types.get(field_name)

    object_java_type = java_expression_type(target_node, ctx)
    if object_java_type is None:
        return None

    simple = java_type_simple_name(object_java_type)
    type_fields = ctx.declared_type_java_fields.get(simple)
    if type_fields is None:
        for type_name, fields in ctx.declared_type_java_fields.items():
            if simple == type_name or object_java_type.endswith(f".{type_name}"):
                type_fields = fields
                break
    if type_fields is None:
        return None
    return type_fields.get(field_name)


_BOXED_NAMES = frozenset({"Byte", "Short", "Integer", "Long", "Float", "Double", "Boolean"})


def is_type_parameter(target: JavaNode, raw: str) -> bool:
    """A lexical type parameter takes precedence over the implicit java.lang import."""
    if "." in raw:
        return False
    declaration = target.node.parent
    while declaration is not None:
        if declaration.type.endswith("_declaration") and raw in type_parameter_names(
            JavaNode(declaration, target.source)
        ):
            return True
        declaration = declaration.parent
    return False


def reference_type_name(
    name: str, ctx: TranslationContext, *, scope: str | None = None
) -> str | None:
    """Distinguish implicit java.lang names from imports and lexically visible classes."""
    if "." in name:
        return name
    bindings = ctx.name_resolver.bindings
    owner = scope or ctx.containing_class_name
    if owner:
        if owner not in bindings.declared_classes:
            owner = bindings.file_type_paths.get(owner, owner)
        while owner:
            if name in bindings.type_parameters.get((owner, ""), set()):
                return None
            nested = f"{owner}.{name}"
            if nested in bindings.declared_classes:
                return nested
            owner = owner.rpartition(".")[0]
    if name in bindings.compilation_unit_types:
        return name
    if name in bindings.java_type_imports:
        return bindings.java_type_imports[name]
    # An explicit static import of an unknown member is registered as both
    # a field and a method. It may instead name a nested type.
    if name in bindings.static_field_aliases and name in bindings.static_method_imports:
        imported = bindings.static_method_imports[name].removeprefix(f"{bindings.package_name}.")
        if imported in bindings.declared_classes:
            return imported
        if imported.rpartition(".")[0] not in bindings.declared_classes:
            return None
    if name in {"String", "Comparable"} or name in _BOXED_NAMES:
        return f"java.lang.{name}"
    return name


def resolved_reference_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Resolve a Java comparison receiver before Python collapses types such as char and String."""
    node = unwrap_parens(node)
    if node.type == "string_literal":
        return "java.lang.String"
    if node.type == "binary_expression":
        op = node.child_by_field("operator")
        if op and op.text == "+":
            for side in ("left", "right"):
                operand = node.child_by_field(side)
                if operand and resolved_reference_type(operand, ctx) == "java.lang.String":
                    return "java.lang.String"
        return None
    if node.type == "ternary_expression":
        parts = ternary_expression_operands(node)
        if parts is None:
            return None
        choices = {
            resolved_reference_type(branch, ctx)
            for branch in parts[1:]
            if unwrap_parens(branch).type != "null_literal"
        }
        return choices.pop() if len(choices) == 1 else None
    java_type = java_expression_type(node, ctx)
    if java_type is not None:
        # Array indexing and List.get retain the declaration scope of their
        # element type. A nested String belongs to the field's owner, not the caller.
        source = node
        while source.type in {"array_access", "method_invocation"}:
            container = source.child_by_field(
                "array" if source.type == "array_access" else "object"
            )
            if container is None:
                break
            source = unwrap_parens(container)
        if source.type == "field_access":
            target = source.child_by_field("object")
            if target is not None and target.type != "this":
                scope = resolved_reference_type(target, ctx)
                if not scope:
                    return None
                return reference_type_name(java_type, ctx, scope=scope.partition("<")[0])
        if is_type_parameter(node, java_type):
            return java_type
        return reference_type_name(java_type, ctx)
    if node.type != "method_invocation":
        return None

    name = node.child_by_field("name")
    args = node.child_by_field("arguments")
    if name is None or args is None:
        return None
    arity = sum(not is_comment(arg) for arg in args.named_children)
    if name.text == "toString" and arity == 0:
        return "java.lang.String"
    receiver = node.child_by_field("object")
    owner = ctx.containing_class_name
    if receiver is not None and receiver.type != "this":
        owner = resolved_reference_type(receiver, ctx)
        if owner is None and receiver.type in {"identifier", "field_access"}:
            owner = reference_type_name(receiver.text, ctx)
    if not owner:
        return None
    if owner == "java.lang.String" and name.text in {
        "valueOf",
        "substring",
        "trim",
        "toLowerCase",
        "toUpperCase",
    }:
        return owner
    if (
        name.text == "valueOf"
        and owner.startswith("java.lang.")
        and owner.removeprefix("java.lang.") in _BOXED_NAMES
    ):
        return owner
    bindings = ctx.name_resolver.bindings
    if owner not in bindings.declared_classes:
        owner = bindings.file_type_paths.get(owner, owner)
    symbol = bindings.declared_classes.get(owner)
    if symbol is None:
        return None
    returns = {
        method.return_type
        for method in symbol.methods
        if method.name == name.text and len(method.param_types) == arity
    }
    if len(returns) == 1:
        result = returns.pop()
        if result in bindings.type_parameters.get((owner, name.text), set()):
            return None
        return reference_type_name(result, ctx, scope=owner)
    return None


def java_type_simple_name(java_type: str) -> str:
    """Return the unqualified base name from a Java type string."""
    simple = java_type.strip()
    if "<" in simple:
        simple = simple.split("<", 1)[0]
    if "." in simple:
        simple = simple.rsplit(".", 1)[-1]
    return simple.rstrip("[]")


def java_type_width(java_type: str) -> int | None:
    simple = java_type_simple_name(java_type)
    if simple in {"long", "Long"}:
        return 64
    if simple in {"byte", "short", "int", "char", "Byte", "Short", "Integer", "Character"}:
        return 32
    return None


def jdk_static_integral_field_type(raw_receiver: str, field_name: str) -> str | None:
    receiver = java_type_simple_name(raw_receiver)
    if receiver not in {
        "Byte",
        "Short",
        "Integer",
        "Long",
        "Character",
    }:
        return None
    if field_name in {"SIZE", "BYTES", "MIN_VALUE", "MAX_VALUE"}:
        return "int"
    return None
