"""Shared Java type lookup helpers used by expression lowering."""

from __future__ import annotations

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.name_resolution import has_local_type_before
from j2py.translate.node_utils import (
    ternary_expression_operands,
    type_parameter_names,
    unwrap_parens,
)

FLOATING_MATH_METHODS = frozenset({"round", "floor", "ceil", "sqrt", "log"})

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


def math_round_return_type(source: str) -> str | None:
    """Only a double selects round(double). Integers widen to float first."""
    name = source.removeprefix("java.lang.")
    if name in {"double", "Double"}:
        return "long"
    if name in {"float", "Float"} or name in INTEGRAL_JAVA_TYPES:
        return "int"
    return None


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
    from j2py.translate.member_resolution import java_type_shape
    from j2py.translate.rules.types import (
        is_list_like_java_type,
        java_element_type_from_java_container,
    )

    name = node.child_by_field("name")
    arguments = node.child_by_field("arguments")
    if name is None or arguments is None:
        return None
    method_name = name.text
    receiver = node.child_by_field("object")
    if method_name == "hashCode":
        arity = sum(not is_comment(arg) for arg in arguments.named_children)
        if arity == 0 or (arity == 1 and is_objects_hash_call(node, ctx)):
            return "int"
    if ctx.expression_aliases and method_name in FLOATING_MATH_METHODS:
        # The mapper can compare the result with a long or use it in signed arithmetic.
        if receiver is None:
            if ctx.static_method_imports.get(method_name) != f"java.lang.Math.{method_name}":
                return None
        elif receiver.text == "Math":
            bindings = ctx.name_resolver.bindings
            if (
                "Math" in bindings.file_type_paths
                or bindings.java_type_imports.get("Math", "java.lang.Math") != "java.lang.Math"
                or java_type_of_value(receiver, ctx)
            ):
                return None
        elif receiver.text != "java.lang.Math":
            return None
        if method_name != "round":
            return "double"
        args = [arg for arg in arguments.named_children if not is_comment(arg)]
        if len(args) != 1:
            return None
        arg = unwrap_parens(args[0])
        source = java_expression_type(arg, ctx)
        if source:
            return math_round_return_type(source)
        if arg.type in {"binary_expression", "field_access"} and java_integral_width(arg, ctx):
            return "int"
        return None
    arity = sum(not is_comment(arg) for arg in arguments.named_children)
    if receiver is None or (method_name, arity) not in {("get", 1), ("put", 2)}:
        return None
    java_receiver_type = java_expression_type(receiver, ctx)
    if java_receiver_type is None:
        return None
    if method_name == "get" and is_list_like_java_type(java_receiver_type):
        return java_element_type_from_java_container(java_receiver_type) or java_receiver_type

    # Only a JDK Map<K, V> establishes get(Object) -> V and put(K, V) -> V. A project
    # map can have a different signature even when its name and arity coincide.
    owner = container_owner(receiver, ctx)
    if owner and owner.rpartition(".")[0] in {"java.util", "java.util.concurrent"}:
        shape = java_type_shape(java_receiver_type, ctx.cfg)
        if shape.category == "map" and len(shape.type_args) == 2:
            return shape.type_args[1].raw.removeprefix("? extends ")
    return None


def container_owner(receiver: JavaNode, ctx: TranslationContext) -> str | None:
    """Resolve the class of a receiver without its type arguments."""
    receiver = unwrap_parens(receiver)
    java_type = java_expression_type(receiver, ctx) or resolved_reference_type(receiver, ctx)
    if java_type is None:
        return _static_field_owner(receiver, ctx)
    raw = java_type.partition("<")[0].strip()
    return _reference_in_declaration_scope(receiver, raw, ctx)


def _static_field_owner(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Resolve the class held by a static field that is read through its class name."""
    target = node.child_by_field("object") if node.type == "field_access" else None
    name = node.child_by_field("field")
    if target is None or name is None or has_value_binding(target, ctx):
        return None
    bindings = ctx.name_resolver.bindings
    owner = bindings.file_type_paths.get(target.text, target.text)
    if owner not in bindings.declared_classes:
        return None
    for current in bindings.type_hierarchy(owner):
        for member in bindings.declared_classes[current].fields:
            if member.name == name.text and member.is_static:
                raw = member.java_type.partition("<")[0].strip()
                return reference_type_name(raw, ctx, scope=current)
    return None


def declares_method(
    name: str,
    owner: str | None,
    arity: int,
    ctx: TranslationContext,
    *,
    start_at_super: bool = False,
    varargs: bool = True,
) -> bool | None:
    """Find a project method, distinguishing an unknown base from the method of Object."""
    bindings = ctx.name_resolver.bindings
    seen: set[str] = set()
    while owner and owner not in seen:
        seen.add(owner)
        symbol = bindings.declared_classes.get(owner.partition("<")[0])
        if symbol is None:
            return False if owner in {"Object", "java.lang.Object"} else None
        if not start_at_super and any(
            m.name == name and len(m.param_types) == arity and (varargs or not m.is_varargs)
            for m in symbol.methods
        ):
            return True
        start_at_super = False
        if not symbol.superclass:
            return False
        owner = reference_type_name(symbol.superclass.partition("<")[0], ctx, scope=owner)
    return None


def equals_overloads(
    owner: str | None, ctx: TranslationContext, *, start_at_super: bool = False
) -> set[str]:
    """Return the parameter types of equals(Key) and the like in this type and its supertypes."""
    if owner is None:
        return set()
    bindings = ctx.name_resolver.bindings
    path = owner.partition("<")[0]
    return {
        reference_type_name(method.param_types[0], ctx, scope=current) or method.param_types[0]
        for current in bindings.type_hierarchy(path)
        if not (start_at_super and current == path)
        for method in bindings.declared_classes[current].methods
        if method.name == "equals"
        and len(method.param_types) == 1
        and not method.is_varargs
        and method.param_types[0] not in {"Object", "java.lang.Object"}
    }


def equals_of_object_is_hidden(owner: str | None, ctx: TranslationContext) -> bool:
    """Can an object of this type have another equals method in the place of equals(Object)?"""
    bindings = ctx.name_resolver.bindings
    path = (owner or "").partition("<")[0]
    related = set(bindings.type_hierarchy(path)) | {
        name for name in bindings.declared_classes if path in bindings.type_hierarchy(name)
    }
    for name in related:
        methods = [m for m in bindings.declared_classes[name].methods if m.name == "equals"]
        of_object = [
            m
            for m in methods
            if m.param_types in (["Object"], ["java.lang.Object"]) and not m.is_varargs
        ]
        if len(methods) > len(of_object) and (not of_object or equals_overloads(name, ctx)):
            return True
    return False


def reaches_equals_of_object(
    argument: JavaNode, overloads: set[str], ctx: TranslationContext
) -> bool | None:
    """Does Java pass this argument to equals(Object) and not to an overload? None if unknown."""
    name = resolved_reference_type(argument, ctx) or java_expression_type(argument, ctx)
    if name is None:
        return None
    if name in {"Object", "java.lang.Object"}:
        return True
    declared = ctx.name_resolver.bindings.declared_classes
    name = name.partition("<")[0]
    accepted = {overload.partition("<")[0] for overload in overloads}
    if name in accepted or accepted & set(ctx.name_resolver.bindings.type_hierarchy(name)):
        return False
    # Only a type from this file has known supertypes, and no JDK type extends a project type.
    if accepted <= declared.keys() and (name in declared or name.startswith("java.")):
        return True
    return None


def has_value_binding(receiver: JavaNode, ctx: TranslationContext) -> bool:
    """Check whether a value shadows the type or package at the start of a receiver."""
    root = receiver.text.partition(".")[0]
    return (
        root in ctx.local_names
        or root in ctx.param_names
        or root in ctx.expression_aliases
        or root in ctx.static_field_aliases
        or java_type_of_value(receiver, ctx) is not None
        or ctx.name_resolver.bindings.lexical_field(ctx.containing_class_name or "", root)
        is not None
    )


def is_objects_hash_call(node: JavaNode, ctx: TranslationContext) -> bool:
    """Resolve the owner of a single-argument hashCode call before Python naming."""
    receiver = node.child_by_field("object")
    if receiver is None:
        from j2py.translate.member_resolution import resolve_unqualified_member

        # A local or inherited varargs method may accept a single value.
        if resolve_unqualified_member("hashCode", ctx) is not None:
            return False
        if declares_method("hashCode", ctx.containing_class_name, 1, ctx) is not False:
            return False
        imported = ctx.static_method_imports.get("hashCode")
        if imported:
            return imported == "java.util.Objects.hashCode"
        return "java.util.Objects" in ctx.wildcard_static_imports.values()
    if receiver.text not in {"Objects", "java.util.Objects"}:
        return False
    bindings = ctx.name_resolver.bindings
    if has_value_binding(receiver, ctx):
        return False
    if receiver.text == "java.util.Objects":
        return True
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


# Single-argument JDK conversions. Binary and hex use the unsigned bit pattern.
INTEGRAL_TEXT_FORMATS = {
    ("java.lang.Integer", "toString"): (32, "d"),
    ("java.lang.Integer", "toBinaryString"): (32, "b"),
    ("java.lang.Integer", "toHexString"): (32, "x"),
    ("java.lang.Long", "toString"): (64, "d"),
    ("java.lang.Long", "toBinaryString"): (64, "b"),
    ("java.lang.Long", "toHexString"): (64, "x"),
    ("java.lang.Character", "toString"): (32, "c"),
}


BOXED_JAVA_TYPES = frozenset(
    f"java.lang.{name}"
    for name in ("Byte", "Short", "Integer", "Long", "Float", "Double", "Boolean", "Character")
)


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
    element = java_type_strip_one_array_dimension(name)
    if element is not None:
        resolved = reference_type_name(element, ctx, scope=scope)
        return f"{resolved}[]" if resolved else None
    bindings = ctx.name_resolver.bindings
    owner = scope or ctx.containing_class_name
    if "." in name:
        if owner and owner not in bindings.declared_classes:
            owner = bindings.file_type_paths.get(owner, owner)
        return bindings.resolve_type(name, owner or "") or name
    if owner:
        if owner not in bindings.declared_classes:
            owner = bindings.file_type_paths.get(owner, owner)
        while owner:
            if name in bindings.type_parameters.get((owner, ""), set()):
                return None
            for current in bindings.type_hierarchy(owner):
                nested = f"{current}.{name}"
                if nested in bindings.declared_classes:
                    return nested
            owner = owner.rpartition(".")[0]
    if name in bindings.compilation_unit_types:
        return name
    if name in bindings.java_type_imports:
        return bindings.java_type_imports[name]
    if "java.util" in bindings.wildcard_packages and name in {
        "List",
        "ArrayList",
        "LinkedList",
        "Vector",
        "Map",
        "HashMap",
        "LinkedHashMap",
        "TreeMap",
        "SortedMap",
        "NavigableMap",
        "WeakHashMap",
        "IdentityHashMap",
        "EnumMap",
        "Hashtable",
    }:
        return f"java.util.{name}"
    if "java.util.concurrent" in bindings.wildcard_packages and name in {
        "ConcurrentMap",
        "ConcurrentHashMap",
        "ConcurrentNavigableMap",
        "ConcurrentSkipListMap",
    }:
        return f"java.util.concurrent.{name}"
    # An explicit static import of an unknown member is registered as both
    # a field and a method. It may instead name a nested type.
    if name in bindings.static_field_aliases and name in bindings.static_method_imports:
        imported = bindings.static_method_imports[name].removeprefix(f"{bindings.package_name}.")
        if imported in bindings.declared_classes:
            return imported
        if imported.rpartition(".")[0] not in bindings.declared_classes:
            return None
    qualified = f"java.lang.{name}"
    if name in {"String", "Comparable"} or qualified in BOXED_JAVA_TYPES:
        return qualified
    return name


def _reference_in_declaration_scope(
    node: JavaNode, java_type: str, ctx: TranslationContext
) -> str | None:
    """Resolve array and collection types in the scope that declared the container."""
    source = unwrap_parens(node)
    while source.type in {"array_access", "method_invocation"}:
        container = source.child_by_field("array" if source.type == "array_access" else "object")
        if container is None:
            break
        source = unwrap_parens(container)
    if (
        source.type == "identifier"
        and ctx.containing_class_name
        and source.text in ctx.class_field_java_types
        and source.text not in ctx.param_names | ctx.local_names
        and source.text not in ctx.expression_aliases
    ):
        bindings = ctx.name_resolver.bindings
        field = bindings.lexical_field(ctx.containing_class_name, source.text)
        if field:
            owner, member, _ = field
            # A caller that asks about the erased class keeps it without type arguments.
            if node.type == "identifier" and java_type != member.java_type.partition("<")[0]:
                java_type = member.java_type
            if java_type in bindings.type_parameters.get((owner, ""), set()):
                return java_type
            return reference_type_name(java_type, ctx, scope=owner)
    if source.type == "field_access":
        target = source.child_by_field("object")
        if target is not None and target.type != "this":
            scope = resolved_reference_type(target, ctx)
            if not scope:
                return None
            return reference_type_name(java_type, ctx, scope=scope.partition("<")[0])
    if is_type_parameter(node, java_type):
        return java_type
    if has_local_type_before(node, java_type.partition("<")[0]):
        return None  # A class declared in this method hides a member class.
    return reference_type_name(java_type, ctx)


def resolved_reference_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Resolve a Java comparison receiver before Python collapses types such as char and String."""
    node = unwrap_parens(node)
    if node.type == "string_literal":
        return "java.lang.String"
    if node.type == "array_creation_expression":
        base = node.child_by_field("type")
        if base:
            dims = sum(
                len(part.children_by_type("["))
                for part in node.children_by_type("dimensions", "dimensions_expr")
            )
            return reference_type_name(base.text + "[]" * dims, ctx)
    if node.type == "array_access":
        array = node.child_by_field("array")
        array_type = resolved_reference_type(array, ctx) if array else None
        if array_type and array_type.endswith("[]"):
            return java_type_strip_one_array_dimension(array_type)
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
        # A spread parameter stores its element type for overload selection.
        # Within the method body it denotes the array, including a null array.
        if node.type == "identifier" and node.text in ctx.spread_param_names:
            java_type += "[]"
        return _reference_in_declaration_scope(node, java_type, ctx)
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
        "format",
        "join",
        "valueOf",
        "substring",
        "trim",
        "toLowerCase",
        "toUpperCase",
    }:
        return owner
    if arity == 1 and (owner, name.text) in INTEGRAL_TEXT_FORMATS:
        return "java.lang.String"
    if name.text == "valueOf" and owner in BOXED_JAVA_TYPES:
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
