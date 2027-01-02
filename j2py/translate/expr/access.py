"""Identifier, access, array, class-literal, cast, and instanceof helpers."""

from __future__ import annotations

import ast
import builtins
from typing import TYPE_CHECKING

from j2py.config.default import JDK_EXCEPTION_MAP
from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_types import translate_type_annotation
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import PatternBinding, TranslationContext
from j2py.translate.expr.facade import _ordered_expressions, _save_before, translate_expression
from j2py.translate.java_types import (
    has_value_binding,
    is_type_parameter,
    java_expression_type,
    java_integral_width,
    java_type_of_value,
    java_type_simple_name,
    java_type_strip_one_array_dimension,
    reference_type_name,
)
from j2py.translate.member_resolution import (
    static_import_field_fallback,
    wildcard_static_import_binding,
)
from j2py.translate.name_resolution import (
    NameScope,
    enclosing_type_path,
    file_type_path,
    has_local_type_before,
    nested_type_path,
    scope_from_context,
)
from j2py.translate.node_utils import first_child_by_type, unwrap_parens
from j2py.translate.rules.naming import (
    _receiver_simple_name,
    translate_class_name,
    translate_field_name,
)
from j2py.translate.rules.types import java_default_value, translate_type

if TYPE_CHECKING:
    from j2py.analyze.symbols import ClassSymbol

_JDK_INTEGRAL_STATIC_FIELD_VALUES = {
    "Byte": {"SIZE": "8", "BYTES": "1", "MIN_VALUE": "-128", "MAX_VALUE": "127"},
    "Short": {"SIZE": "16", "BYTES": "2", "MIN_VALUE": "-2**15", "MAX_VALUE": "2**15 - 1"},
    "Integer": {"SIZE": "32", "BYTES": "4", "MIN_VALUE": "-2**31", "MAX_VALUE": "2**31 - 1"},
    "Long": {"SIZE": "64", "BYTES": "8", "MIN_VALUE": "-2**63", "MAX_VALUE": "2**63 - 1"},
    "Character": {"SIZE": "16", "BYTES": "2", "MIN_VALUE": "0", "MAX_VALUE": "0xFFFF"},
}


def _is_value_operand(node: JavaNode) -> bool:
    """Keep the null or capture check inside the branch that reads this operand."""
    parent = node.node.parent
    while parent is not None:
        if parent.type == "method_invocation":
            name = JavaNode(parent, node.source).child_by_field("name")
            if name is not None and name.text in {"compareTo", "getClass", "hashCode"}:
                return True
        elif parent.type not in {
            "argument_list",
            "array_access",
            "field_access",
            "binary_expression",
            "cast_expression",
            "parenthesized_expression",
            "ternary_expression",
        }:
            break
        parent = parent.parent
    return False


def _translate_identifier(node: JavaNode, ctx: TranslationContext) -> str:
    raw_name = node.text
    resolved = ctx.name_resolver.resolve_identifier(raw_name, scope_from_context(ctx))
    if (
        resolved.kind == "field"
        and not ctx.outer_self_alias
        and ctx.containing_class_name
        and _is_value_operand(node)
    ):
        field = ctx.name_resolver.bindings.lexical_field(ctx.containing_class_name, raw_name)
        if field:
            _, _, needs_outer = field
            if needs_outer:
                ctx.diagnostics.record(
                    node, supported=False, reason="value read needs an uncaptured outer instance"
                )
                return f"__j2py_todo__({raw_name!r})"
    if resolved.import_line:
        request_type_import(resolved.import_line, resolved.kind, ctx)
    if resolved.kind == "unknown" and ctx.wildcard_static_imports:
        for owner in ctx.wildcard_static_imports.values():
            binding = wildcard_static_import_binding(owner, raw_name, ctx, kind="field")
            if binding is not None:
                return static_import_field_fallback(binding, ctx.cfg)
    return resolved.python_name


def request_type_import(import_line: str, kind: str, ctx: TranslationContext) -> None:
    """Route a type import to module-level or body-local depending on context.

    Same-package sibling type references (kind ``"package_type"``) inside method
    bodies are emitted as function-local imports to break base↔derived circular
    import cycles (issue #325). All other imports remain at module level.
    """
    if ctx.in_method_body and kind == "package_type":
        ctx.body_local_imports.add(import_line)
    else:
        ctx.diagnostics.imports.need_line(import_line)


def runtime_class_name(
    node: JavaNode, class_name: str, ctx: TranslationContext, *, constructor: bool = False
) -> str | None:
    """Bind the Python type used in a constructor or an isinstance check.

    Keep ADR 0021's sibling constructor imports. A class literal removed
    by a getClass comparison must also retain its project binding wherever
    the type is still used. A project String is distinct from java.lang.String.
    """
    py_name = translate_class_name(class_name)
    bindings = ctx.name_resolver.bindings
    if has_local_type_before(node, class_name):
        return py_name
    if not constructor and (ctx.in_method or ctx.in_instance_method):
        # A method body reaches a nested class only through its enclosing classes.
        head, _, rest = class_name.partition(".")
        path = reference_type_name(head, ctx, scope=enclosing_type_path(node))
        path = f"{path}.{rest}" if path and rest else path
        if path and "." in path and path in bindings.declared_classes:
            return path
    if "." in class_name or py_name in bindings.compilation_unit_types:
        return py_name
    needs_binding = class_name in bindings.compared_class_literals or (
        class_name == "String" and reference_type_name(class_name, ctx) != "java.lang.String"
    )
    if needs_binding:
        owner = reference_type_name(class_name, ctx)
        if owner and owner in bindings.concrete_type_paths:
            return bindings.concrete_type_paths[owner]
        explicit = bindings.java_type_imports.get(class_name)
        if explicit:
            binding = bindings.imported_types.get(class_name)
            if binding is None:
                return py_name  # Suppressed import, e.g. a supplied adapter.
            if binding.source != "explicit_import":
                return binding.python_name
            if explicit.startswith(("java.", "javax.", "jdk.")):
                ctx.diagnostics.record(
                    node, supported=False, reason="runtime type needs a Java adapter"
                )
                return None
            if binding.import_line:
                try:
                    ast.parse(binding.import_line)
                except SyntaxError:
                    ctx.diagnostics.record(
                        node, supported=False, reason="runtime type needs import_map"
                    )
                    return None
                request_type_import(binding.import_line, "imported_type", ctx)
            return binding.python_name
    if constructor or needs_binding:
        resolved = ctx.name_resolver.resolve_identifier(class_name, scope_from_context(ctx))
        if resolved.import_line and resolved.kind == "package_type":
            request_type_import(resolved.import_line, resolved.kind, ctx)
    return py_name


def _translate_field_access(node: JavaNode, ctx: TranslationContext) -> str:
    children = node.named_children
    if len(children) < 2:
        ctx.diagnostics.record(node, supported=False, reason="malformed field access")
        return node.text

    if _is_qualified_this_access(node):
        if ctx.outer_self_alias is not None:
            return ctx.outer_self_alias
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="qualified outer this requires captured outer self",
        )
        return f"__j2py_todo__({node.text!r})"

    static_field = _translate_static_field_access(node, ctx)
    if static_field is not None:
        return static_field

    target = translate_expression(children[0], ctx)
    field_name = translate_field_name(
        children[-1].text,
        snake_case=ctx.cfg.snake_case_fields,
    )
    name = children[-1].text
    if all(part[:1].isupper() for part in (*children[0].text.split("."), name)) and (
        not name.isupper()
    ):
        field_name = translate_class_name(name)  # Maps.Entry is a class, not a field.
    if name == "length":
        owner = java_expression_type(children[0], ctx)
        if owner and java_type_strip_one_array_dimension(owner) is not None:
            return _checked_read(node, "_j2py_array_length", [target], ctx)
        return f"len({target})"
    return f"{target}.{field_name}"


def _is_qualified_this_access(node: JavaNode) -> bool:
    children = node.named_children
    return (
        node.type == "field_access"
        and len(children) == 2
        and children[0].type
        in {"identifier", "type_identifier", "scoped_identifier", "scoped_type_identifier"}
        and children[1].type == "this"
    )


def record_component_read(
    node: JavaNode, declaration: ClassSymbol, method: str, receiver: str, ctx: TranslationContext
) -> str | None:
    """Only implicit accessors survive as fields on a translated frozen dataclass."""
    if not any(f.name == method and not f.is_static for f in declaration.fields):
        return None
    if any(m.name == method and not m.param_types for m in declaration.methods):
        ctx.diagnostics.record(
            node, supported=False, reason="custom record accessor needs its body"
        )
        ctx.diagnostics.imports.need_todo_sentinel()
        return f"__j2py_todo__({node.text!r})"
    field = translate_field_name(method, snake_case=ctx.cfg.snake_case_fields)
    return f"{receiver}.{field}"


def implicit_exception_type(node: JavaNode, name: str, ctx: TranslationContext) -> str:
    """Resolve an implicit JDK exception independently of shadowing imports."""
    qualified = f"java.lang.{name}"
    _, mapped = ctx.name_resolver.exception_binding(qualified, ctx.cfg)
    if mapped:
        error = getattr(builtins, mapped, None)
        if isinstance(error, type) and issubclass(error, Exception):
            return mapped
        ctx.diagnostics.warn(node, reason=f"implicit {name} needs a built-in exception")
    return JDK_EXCEPTION_MAP[qualified]


def _runtime_helper_name(helper: str, ctx: TranslationContext) -> str:
    """Import a helper under a name that Java arguments and locals cannot hide."""
    bound = {
        translate_field_name(name, snake_case=ctx.cfg.snake_case_fields)
        for name in ctx.param_names | ctx.local_names
    }
    bound.update(ctx.expression_aliases.values())
    alias = helper
    while alias in bound:
        alias += "_"
    suffix = f" as {alias}" if alias != helper else ""
    ctx.diagnostics.imports.need_line(f"from j2py_runtime import {helper}{suffix}")
    return alias


def _checked_read(node: JavaNode, helper: str, args: list[str], ctx: TranslationContext) -> str:
    alias = _runtime_helper_name(helper, ctx)
    mapped = implicit_exception_type(node, "NullPointerException", ctx)
    if mapped != "AttributeError":
        args = [*args, f"null_error={mapped}"]
    return f"{alias}({', '.join(args)})"


def _unbox_argument(
    node: JavaNode,
    value: str,
    java_type: str | None,
    ctx: TranslationContext,
    *,
    promote_char: bool = True,
) -> str:
    """Check for null before widening a Java character to a numeric argument."""
    unboxed = _checked_read(node, "_j2py_unbox", [value], ctx)
    if promote_char and java_type in {"Character", "java.lang.Character"}:
        return f"ord({unboxed})"
    return unboxed


def _widen_integral(value: str, target: str, ctx: TranslationContext) -> str:
    """Java widens an integer directly to the selected floating-point width."""
    if target == "float":
        # Converting a long through Python float first can round twice.
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_int_to_float")
        return f"_j2py_int_to_float({value})"
    return f"float({value})"


def _checked_index(index: str, ctx: TranslationContext) -> str:
    if index.isdecimal():
        return index
    ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_index")
    return f"_j2py_index({index})"


def _translate_array_access(node: JavaNode, ctx: TranslationContext) -> str:
    children = node.named_children
    if len(children) != 2:
        ctx.diagnostics.record(node, supported=False, reason="malformed array access")
        return f"__j2py_todo__({node.text!r})"
    array_expr = translate_expression(children[0], ctx)
    before_index = len(ctx.hoisted_pre_stmts)
    index_inner = unwrap_parens(children[1])
    index_type = java_expression_type(index_inner, ctx)
    if index_inner.type in {"assignment_expression", "update_expression"}:
        if index_inner.type == "update_expression":
            from j2py.translate.expr.assignments import _desugar_postfix_update_array_access

            indexed_value = _desugar_postfix_update_array_access(
                array_expr,
                index_inner,
                ctx,
                use_ord_index=(
                    index_type is not None
                    and java_type_simple_name(index_type) in {"char", "Character"}
                ),
            )
            if indexed_value is not None:
                return indexed_value
        from j2py.translate.expr.ops import _desugar_embedded_assign

        index_expr = _desugar_embedded_assign(index_inner, ctx)
    else:
        index_expr = translate_expression(children[1], ctx)
    if (
        index_type is not None
        and java_type_simple_name(index_type) in {"char", "Character"}
        and not index_expr.startswith("ord(")
    ):
        index_expr = f"ord({index_expr})"
    if len(ctx.hoisted_pre_stmts) > before_index:
        # An index such as ++i must not change the array selected by source(i).
        array_expr = _save_before(array_expr, ctx, before_index, name="arr")
    return _checked_read(node, "_j2py_array_get", [array_expr, index_expr], ctx)


def _translate_array_initializer(node: JavaNode, ctx: TranslationContext) -> str:
    items = (child for child in node.named_children if not is_comment(child))
    values = _ordered_expressions(items, ctx)
    return f"[{', '.join(values)}]"


def _translate_array_creation(node: JavaNode, ctx: TranslationContext) -> str:
    initializer = first_child_by_type(node, "array_initializer")
    if initializer is not None:
        return translate_expression(initializer, ctx)
    dimension_nodes = [
        child for child in node.named_children if child.type in {"dimensions", "dimensions_expr"}
    ]
    sized_dimensions: list[JavaNode] = []
    has_unsized_dimension = False
    for dimension in dimension_nodes:
        if dimension.type == "dimensions_expr":
            if has_unsized_dimension:
                ctx.diagnostics.record(
                    node,
                    supported=False,
                    reason=(
                        "array creation with interleaved unsized dimensions requires "
                        "allocation handling"
                    ),
                )
                return f"__j2py_todo__({node.text!r})"
            sized_dimensions.append(dimension)
        else:
            has_unsized_dimension = True
    if has_unsized_dimension and not sized_dimensions:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="array creation with unsized dimensions requires allocation handling",
        )
        return f"__j2py_todo__({node.text!r})"
    if sized_dimensions and all(dimension.named_children for dimension in sized_dimensions):
        type_node = _array_creation_type_node(node)
        default = (
            "None"
            if has_unsized_dimension
            else java_default_value(type_node.text if type_node is not None else "Object")
        )
        sizes = _ordered_expressions((dim.named_children[0] for dim in sized_dimensions), ctx)
        return _sized_array_allocation(default, sizes)
    ctx.diagnostics.record(
        node,
        supported=False,
        reason="array creation without initializer requires size handling",
    )
    return f"__j2py_todo__({node.text!r})"


def _array_creation_type_node(node: JavaNode) -> JavaNode | None:
    return next(
        (
            child
            for child in node.named_children
            if child.type not in {"array_initializer", "dimensions", "dimensions_expr"}
        ),
        None,
    )


def _sized_array_allocation(default: str, sizes: list[str]) -> str:
    allocation = f"[{default}] * {_array_repeat_count(sizes[-1])}"
    for size in reversed(sizes[:-1]):
        allocation = f"[{allocation} for _ in range({size})]"
    return allocation


def _array_repeat_count(size: str) -> str:
    stripped = size.strip()
    try:
        expression = ast.parse(stripped, mode="eval").body
    except SyntaxError:
        return f"({stripped})"
    if isinstance(expression, (ast.Name, ast.Constant, ast.Attribute, ast.Call, ast.Subscript)):
        return stripped
    return f"({stripped})"


def _translate_class_literal(node: JavaNode, ctx: TranslationContext) -> str:
    children = node.named_children
    if not children:
        ctx.diagnostics.record(node, supported=False, reason="malformed class literal")
        return f"__j2py_todo__({node.text!r})"
    type_node = children[0]
    if type_node.type == "type_identifier":
        # ``type_identifier`` nodes otherwise translate to a bare class name with no
        # name resolution, so a nested type's class literal (``Color.class`` inside
        # ``Outer``) emits an unqualified ``Color`` that is undefined at runtime.
        # Resolve it the way nested-type identifier references are resolved, but only
        # adopt the qualified path for file-declared nested/containing types so that
        # plain (``String.class``) and imported-type literals keep their behaviour.
        resolved = ctx.name_resolver.resolve_identifier(type_node.text, scope_from_context(ctx))
        if resolved.kind in {"file_type", "containing_type", "nested_type"}:
            return resolved.python_name
        if resolved.import_line:
            request_type_import(resolved.import_line, resolved.kind, ctx)
            return resolved.python_name
    return translate_expression(type_node, ctx)


def concrete_class_literal_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Return the Python class for a literal of a class declared in this file, if any."""
    raw = node.named_children[0].text if node.named_children else ""
    name = ".".join(translate_class_name(part.strip()) for part in raw.split("."))
    path = ctx.name_resolver.bindings.concrete_type_paths.get(name)
    if path is None or "." in path:
        return path
    return _translate_class_literal(node, ctx)


def _translate_static_field_access(node: JavaNode, ctx: TranslationContext) -> str | None:
    children = node.named_children
    if len(children) < 2:
        return None
    receiver = _receiver_simple_name(children[0].text)
    field = children[-1].text
    if is_boolean_constant(node, ctx):
        return "True" if field == "TRUE" else "False"
    jdk_integral_constant = _jdk_integral_static_field_value(receiver, field)
    if jdk_integral_constant is not None:
        return jdk_integral_constant
    if receiver == "Math" and field == "PI":
        ctx.diagnostics.imports.need_math()
        return "math.pi"
    if receiver == "Math" and field == "E":
        ctx.diagnostics.imports.need_math()
        return "math.e"
    qualified_owner = nested_type_path(node, children[0].text, ctx.name_resolver.bindings)
    if qualified_owner is not None and ctx.in_method:
        py_field = translate_field_name(field, snake_case=ctx.cfg.snake_case_fields)
        return f"{qualified_owner}.{py_field}"
    return None


def is_boolean_constant(node: JavaNode | None, ctx: TranslationContext) -> bool:
    """Is this Boolean.TRUE or Boolean.FALSE of java.lang.Boolean?"""
    if node is None:
        return False
    node = unwrap_parens(node)
    children = node.named_children
    return (
        node.type == "field_access"
        and len(children) == 2
        and children[1].text in {"TRUE", "FALSE"}
        and not has_value_binding(children[0], ctx)
        and reference_type_name(children[0].text, ctx) == "java.lang.Boolean"
        and not is_type_parameter(children[0], children[0].text)
    )


def _jdk_integral_static_field_value(receiver: str, field: str) -> str | None:
    values = _JDK_INTEGRAL_STATIC_FIELD_VALUES.get(receiver)
    return values.get(field) if values is not None else None


def _remember_cast_comment(type_node: JavaNode, ctx: TranslationContext) -> None:
    if not ctx.cfg.emit_line_comments:
        return
    comment = f"cast: ({type_node.text})"
    if _is_numeric_narrowing_cast(type_node):
        comment = f"{comment} - numeric narrowing"
    ctx.pending_expression_comments.append(comment)


def _is_numeric_narrowing_cast(type_node: JavaNode) -> bool:
    return type_node.type in {"integral_type", "floating_point_type"} and type_node.text in {
        "byte",
        "short",
        "int",
        "float",
        "char",
    }


def _translate_cast_expression(node: JavaNode, ctx: TranslationContext) -> str:
    children = node.named_children
    if len(children) < 2:
        ctx.diagnostics.record(node, supported=False, reason="malformed cast expression")
        return f"__j2py_todo__({node.text!r})"

    type_node = children[0]
    value_node = children[-1]
    value_expr = translate_expression(value_node, ctx)
    _remember_cast_comment(type_node, ctx)

    if type_node.type == "floating_point_type":
        ctx.diagnostics.record(node, supported=True, reason="translated numeric cast")
        if ctx.expression_aliases and java_integral_width(value_node, ctx):
            source = java_expression_type(value_node, ctx)
            value_expr = _unbox_argument(node, value_expr, source, ctx)
            if source == "char":
                value_expr = f"ord({value_expr})"
            return _widen_integral(value_expr, type_node.text, ctx)
        if ctx.expression_aliases and type_node.text == "float":
            source = java_expression_type(value_node, ctx)
            value_expr = _unbox_argument(node, value_expr, source, ctx)
            ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_float32")
            return f"_j2py_float32({value_expr})"
        src = java_type_of_value(value_node, ctx)
        if src in {"char", "Character"}:
            return f"float(ord({value_expr}))"
        return f"float({value_expr})"

    if type_node.type == "integral_type":
        ctx.diagnostics.record(node, supported=True, reason="translated numeric cast")
        type_text = type_node.text
        src = java_type_of_value(value_node, ctx)
        is_char_src = src in {"char", "Character"}
        base = f"ord({value_expr})" if is_char_src else f"int({value_expr})"
        if type_text == "char":
            return value_expr if is_char_src else f"chr({base} & 0xFFFF)"
        if type_text == "byte":
            return f"(({base} & 0xFF) ^ 0x80) - 0x80"
        if type_text == "short":
            return f"(({base} & 0xFFFF) ^ 0x8000) - 0x8000"
        if type_text == "int":
            width = java_integral_width(value_node, ctx)
            if width == 64:
                ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_signed")
                return f"_j2py_signed({base}, 32)"
            if width is None:
                ctx.diagnostics.warn(
                    node, reason="verify int narrowing from floating or unresolved input"
                )
        return base

    py_type = translate_type_annotation(type_node.text, ctx)
    cast_target = _runtime_safe_cast_target(type_node, py_type, ctx)
    ctx.diagnostics.imports.need_typing("cast")
    ctx.diagnostics.imports.need_type_annotation(py_type)
    ctx.diagnostics.record(node, supported=True, reason="translated reference cast to typing.cast")
    ctx.diagnostics.warn(
        node,
        reason="Java reference cast translated to typing.cast; verify runtime type",
    )
    return f"cast({cast_target}, {value_expr})"


def _runtime_safe_cast_target(type_node: JavaNode, py_type: str, ctx: TranslationContext) -> str:
    if "[" not in py_type:
        path = None
        if type_node.type in {"type_identifier", "scoped_type_identifier"}:
            path = file_type_path(type_node, type_node.text, ctx.name_resolver.bindings)
        return path or py_type
    if py_type.startswith("object["):
        # A generic interface such as Comparable<T> can erase to the unsubscriptable object.
        return "object"
    scope = NameScope(
        containing_class_name=ctx.containing_class_name,
        nested_class_names=ctx.nested_class_names,
        snake_case_fields=ctx.cfg.snake_case_fields,
    )
    translated_type_kinds = {
        "containing_type",
        "nested_type",
        "package_type",
        "compilation_unit_type",
    }
    for candidate in type_node.walk():
        if candidate.type not in {"type_identifier", "scoped_type_identifier"}:
            continue
        raw_name = candidate.text.rsplit(".", 1)[-1]
        py_name = translate_class_name(raw_name)
        if py_name not in py_type:
            continue
        resolved = ctx.name_resolver.resolve_identifier(raw_name, scope)
        if resolved.kind in translated_type_kinds:
            return repr(py_type)
    return py_type


def _translate_instanceof_expression(node: JavaNode, ctx: TranslationContext) -> str:
    children = node.named_children
    if len(children) < 2:
        ctx.diagnostics.record(node, supported=False, reason="malformed instanceof expression")
        return f"__j2py_todo__({node.text!r})"

    expression_node = children[0]
    type_node = children[1]
    expression = translate_expression(expression_node, ctx)
    runtime_type = _runtime_type_expression(type_node, ctx)
    if runtime_type is None:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason=f"unsupported instanceof type {type_node.text}",
        )
        return f"__j2py_todo__({node.text!r})"

    if len(children) >= 3 and children[2].type == "identifier":
        raw_name = children[2].text
        py_name = translate_field_name(raw_name, snake_case=ctx.cfg.snake_case_fields)
        ctx.pattern_bindings.append(
            PatternBinding(
                raw_name=raw_name,
                py_name=py_name,
                py_type=translate_type(type_node.text, ctx.cfg),
                source=expression,
            ),
        )

    ctx.diagnostics.record(node, supported=True, reason="translated instanceof expression")
    return f"isinstance({expression}, {runtime_type})"


def _runtime_type_expression(type_node: JavaNode, ctx: TranslationContext) -> str | None:
    raw_type = type_node.text.strip()
    raw_type = raw_type.split("<", 1)[0]
    while raw_type.endswith("[]"):
        raw_type = raw_type[:-2]

    if raw_type in {"String", "java.lang.String"}:
        owner = reference_type_name(raw_type, ctx)
        if owner == "java.lang.String":
            string_type = ctx.cfg.type_map.get(raw_type) or ctx.cfg.type_map.get("String", "str")
            return string_type.split("[", 1)[0]
        return runtime_class_name(type_node, raw_type, ctx)
    mapped = ctx.cfg.collection_map.get(raw_type) or ctx.cfg.type_map.get(raw_type)
    if mapped is not None:
        return mapped.split("[", 1)[0]
    if raw_type in {"byte", "short", "int", "long"}:
        return "int"
    if raw_type in {"float", "double"}:
        return "float"
    if raw_type == "boolean":
        return "bool"
    if not raw_type:
        return None
    return runtime_class_name(type_node, raw_type, ctx)
