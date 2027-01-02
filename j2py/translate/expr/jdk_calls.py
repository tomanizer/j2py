"""Java standard-library method call lowering helpers."""

from __future__ import annotations

import ast
from collections.abc import Callable
from typing import TypeAlias

from j2py.parse.java_ast import JavaNode
from j2py.translate.classes.model import TYPE_DECLARATION_NODES
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.access import (
    _checked_read,
    _is_value_operand,
    _runtime_helper_name,
    _unbox_argument,
    _widen_integral,
    is_boolean_constant,
)
from j2py.translate.expr.types import infer_expression_py_type
from j2py.translate.java_types import (
    FLOATING_MATH_METHODS,
    INTEGRAL_TEXT_FORMATS,
    container_owner,
    declares_method,
    equals_of_object_is_hidden,
    equals_overloads,
    is_integral_java_type,
    is_objects_hash_call,
    is_type_parameter,
    java_expression_type,
    java_integral_width,
    java_type_simple_name,
    java_type_strip_one_array_dimension,
    java_type_width,
    math_round_return_type,
    reaches_equals_of_object,
    reference_type_name,
    resolved_reference_type,
)
from j2py.translate.name_resolution import enclosing_type_path
from j2py.translate.node_utils import (
    first_child_by_type,
    ternary_expression_operands,
    unwrap_parens,
)
from j2py.translate.rules.literals import normalize_java_format_literal_expr
from j2py.translate.rules.naming import _receiver_simple_name
from j2py.translate.rules.types import is_list_like_type

StaticCallTranslator: TypeAlias = Callable[
    [JavaNode, str, list[JavaNode], list[str], TranslationContext],
    str | None,
]
InstanceCallTranslator: TypeAlias = Callable[
    [
        JavaNode,
        str,
        str,
        list[JavaNode],
        list[JavaNode],
        list[str],
        str,
        TranslationContext,
    ],
    str | None,
]


def translate_known_static_method_invocation(
    node: JavaNode,
    *,
    raw_receiver: str,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
    reference_arg_type: str | None = None,
) -> str | None:
    receiver = _receiver_simple_name(raw_receiver)
    conversion = INTEGRAL_TEXT_FORMATS.get((f"java.lang.{receiver}", method_name))
    if receiver in {"String", "Character", "Boolean"} or conversion is not None:
        target = node.child_by_field("object")
        owner = resolved_reference_type(target, ctx) if target is not None else None
        if (owner or reference_type_name(raw_receiver, ctx)) != f"java.lang.{receiver}":
            return None
    if conversion is not None and len(args) == 1:
        bits, spec = conversion
        primitive = java_expression_type(arg_nodes[0], ctx) if arg_nodes else reference_arg_type
        if spec == "d" and primitive in {"byte", "short", "int", "long"}:
            return f"str({args[0]})"
        if spec == "c" and primitive == "char":
            return f"str({args[0]})"
        return _checked_read(node, "_j2py_int_text", [args[0], str(bits), repr(spec)], ctx)
    if receiver == "Boolean" and method_name in {"valueOf", "parseBoolean"} and len(args) == 1:
        argument_type = java_expression_type(arg_nodes[0], ctx) if arg_nodes else reference_arg_type
        if method_name == "valueOf" and argument_type == "boolean":
            return f"({args[0]})"
        if (
            method_name == "valueOf"
            and (argument_type or "").removeprefix("java.lang.") == "Boolean"
        ):
            return _checked_read(node, "_j2py_unbox", args, ctx)
        # An unresolved valueOf argument can be a boolean expression or a string.
        if method_name == "valueOf" and argument_type is None:
            ctx.diagnostics.warn(
                node, reason="verify Boolean.valueOf for a null argument of unknown type"
            )
            return (
                "(lambda v: v if isinstance(v, bool) else v is not None and v.lower() == 'true')"
                f"({args[0]})"
            )
        # Java accepts only the case-insensitive string "true"; null is false.
        return f"(lambda v: v is not None and v.lower() == 'true')({args[0]})"
    if receiver == "String" and method_name == "valueOf" and len(args) == 1:
        argument_type = (
            resolved_reference_type(arg_nodes[0], ctx) if arg_nodes else reference_arg_type
        )
        # A bare null and a conditional containing only nulls select char[].
        if "".join((argument_type or "").split()) == "char[]" or (
            arg_nodes and _only_null_branches(arg_nodes[0])
        ):
            args = [_checked_read(node, "_j2py_unbox", [args[0]], ctx)]
        elif arg_nodes:
            operand = unwrap_parens(arg_nodes[0])
            source = ctx.stream_element_types.get(operand.text)
            if source and "".join(source.split()).endswith("[]"):
                # An array passed as Object uses identity, never its contents.
                ctx.diagnostics.record(
                    operand,
                    supported=False,
                    reason="String.valueOf(Object) needs JVM array identity",
                )
                ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_string_value")
                return f"_j2py_string_value({args[0]}, array_as_object=True)"
    if len(args) == 1 and receiver in {"Integer", "Long", "Double"}:
        argument_type = java_expression_type(arg_nodes[0], ctx) if arg_nodes else reference_arg_type
        boxed = (argument_type or "").removeprefix("java.lang.")
        narrow = boxed in {"Byte", "Short", "Character", "Integer"}
        if (receiver == "Integer" and narrow and method_name == "valueOf") or (
            receiver == "Long"
            and (narrow or boxed == "Long")
            and method_name in {"valueOf", "hashCode"}
        ):
            args = [_unbox_argument(node, args[0], argument_type, ctx)]
        elif not arg_nodes:
            # String parsing is a different overload, with its own syntax,
            # ranges and exceptions. Do not treat it as primitive unboxing.
            return None
    if receiver == "Math":
        return _translate_math_static_call(
            node, method_name, arg_nodes, args, ctx, reference_arg_type
        )
    translator = _STATIC_CALL_TRANSLATORS.get(receiver)
    if translator is None:
        return None
    return translator(node, method_name, arg_nodes, args, ctx)


_UTF16_CALLS = {
    "length": ("_j2py_utf16_length", {0}),
    "charAt": ("_j2py_utf16_char", {1}),
    "codePointAt": ("_j2py_utf16_point", {1}),
    "substring": ("_j2py_utf16_slice", {1, 2}),
}


def _only_null_branches(node: JavaNode) -> bool:
    node = unwrap_parens(node)
    if node.type != "ternary_expression":
        return node.type == "null_literal"
    parts = ternary_expression_operands(node)
    return parts is not None and all(_only_null_branches(branch) for branch in parts[1:])


def _hash_operand_type(value: JavaNode, ctx: TranslationContext) -> str | None:
    """Recover the promoted width before Objects.hashCode boxes a numeric expression."""
    value = unwrap_parens(value)
    result = resolved_reference_type(value, ctx)
    if result is not None:
        return result
    if value.type == "binary_expression":
        width = java_integral_width(value, ctx)
        if width:
            return "long" if width == 64 else "int"
        op = value.child_by_field("operator")
        left, right = value.child_by_field("left"), value.child_by_field("right")
        if not left or not right or not op or op.text not in {"+", "-", "*", "/", "%"}:
            return None
    elif value.type == "ternary_expression" and (parts := ternary_expression_operands(value)):
        left, right = parts[1:]
    else:
        return None
    types = {_hash_operand_type(branch, ctx) for branch in (left, right)}
    if types <= {"byte", "short", "char", "int", "long", "float", "double"}:
        for promoted in ("double", "float", "long"):
            if promoted in types:
                return promoted
        return "int"
    return None


def _translate_value_hash(
    node: JavaNode,
    value: JavaNode,
    expression: str,
    ctx: TranslationContext,
    *,
    nullable: bool,
) -> str | None:
    """Resolve a direct virtual call or Objects.hashCode's nullable dispatch."""
    value = unwrap_parens(value)
    java_type = _hash_operand_type(value, ctx)
    if value.type == "null_literal" or java_type == "java.lang.String":
        if nullable:
            helper = _runtime_helper_name("_j2py_string_hash", ctx)
            return f"{helper}({expression}, nullable=True)"
        return _checked_read(node, "_j2py_string_hash", [expression], ctx)

    if value.type == "field_access" and expression in {"True", "False"}:
        return "1231" if expression == "True" else "1237"

    if value.type in {"this", "super"}:
        java_type = ctx.containing_class_name
    declared = declares_method("hashCode", java_type, 0, ctx, start_at_super=value.type == "super")
    if declared and not nullable:
        return None
    if (
        (declared is False and java_type not in {"Object", "java.lang.Object"})
        or (java_type and java_type.endswith("[]"))
        or java_type in {"float", "double", "java.lang.Float", "java.lang.Double"}
    ):
        ctx.diagnostics.record(node, supported=False, reason="hashCode requires a Java adapter")
        return None
    if nullable and java_type in {"Object", "java.lang.Object"}:
        ctx.diagnostics.record(
            node, supported=False, reason="Objects.hashCode requires a known Java value type"
        )
        # Preserve an existing Objects adapter for an explicitly erased argument.
        return None

    kind = ""
    if java_type in {
        "byte",
        "short",
        "int",
        "java.lang.Byte",
        "java.lang.Short",
        "java.lang.Integer",
    }:
        kind = "int"
    elif java_type in {"long", "java.lang.Long"}:
        kind = "long"
    elif java_type == "java.math.BigInteger":
        kind = "bigint"
    elif java_type:
        raw = java_type.partition("<")[0]
        if reference_type_name(raw, ctx) in {
            "java.util.List",
            "java.util.ArrayList",
            "java.util.LinkedList",
            "java.util.Vector",
        }:
            kind = "list"
    if not declared and kind not in {"int", "long", "bigint"}:
        ctx.diagnostics.warn(node, reason="verify runtime hashCode dispatch and erased Java types")
    args = [expression]
    if kind:
        args.append(f"kind={kind!r}")
    if not ctx.cfg.snake_case_methods:
        args.append("snake_case=False")
    if nullable:
        helper = _runtime_helper_name("_j2py_hash_code", ctx)
        return f"{helper}({', '.join(args)}, nullable=True)"
    return _checked_read(node, "_j2py_hash_code", args, ctx)


def translate_jdk_instance_method_invocation(
    node: JavaNode,
    *,
    method_name: str,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if method_name == "getClass" and not arg_nodes and _is_value_operand(node):
        # super.getClass() still observes this object's most-derived runtime class.
        target = "self" if receiver_nodes[0].type == "super" else receiver
        return _checked_read(node, "_j2py_get_class", [target], ctx)
    if (
        method_name == "toString"
        and not arg_nodes
        and (
            _is_value_operand(node)
            or (
                receiver_nodes
                and (
                    is_boolean_constant(receiver_nodes[0], ctx)
                    or resolved_reference_type(receiver_nodes[0], ctx) == "java.lang.Boolean"
                )
            )
        )
    ):
        return _checked_read(node, "_j2py_to_string", [receiver], ctx)
    if method_name == "hashCode" and not arg_nodes and receiver_nodes:
        return _translate_value_hash(node, receiver_nodes[0], receiver, ctx, nullable=False)
    if receiver_nodes and method_name in _UTF16_CALLS:
        helper, arities = _UTF16_CALLS[method_name]
        if len(arg_nodes) in arities:
            java_type = java_expression_type(receiver_nodes[0], ctx)
            if java_type in {"String", "java.lang.String"}:
                return _checked_read(node, helper, [receiver, *arg_expressions], ctx)
            ctx.diagnostics.warn(
                node, reason=f"verify UTF-16 {method_name} for non-String receiver"
            )
    translator = _INSTANCE_CALL_TRANSLATORS.get(method_name)
    if translator is None:
        return None
    return translator(
        node,
        receiver,
        raw_receiver,
        receiver_nodes,
        arg_nodes,
        arg_expressions,
        args,
        ctx,
    )


def translate_string_format(
    args: list[str],
    *,
    arg_nodes: list[JavaNode] | None = None,
    ctx: TranslationContext | None = None,
) -> str:
    args = [normalize_java_format_literal_expr(args[0]), *args[1:]] if args else args
    if len(args) == 1:
        return args[0]
    if len(args) == 2:
        if (
            arg_nodes is not None
            and ctx is not None
            and _is_spread_parameter_arg(arg_nodes[1], ctx)
        ):
            return f"{args[0]} % tuple({args[1]})"
        return f"{args[0]} % {args[1]}"
    return f"{args[0]} % ({', '.join(args[1:])})"


def _is_spread_parameter_arg(node: JavaNode, ctx: TranslationContext) -> bool:
    return node.type == "identifier" and node.text in ctx.spread_param_names


def _floating_math_mapper(
    node: JavaNode,
    method: str,
    argument: str,
    java_type: str | None,
    width: int | None,
    ctx: TranslationContext,
) -> str | None:
    """Choose the Java overload before Python erases the argument width."""
    source = (java_type or "").removeprefix("java.lang.")
    if not width and source not in {"float", "Float", "double", "Double"}:
        return None
    if source in {"Byte", "Short", "Integer", "Long", "Float", "Double", "Character"}:
        argument = _unbox_argument(node, argument, java_type, ctx)
    elif source == "char":
        argument = f"ord({argument})"
    helper = f"_j2py_{method}"
    ctx.diagnostics.imports.need_line(f"from j2py_runtime import {helper}")
    if method == "round":
        # Even a long selects round(float), which saturates at the int limits.
        if width:
            argument = _widen_integral(argument, "float", ctx)
        bits = 64 if math_round_return_type(source) == "long" else 32
        return f"{helper}({argument}, {bits})"
    if width:
        argument = _widen_integral(argument, "double", ctx)
    return f"{helper}({argument})"


def _translate_math_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
    reference_arg_type: str | None,
) -> str | None:
    # Both method references and forwarding lambdas can supply the stream
    # element directly, without translating an argument AST.
    width = java_type_width(reference_arg_type) if reference_arg_type else None
    if method_name in FLOATING_MATH_METHODS and len(args) == 1:
        if not arg_nodes:
            return _floating_math_mapper(node, method_name, args[0], reference_arg_type, width, ctx)
        if ctx.expression_aliases:
            # A lambda may pass an expression or a captured value, whose
            # Java type is independent of the stream element's type.
            value = arg_nodes[0]
            source = java_expression_type(value, ctx)
            width = java_integral_width(value, ctx)
            if not source and not width and method_name != "round":
                # These calls take double only, even after a preceding map
                # has erased the element type. Unbox computed values too.
                args = [_unbox_argument(node, args[0], source, ctx)]
                source = "double"
            mapped = _floating_math_mapper(node, method_name, args[0], source, width, ctx)
            if mapped is not None:
                return mapped
            ctx.diagnostics.record(
                value, supported=False, reason=f"Math.{method_name} mapper type unresolved"
            )
            ctx.diagnostics.imports.need_todo_sentinel()
            return f"__j2py_todo__({node.text!r})"
    if not arg_nodes and len(args) == 1:
        if (
            method_name == "abs"
            and not width
            and java_type_simple_name(reference_arg_type or "") not in {"Float", "Double"}
        ):
            return None
        if method_name in {"incrementExact", "decrementExact", "negateExact"} and not width:
            return None
        args = [_unbox_argument(node, args[0], reference_arg_type, ctx)]
    elif len(arg_nodes) == 1:
        argument = arg_nodes[0]
        argument_type = java_expression_type(argument, ctx)
        # A composed mapper still has an argument AST. Use its arithmetic
        # width, which may differ from the element's after numeric promotion.
        if method_name == "abs" and any(
            name.text in ctx.expression_aliases for name in argument.find_all("identifier")
        ):
            width = java_integral_width(argument, ctx)
        if width or argument_type in {"Character", "java.lang.Character"}:
            args = [_unbox_argument(node, args[0], argument_type, ctx)]
    if method_name == "abs" and width:
        # The minimum signed value has no positive counterpart.
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_signed")
        return f"_j2py_signed(abs({args[0]}), {width})"
    exact = {"addExact": "+", "subtractExact": "-", "multiplyExact": "*"}
    expression = None
    if method_name in exact and len(args) == 2:
        expression = f"({args[0]}) {exact[method_name]} ({args[1]})"
    if len(args) == 1:
        expression = {
            "incrementExact": f"({args[0]} + 1)",
            "decrementExact": f"({args[0]} - 1)",
            "negateExact": f"-({args[0]})",
            "toIntExact": args[0],
        }.get(method_name)
    if expression is not None:
        widths = (
            [width] if reference_arg_type else [java_integral_width(arg, ctx) for arg in arg_nodes]
        )
        if method_name == "toIntExact":
            widths = [32]
        if widths and None not in widths:
            bits = 64 if 64 in widths else 32
            ctx.diagnostics.warn(
                node, reason=f"Math.{method_name} overflow raises Python OverflowError"
            )
            ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_signed")
            return f"_j2py_signed({expression}, {bits}, checked=True)"
        if not arg_nodes:
            return None
        ctx.diagnostics.warn(node, reason=f"Math.{method_name} overflow width unresolved")
        return f"({expression})"
    return _translate_math_call(node, method_name, args, ctx)


def _translate_integer_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "compare" and len(args) == 2 and ctx.expression_aliases:
        return _checked_read(node, "_j2py_integer_compare", args, ctx)
    return _translate_integer_call(method_name, args, ctx)


def _translate_character_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "valueOf" and len(args) == 1:
        return args[0]
    case_conversion = _translate_character_case_conversion(method_name, arg_nodes, args, ctx)
    if case_conversion is not None:
        return case_conversion
    return _translate_character_char_predicate(node, method_name, arg_nodes, args, ctx)


def _translate_long_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "parseLong" and len(args) in {1, 2}:
        return f"int({', '.join(args)})"
    if method_name == "valueOf" and len(args) in {1, 2}:
        return f"int({', '.join(args)})"
    if method_name == "hashCode" and len(args) == 1:
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_long_hash_code")
        return f"_j2py_long_hash_code({args[0]})"
    if method_name == "decode" and len(args) == 1:
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_decode_int")
        return f"_j2py_decode_int({args[0]})"
    return None


def _translate_double_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "parseDouble" and len(args) == 1:
        return f"float({args[0]})"
    return None


def _translate_string_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "valueOf" and len(args) == 1:
        return f"{_runtime_helper_name('_j2py_string_value', ctx)}({args[0]})"
    if method_name == "format" and args:
        format_args = args[1:] if arg_nodes and _is_locale_argument(arg_nodes[0]) else args
        format_arg_nodes = (
            arg_nodes[1:] if arg_nodes and _is_locale_argument(arg_nodes[0]) else arg_nodes
        )
        if len(format_args) == 2 and format_args[0] == '"%s"':
            argument = resolved_reference_type(format_arg_nodes[1], ctx)
            if argument in {"java.lang.String", "java.lang.String[]"}:
                helper = (
                    "_j2py_format_first"
                    if argument == "java.lang.String[]"
                    else "_j2py_string_value"
                )
                return f"{_runtime_helper_name(helper, ctx)}({format_args[1]})"
        return translate_string_format(format_args, arg_nodes=format_arg_nodes, ctx=ctx)
    if method_name == "join" and len(args) >= 2:
        # A single String is one vararg, even when null. A null array is an error.
        element_type = resolved_reference_type(arg_nodes[1], ctx)
        single = element_type in {
            "java.lang.String",
            "java.lang.CharSequence",
            "java.lang.StringBuilder",
        }
        if element_type in {"CharSequence", "StringBuilder"}:
            single = element_type not in ctx.name_resolver.bindings.declared_classes
        elements = f"[{', '.join(args[1:])}]" if len(args) > 2 or single else args[1]
        return _checked_read(node, "_j2py_string_join", [args[0], elements], ctx)
    return None


def _translate_system_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "arraycopy" and len(args) == 5:
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_arraycopy")
        return f"_j2py_arraycopy({', '.join(args)})"
    return None


def _translate_enum_set_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    # Map the JDK factory methods onto the order-preserving runtime EnumSet so
    # iteration order and ``toString`` match Java (a plain Python set loses both).
    runtime_methods = {
        "of": "of",
        "allOf": "all_of",
        "noneOf": "none_of",
        "copyOf": "copy_of",
        "complementOf": "complement_of",
        "range": "range",
    }
    py_method = runtime_methods.get(method_name)
    if py_method is not None:
        ctx.diagnostics.imports.need_line("from j2py_runtime import EnumSet")
        return f"EnumSet.{py_method}({', '.join(args)})"
    return None


def _translate_collections_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    return _translate_collections_call(node, method_name, args, ctx)


def _translate_arrays_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "toString" and len(args) == 1:
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_array_to_string")
    if method_name == "asList" and len(args) == 1:
        is_array = _is_object_array(arg_nodes[0], ctx)
        explicit = first_child_by_type(node, "type_arguments")
        if is_array and explicit is not None:
            # Arrays.<String[]>asList(names) makes a list with one array.
            array_type = resolved_reference_type(arg_nodes[0], ctx) or "Object[]"
            is_array = array_type.count("[]") > explicit.text.count("[]")
        if is_array:
            return _compared(args[0])  # The list is a view of the array, so both share changes.
        if is_array is None:
            ctx.diagnostics.warn(
                node, reason="unknown argument type in Arrays.asList; verify that it is no array"
            )
    return _translate_arrays_call(method_name, args)


def _is_object_array(node: JavaNode, ctx: TranslationContext) -> bool | None:
    """Whether Arrays.asList lists the elements of its only argument. None means unknown."""
    node = unwrap_parens(node)
    if node.type == "ternary_expression" and (parts := ternary_expression_operands(node)):
        branches = {_is_object_array(branch, ctx) for branch in parts[1:]}
        return branches.pop() if len(branches) == 1 else None
    if node.type in {"object_creation_expression", "binary_expression", "class_literal", "this"}:
        return False
    if node.type == "identifier" and node.text in ctx.spread_param_names:
        java_type: str | None = f"{java_expression_type(node, ctx) or 'Object'}[]"
    else:
        java_type = java_expression_type(node, ctx)
        if java_type in {None, "var"}:
            java_type = resolved_reference_type(node, ctx)
    if java_type is not None and java_type != "var":
        element = java_type_strip_one_array_dimension(java_type)
        return element is not None and element not in _PRIMITIVE_TYPES
    name, receiver = node.child_by_field("name"), node.child_by_field("object")
    if (
        name is not None
        and name.text == "split"
        and receiver is not None
        and infer_expression_py_type(receiver, ctx) == "str"
    ):
        return True
    py_type = infer_expression_py_type(node, ctx)
    return False if py_type in {"str", "int", "float", "bool"} else None


_PRIMITIVE_TYPES = {"boolean", "byte", "char", "short", "int", "long", "float", "double"}


def _translate_objects_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "hashCode" and len(arg_nodes) == 1 and is_objects_hash_call(node, ctx):
        return _translate_value_hash(node, arg_nodes[0], args[0], ctx, nullable=True)
    return _translate_objects_call(method_name, arg_nodes, args)


def _translate_preconditions_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    return _translate_preconditions_call(method_name, args)


def _simple_instance_translator(
    template: str,
    *,
    arg_count: int | None = None,
    require_args: bool = False,
    require_no_args: bool = False,
) -> InstanceCallTranslator:
    def translate(
        node: JavaNode,
        receiver: str,
        raw_receiver: str,
        receiver_nodes: list[JavaNode],
        arg_nodes: list[JavaNode],
        arg_expressions: list[str],
        args: str,
        ctx: TranslationContext,
    ) -> str | None:
        if require_no_args and args:
            return None
        if require_args and not args:
            return None
        if arg_count is not None and len(arg_nodes) != arg_count:
            return None
        return template.format(receiver=receiver, args=args)

    return translate


def _translate_is_empty_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if arg_nodes or not receiver_nodes:
        return None
    target = unwrap_parens(receiver_nodes[0])
    if target.type in {"this", "super"}:
        return None
    # Leave known project methods to normal dispatch. For ambiguous receivers
    # the runtime checks for a project method before using the value's length.
    java_type = java_expression_type(target, ctx)
    if java_type and java_type != "var" and target.type != "string_literal":
        raw = java_type.partition("<")[0].strip()
        bindings = ctx.name_resolver.bindings
        if raw in bindings.compilation_unit_types or raw in ctx.nested_class_names:
            return None
        # A nested type shadows a JDK name only inside its enclosing class.
        if nested := bindings.file_type_paths.get(raw):
            enclosing = nested.rpartition(".")[0]
            owner = ctx.containing_class_name or ""
            scope = bindings.file_type_paths.get(owner, owner)
            if scope == enclosing or scope.startswith(f"{enclosing}."):
                return None
        imported = bindings.imported_types.get(raw)
        qualified = (imported.java_name if imported else None) or raw
        mapped = ctx.cfg.collection_map.get(raw) or ctx.cfg.type_map.get(raw)
        if (
            "." in qualified
            and not qualified.startswith(("java.lang.", "java.util."))
            and mapped not in {"str", "list", "set", "dict", "tuple", "collections.deque"}
        ):
            return None
    elif (
        raw_receiver in ctx.declared_type_method_return_types
        or infer_expression_py_type(target, ctx) in ctx.declared_type_method_return_types
    ):
        return None
    operands = [receiver]
    if not ctx.cfg.snake_case_methods:
        operands.append("snake_case=False")
    return _checked_read(node, "_j2py_is_empty", operands, ctx)


def _translate_contains_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if (
        args
        and len(arg_expressions) == 1
        and receiver_nodes[0].type != "super"
        and not raw_receiver.split(".")[-1][:1].isupper()
    ):
        return f"{args} in {receiver}"
    return None


def _translate_predicate_test_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if len(arg_expressions) != 1 or not receiver_nodes:
        return None
    receiver_type = java_expression_type(receiver_nodes[0], ctx)
    if receiver_type is None:
        receiver_type = ctx.variable_java_types.get(raw_receiver) or ctx.variable_java_types.get(
            receiver,
        )
    if receiver_type is not None and java_type_simple_name(receiver_type) == "Predicate":
        return f"{receiver}({args})"
    return None


def _translate_to_array_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    return f"list({receiver})"


def _translate_clone_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if args or not receiver_nodes:
        return None
    if not _is_array_or_list_like_receiver(receiver_nodes[0], ctx):
        return None
    return f"list({receiver})"


def _is_array_or_list_like_receiver(node: JavaNode, ctx: TranslationContext) -> bool:
    inferred_type = infer_expression_py_type(node, ctx)
    if inferred_type is not None and is_list_like_type(inferred_type):
        return True
    return _is_list_like_passthrough_call(node, ctx)


def _is_list_like_passthrough_call(node: JavaNode, ctx: TranslationContext) -> bool:
    if node.type != "method_invocation":
        return False
    named = [child for child in node.named_children if child.type != "comment"]
    if len(named) < 2:
        return False
    args_node = next((child for child in named if child.type == "argument_list"), None)
    if args_node is None:
        return False
    args_index = named.index(args_node)
    method_node = named[args_index - 1]
    if method_node.text not in {
        "checkNotNull",
        "nonNull",
        "nonNullOrThrow",
        "requireNonNull",
    }:
        return False
    first_arg = next(iter(args_node.named_children), None)
    if first_arg is None:
        return False
    inferred_type = infer_expression_py_type(first_arg, ctx)
    return inferred_type is not None and is_list_like_type(inferred_type)


def _in_anonymous_class(node: JavaNode) -> bool:
    current = node.node.parent
    while current is not None and current.type not in TYPE_DECLARATION_NODES:
        if current.type == "object_creation_expression":
            return True
        current = current.parent
    return False


def _translate_equals_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if args:
        if len(arg_nodes) == 2 and raw_receiver.split(".")[-1][:1].isupper():
            return " == ".join(map(_compared, arg_expressions))
        if len(arg_nodes) != 1:
            ctx.diagnostics.record(
                node,
                supported=False,
                reason="equals invocation with unexpected argument count",
            )
            return f"__j2py_todo__({node.text!r})"
        target = unwrap_parens(receiver_nodes[0]) if receiver_nodes else None
        if target is not None:
            is_super = target.type == "super"
            owner = (
                enclosing_type_path(node)
                if target.type in {"this", "super"}
                else resolved_reference_type(target, ctx)
            )
            declared = declares_method(
                "equals", owner, 1, ctx, start_at_super=is_super, varargs=False
            )
            record = ctx.name_resolver.bindings.declared_classes.get(
                (owner or "").partition("<")[0]
            )
            if declared and record is not None and record.is_record:
                # A dataclass compares its fields. j2py does not write the methods of a record.
                ctx.diagnostics.warn(
                    node, reason="equals of a record is not translated; verify the comparison"
                )
                return f"{_compared(receiver)} == {_compared(args)}"
            if is_super and declared is False and not _in_anonymous_class(node):
                return f"self is {_compared(args)}"
            # Java asks the receiver. Python's == can ask a subclass on the right first.
            overloads = equals_overloads(owner, ctx, start_at_super=is_super)
            if declared and overloads and arg_nodes[0].type != "null_literal":
                reaches_object = reaches_equals_of_object(arg_nodes[0], overloads, ctx)
                if reaches_object and not is_super:
                    return _checked_read(node, "_j2py_object_equals", [receiver, args], ctx)
                if reaches_object is not False:
                    ctx.diagnostics.record(
                        node,
                        supported=False,
                        reason="the argument type decides which equals overload Java calls",
                    )
                    return f"__j2py_todo__({node.text!r})"
            is_hidden = not (overloads or is_super) and equals_of_object_is_hidden(owner, ctx)
            if declared and is_hidden:
                return _checked_read(node, "_j2py_object_equals", [receiver, args], ctx)
            if is_super or declared:
                return f"{receiver}.equals({args})"
        if arg_nodes[0].type == "null_literal":
            return f"{receiver} is None"
        # Python has True == 1. A Boolean constant equals only the same boolean.
        if is_boolean_constant(receiver_nodes[0] if receiver_nodes else None, ctx):
            return f"{_operand(args)} is {receiver}"
        if is_boolean_constant(arg_nodes[0], ctx):
            return f"{_operand(receiver)} is {args}"
        return f"{_compared(receiver)} == {_compared(args)}"
    return None


def _compared(expression: str) -> str:
    """Parenthesize an operand that Python would otherwise split or chain at a comparison."""
    try:
        parsed = ast.parse(expression, mode="eval").body
    except SyntaxError:
        return f"({expression})"
    loose = (ast.IfExp, ast.BoolOp, ast.Compare, ast.Lambda, ast.NamedExpr)
    negated = isinstance(parsed, ast.UnaryOp) and isinstance(parsed.op, ast.Not)
    # Inside its own parentheses, the expression starts after the first column.
    needs = (isinstance(parsed, loose) or negated) and parsed.col_offset == 0
    return f"({expression})" if needs else expression


def _operand(expression: str) -> str:
    """Parenthesize an expression that binds more loosely than a comparison."""
    try:
        parsed = ast.parse(expression, mode="eval").body
    except SyntaxError:
        return f"({expression})"
    simple = (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.Constant)
    return expression if isinstance(parsed, simple) else f"({expression})"


def _translate_code_point_at_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    # codePointAt returns the int code point, unlike charAt (a char). Python str is a
    # code-point sequence, so this mirrors charAt's index lowering wrapped in ord(). Like
    # charAt, it indexes in code-point space rather than Java's UTF-16 code-unit space.
    if args and len(arg_nodes) == 1:
        return f"ord({receiver}[{args}])"
    return None


def _translate_substring_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if not args:
        return None
    if len(arg_nodes) == 1:
        return f"{receiver}[{args}:]"
    if len(arg_nodes) == 2:
        return f"{receiver}[{arg_expressions[0]}:{arg_expressions[1]}]"
    return None


def _translate_char_value_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if args or not receiver_nodes:
        return None
    receiver_type = java_expression_type(receiver_nodes[0], ctx)
    if receiver_type is None:
        receiver_type = ctx.variable_java_types.get(raw_receiver) or ctx.variable_java_types.get(
            receiver,
        )
    if receiver_type is not None and java_type_simple_name(receiver_type) == "Character":
        return receiver
    return None


def _translate_unboxing_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    """A Python value has no box. Only the null check of the Java call is left."""
    name = node.child_by_field("name")
    if args or not receiver_nodes or name is None:
        return None
    if resolved_reference_type(receiver_nodes[0], ctx) != _UNBOXING_METHODS[name.text]:
        return None
    return _checked_read(node, "_j2py_unbox", [receiver], ctx)


# Conversions to another width, such as Integer.byteValue(), change the value.
_UNBOXING_METHODS = {
    "booleanValue": "java.lang.Boolean",
    "byteValue": "java.lang.Byte",
    "shortValue": "java.lang.Short",
    "intValue": "java.lang.Integer",
    "longValue": "java.lang.Long",
    "doubleValue": "java.lang.Double",
}


def _translate_index_of_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if (
        receiver_nodes
        and receiver_nodes[0].text in ctx.expression_aliases
        and java_expression_type(receiver_nodes[0], ctx) in {"String", "java.lang.String"}
        and len(arg_expressions) in {1, 2}
    ):
        return _checked_read(node, "_j2py_index_of", [receiver, *arg_expressions], ctx)
    return _translate_index_search(
        node, receiver, raw_receiver, receiver_nodes, arg_nodes, arg_expressions, ctx, last=False
    )


def _translate_last_index_of_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    return _translate_index_search(
        node, receiver, raw_receiver, receiver_nodes, arg_nodes, arg_expressions, ctx, last=True
    )


_TEXT_TYPES = {"String", "StringBuilder", "StringBuffer"}


def _translate_index_search(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    ctx: TranslationContext,
    *,
    last: bool,
) -> str | None:
    """Search text or a list for the first or last position of a value."""
    if (
        not receiver_nodes
        or len(arg_expressions) not in {1, 2}
        or raw_receiver.split(".")[-1][:1].isupper()
        or unwrap_parens(receiver_nodes[0]).type in {"this", "super"}
    ):
        return None
    owner = container_owner(receiver_nodes[0], ctx)
    py_type = infer_expression_py_type(receiver_nodes[0], ctx) if owner is None else None
    is_list = bool(py_type and is_list_like_type(py_type))
    if is_list or (owner is not None and not _is_text(owner, ctx)):
        if owner is not None and not _is_list(owner, ctx):
            return None
        if len(arg_expressions) == 2:
            ctx.diagnostics.record(
                node, supported=False, reason="list search from an index needs a Java adapter"
            )
            return f"__j2py_todo__({node.text!r})"
        target_type = java_expression_type(arg_nodes[0], ctx)
        if target_type in {None, "var"}:
            target_type = resolved_reference_type(arg_nodes[0], ctx)
        is_array = (target_type or "").endswith("[]") or (
            arg_nodes[0].type == "identifier" and arg_nodes[0].text in ctx.spread_param_names
        )
        options = (["last=True"] if last else []) + (["by_reference=True"] if is_array else [])
        operands = [receiver, *arg_expressions, *options]
        return _checked_read(node, "_j2py_list_index_of", operands, ctx)
    if owner is None and py_type != "str":
        ctx.diagnostics.warn(
            node, reason="unknown receiver type; verify that it is text and not a list"
        )
    is_builder = owner is not None and owner.rpartition(".")[2] != "String"
    target, *start = arg_expressions
    is_code_point = java_expression_type(arg_nodes[0], ctx) in _CODE_POINT_TYPES
    if is_code_point or is_builder or (last and (start or owner is not None)):
        helper = "_j2py_last_index_of" if last else "_j2py_index_of"
        return _checked_read(node, helper, [receiver, target, *start], ctx)
    return f"{receiver}.{'rfind' if last else 'find'}({', '.join([target, *start])})"


_CODE_POINT_TYPES = {"int", "short", "byte", "Integer", "Short", "Byte"}


def _is_text(owner: str, ctx: TranslationContext) -> bool:
    """Whether this is a JDK text class, rather than a project class of that name."""
    bindings = ctx.name_resolver.bindings
    return (
        owner.removeprefix("java.lang.") in _TEXT_TYPES
        and owner not in bindings.declared_classes
        and owner not in bindings.compilation_unit_types
    )


def _is_list(owner: str, ctx: TranslationContext) -> bool:
    """Whether this class becomes a plain list, rather than a project type of that name."""
    bindings = ctx.name_resolver.bindings
    return (
        ctx.cfg.collection_map.get(owner.rpartition(".")[2]) == "list"
        and owner not in bindings.declared_classes
        and owner not in bindings.compilation_unit_types
    )


# Locales whose casing matches Python's Unicode-default str.lower()/str.upper().
# Locale-sensitive locales (Turkish/Azeri dotless-i, Lithuanian) are not in this set.
_ASCII_EQUIVALENT_LOCALES = frozenset(
    {
        "Locale.ROOT",
        "Locale.ENGLISH",
        "Locale.US",
        "Locale.UK",
        "Locale.CANADA",
    }
)


def _translate_case_conversion_call(
    node: JavaNode,
    receiver: str,
    method: str,
    arg_nodes: list[JavaNode],
    ctx: TranslationContext,
) -> str | None:
    """Lower String.toLowerCase/toUpperCase, including the Locale overload.

    The no-arg and ``Locale`` overloads both map to Python ``str.lower()``/``upper()``,
    which implements Unicode default (locale-independent) casing. Java's ``Locale.ROOT``
    matches that exactly; a locale-sensitive locale may diverge, so flag it.
    """
    if not arg_nodes:
        return f"{receiver}.{method}()"
    # The only single-argument overload of String.toLowerCase/toUpperCase takes a Locale.
    if len(arg_nodes) == 1:
        if arg_nodes[0].text not in _ASCII_EQUIVALENT_LOCALES:
            java_method = "toLowerCase" if method == "lower" else "toUpperCase"
            ctx.diagnostics.warn(
                node,
                reason=(
                    f"String.{java_method}({arg_nodes[0].text}) lowered to str.{method}(); "
                    "locale-sensitive casing is not preserved"
                ),
            )
        return f"{receiver}.{method}()"
    return None


def _translate_to_lower_case_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    return _translate_case_conversion_call(node, receiver, "lower", arg_nodes, ctx)


def _translate_to_upper_case_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    return _translate_case_conversion_call(node, receiver, "upper", arg_nodes, ctx)


def _erased_comparable(target: JavaNode, java_type: str, ctx: TranslationContext) -> bool:
    """A Comparable parameter can hold either a Java string or a project instance."""
    raw = java_type.partition("<")[0].strip()
    if reference_type_name(raw, ctx) == "java.lang.Comparable":
        return True
    return is_type_parameter(target, raw)


def _translate_compare_to_call(
    node: JavaNode,
    receiver: str,
    raw_receiver: str,
    receiver_nodes: list[JavaNode],
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if len(arg_expressions) != 1 or not receiver_nodes:
        return None
    target = receiver_nodes[0]
    java_type = resolved_reference_type(target, ctx)
    if java_type in {"java.lang.String", "java.lang.Character"}:
        # A Java Character is exactly one UTF-16 code unit, including lone surrogates.
        return _checked_read(node, "_j2py_utf16_compare", [receiver, *arg_expressions], ctx)
    if java_type in {
        "java.lang.Byte",
        "java.lang.Short",
        "java.lang.Integer",
        "java.lang.Long",
        "java.lang.Float",
        "java.lang.Double",
        "java.lang.Boolean",
        "java.math.BigDecimal",
        "java.math.BigInteger",
    }:
        # Preserve the numeric comparison while evaluating computed operands once.
        return f"(lambda a, b: (a > b) - (a < b))({receiver}, {args})"
    unresolved = java_type in {None, "var"} and target.type not in {"this", "super"}
    if unresolved:
        ctx.diagnostics.record(node, supported=False, reason="unresolved compareTo receiver type")
    elif java_type and _erased_comparable(target, java_type, ctx):
        ctx.diagnostics.warn(
            node, reason="verify erased Comparable dispatch and numeric wrapper width"
        )
    else:
        # A project class may define any ordering. Use its translated method.
        return None
    operands = [receiver, *arg_expressions]
    if not ctx.cfg.snake_case_methods:
        operands.append("snake_case=False")
    return _checked_read(node, "_j2py_compare_to", operands, ctx)


def _translate_math_call(
    node: JavaNode,
    method_name: str,
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "abs" and len(args) == 1:
        return f"abs({args[0]})"
    if method_name == "max" and len(args) == 2:
        return f"max({args[0]}, {args[1]})"
    if method_name == "min" and len(args) == 2:
        return f"min({args[0]}, {args[1]})"
    if method_name == "pow" and len(args) == 2:
        return f"pow({args[0]}, {args[1]})"
    if method_name in {"sqrt", "floor", "ceil", "log"} and len(args) == 1:
        ctx.diagnostics.imports.need_math()
        return f"math.{method_name}({args[0]})"
    if method_name == "round" and len(args) == 1:
        ctx.diagnostics.imports.need_math()
        return f"math.floor({args[0]} + 0.5)"
    return None


def _translate_integer_call(
    method_name: str,
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "compare" and len(args) == 2:
        if all(arg.isidentifier() for arg in args):
            # A method invocation binds as one operand, including under unary minus.
            return f"(({args[0]} > {args[1]}) - ({args[0]} < {args[1]}))"
        # Keep each conditional grouped and evaluate each key only once.
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_integer_compare")
        return f"_j2py_integer_compare({args[0]}, {args[1]})"
    if method_name == "parseInt" and len(args) in {1, 2}:
        return f"int({', '.join(args)})"
    if method_name == "valueOf" and len(args) in {1, 2}:
        return f"int({', '.join(args)})"
    if method_name == "decode" and len(args) == 1:
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_decode_int")
        return f"_j2py_decode_int({args[0]})"
    return None


def _translate_collections_call(
    node: JavaNode,
    method_name: str,
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "sort" and len(args) == 1:
        return f"{args[0]}.sort()"
    if method_name == "reverse" and len(args) == 1:
        return f"{args[0]}.reverse()"
    if method_name == "unmodifiableList" and len(args) == 1:
        ctx.diagnostics.warn(
            node,
            reason=("Collections.unmodifiableList translated as original list; verify mutability"),
        )
        return args[0]
    return None


def _translate_arrays_call(method_name: str, args: list[str]) -> str | None:
    if method_name == "toString" and len(args) == 1:
        return f"_j2py_array_to_string({args[0]})"
    if method_name == "asList":
        return f"[{', '.join(args)}]"
    if method_name == "stream" and len(args) == 1:
        return f"iter({args[0]})"
    if method_name == "equals" and len(args) == 2:
        return f"{_compared(args[0])} == {_compared(args[1])}"
    if method_name == "copyOfRange" and len(args) == 3:
        return _translate_arrays_copy_of_range(args)
    if method_name == "copyOf" and len(args) == 2:
        return _translate_arrays_copy_of(args)
    if method_name == "hashCode" and len(args) == 1:
        return f"hash(tuple({args[0]}))"
    return None


def _translate_arrays_copy_of(args: list[str]) -> str:
    source, new_length = args
    source_expr = _slice_source_expression(source)
    use_source_walrus = "(" in source
    use_len_walrus = "(" in new_length
    arr_var = "_j2py_arr" if use_source_walrus else source_expr
    len_var = "_j2py_len" if use_len_walrus else new_length
    slice_expr = f"({arr_var} := {source_expr})" if use_source_walrus else arr_var
    len_expr = f"({len_var} := {new_length})" if use_len_walrus else len_var
    result = f"{slice_expr}[:{len_expr}] + [None] * ({len_var} - len({arr_var}))"
    return f"({result})" if (use_source_walrus or use_len_walrus) else result


def _translate_arrays_copy_of_range(args: list[str]) -> str:
    source, start, end = args
    start_expr = "" if start == "0" else start
    end_expr = "" if end == f"len({source})" else end
    source = _slice_source_expression(source)
    return f"{source}[{start_expr}:{end_expr}]"


def _slice_source_expression(source: str) -> str:
    try:
        parsed = ast.parse(source, mode="eval")
    except SyntaxError:
        return source
    if isinstance(parsed.body, _SIMPLE_SLICE_SOURCE_NODES):
        return source
    return f"({source})"


_SIMPLE_SLICE_SOURCE_NODES: tuple[type[ast.expr], ...] = (
    ast.Attribute,
    ast.Call,
    ast.Constant,
    ast.List,
    ast.Name,
    ast.Subscript,
    ast.Tuple,
)


def _translate_objects_call(
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
) -> str | None:
    if method_name == "requireNonNull" and arg_nodes:
        return args[0]
    if method_name == "equals" and len(args) == 2:
        return f"{_compared(args[0])} == {_compared(args[1])}"
    if method_name == "isNull" and len(args) == 1:
        return f"{args[0]} is None"
    if method_name == "nonNull" and len(args) == 1:
        return f"{args[0]} is not None"
    return None


def _translate_optional_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if method_name == "empty" and not args:
        ctx.diagnostics.imports.need_line("from j2py_runtime import Optional")
        return "Optional.empty()"
    if method_name in {"of", "ofNullable"} and len(args) == 1:
        ctx.diagnostics.imports.need_line("from j2py_runtime import Optional")
        py_method = "of_nullable" if method_name == "ofNullable" else "of"
        return f"Optional.{py_method}({args[0]})"
    return None


def _translate_preconditions_call(method_name: str, args: list[str]) -> str | None:
    if method_name == "checkNotNull" and args:
        return args[0]
    if method_name in {"checkElementIndex", "checkPositionIndex"} and len(args) >= 2:
        return args[0]
    if method_name == "checkPositionIndexes" and len(args) >= 3:
        return f"assert 0 <= {args[0]} <= {args[1]} <= {args[2]}"
    if method_name in {"checkState", "checkArgument"} and args:
        if len(args) == 1:
            return f"assert {args[0]}"
        message = translate_string_format(args[1:])
        return f"assert {args[0]}, {message}"
    return None


def _translate_collect_preconditions_static_call(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    del node, arg_nodes, ctx
    if method_name == "checkNonnegative" and args:
        return args[0]
    if method_name == "checkEntryNotNull" and len(args) >= 2:
        return f"assert {args[0]} is not None and {args[1]} is not None"
    if method_name == "checkRemove" and args:
        return f"assert {args[0]}"
    return None


_CHARACTER_CHAR_PREDICATES: dict[str, str] = {
    "isDigit": "isdigit",
    "isLetter": "isalpha",
    "isLetterOrDigit": "isalnum",
    "isLowerCase": "islower",
    "isUpperCase": "isupper",
    "isWhitespace": "isspace",
    "isTitleCase": "istitle",
}


_CHARACTER_CASE_CONVERSIONS: dict[str, str] = {
    "toLowerCase": "lower",
    "toUpperCase": "upper",
    "toTitleCase": "title",
}


def _translate_character_case_conversion(
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if len(args) != 1:
        return None
    conversion = _CHARACTER_CASE_CONVERSIONS.get(method_name)
    if conversion is None:
        return None
    arg = args[0]
    if _character_arg_is_code_point(arg_nodes, ctx):
        converted = f"chr({arg}).{conversion}()"
        if conversion == "title":
            converted = f"{converted}[0]"
        return f"ord({converted})"
    return f"{arg}.{conversion}()"


def _translate_character_char_predicate(
    node: JavaNode,
    method_name: str,
    arg_nodes: list[JavaNode],
    args: list[str],
    ctx: TranslationContext,
) -> str | None:
    if len(args) != 1:
        return None
    predicate = _CHARACTER_CHAR_PREDICATES.get(method_name)
    if predicate is None:
        return None
    arg = args[0]
    if _character_arg_is_code_point(arg_nodes, ctx):
        if method_name == "isTitleCase":
            return f"(chr({arg}).istitle() and not chr({arg}).isupper())"
        return f"chr({arg}).{predicate}()"
    simple_arg_nodes = {"identifier", "field_access", "character_literal", "string_literal"}
    if arg_nodes and arg_nodes[0].type not in simple_arg_nodes:
        ctx.diagnostics.warn(
            node,
            reason=(
                f"Character.{method_name} argument evaluated twice in Python "
                "translation; verify side effects"
            ),
        )
    return f"(len({arg}) == 1 and {arg}.{predicate}())"


def _character_arg_is_code_point(arg_nodes: list[JavaNode], ctx: TranslationContext) -> bool:
    if len(arg_nodes) != 1:
        return False
    java_type = java_expression_type(arg_nodes[0], ctx)
    if java_type is None or not is_integral_java_type(java_type):
        return False
    return java_type_simple_name(java_type) not in {"char", "Character"}


def _is_locale_argument(node: JavaNode) -> bool:
    parts = node.text.split(".")
    return any(part == "Locale" for part in parts[:-1]) or node.text == "Locale"


_STATIC_CALL_TRANSLATORS: dict[str, StaticCallTranslator] = {
    "Arrays": _translate_arrays_static_call,
    "Character": _translate_character_static_call,
    "CollectPreconditions": _translate_collect_preconditions_static_call,
    "Collections": _translate_collections_static_call,
    "Double": _translate_double_static_call,
    "EnumSet": _translate_enum_set_static_call,
    "Integer": _translate_integer_static_call,
    "Long": _translate_long_static_call,
    "Objects": _translate_objects_static_call,
    "Optional": _translate_optional_static_call,
    "Preconditions": _translate_preconditions_static_call,
    "String": _translate_string_static_call,
    "System": _translate_system_static_call,
}


_INSTANCE_CALL_TRANSLATORS: dict[str, InstanceCallTranslator] = {
    **dict.fromkeys(_UNBOXING_METHODS, _translate_unboxing_call),
    "charValue": _translate_char_value_call,
    "charAt": _simple_instance_translator("{receiver}[{args}]", arg_count=1),
    "codePointAt": _translate_code_point_at_call,
    "clone": _translate_clone_call,
    "compareTo": _translate_compare_to_call,
    "contains": _translate_contains_call,
    "endsWith": _simple_instance_translator("{receiver}.endswith({args})", require_args=True),
    "equals": _translate_equals_call,
    "equalsIgnoreCase": _simple_instance_translator(
        "{receiver}.lower() == ({args}).lower()",
        arg_count=1,
    ),
    "indexOf": _translate_index_of_call,
    "lastIndexOf": _translate_last_index_of_call,
    "isEmpty": _translate_is_empty_call,
    "length": _simple_instance_translator("len({receiver})", require_no_args=True),
    "size": _simple_instance_translator("len({receiver})", require_no_args=True),
    "startsWith": _simple_instance_translator(
        "{receiver}.startswith({args})",
        require_args=True,
    ),
    "test": _translate_predicate_test_call,
    "substring": _translate_substring_call,
    "toArray": _translate_to_array_call,
    "toCharArray": _simple_instance_translator("list({receiver})", require_no_args=True),
    "toLowerCase": _translate_to_lower_case_call,
    "toString": _simple_instance_translator("str({receiver})", require_no_args=True),
    "toUpperCase": _translate_to_upper_case_call,
    "trim": _simple_instance_translator("{receiver}.strip()", require_no_args=True),
}
