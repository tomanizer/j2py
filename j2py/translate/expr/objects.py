"""Object-creation and anonymous-class expression helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_types import bind_annotation_type_names
from j2py.translate.classes.members import (
    equality_dunder_wrappers,
    references_enclosing_instance_fields,
    uses_qualified_this,
)
from j2py.translate.classes.model import FieldInfo, ParameterInfo
from j2py.translate.comments import is_comment, translate_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.access import (
    _checked_read,
    _unbox_argument,
    implicit_exception_type,
    runtime_class_name,
)
from j2py.translate.expr.facade import _ordered_expressions, translate_expression
from j2py.translate.expr.types import infer_expression_py_type
from j2py.translate.java_types import (
    java_expression_type,
    java_type_simple_name,
    reference_type_name,
    resolved_reference_type,
)
from j2py.translate.name_resolution import (
    enclosing_type_path,
    file_type_path,
    has_local_type_before,
)
from j2py.translate.node_utils import first_child_by_type, reindent_helper_lines, unwrap_parens
from j2py.translate.rules.naming import translate_class_name, translate_method_name
from j2py.translate.rules.types import java_default_value


@dataclass(frozen=True)
class _AnonymousOuterSelfPlan:
    alias: str | None
    bind_alias: bool


@dataclass
class _AnonymousMembers:
    instance_fields: list[FieldInfo]
    static_fields: list[FieldInfo]
    init_members: list[FieldInfo | JavaNode]
    methods: list[JavaNode]


@dataclass(frozen=True)
class _AnonymousFieldScope:
    instance_field_names: set[str]
    instance_field_types: dict[str, str]
    instance_field_java_types: dict[str, str]
    enclosing_field_names: set[str]
    enclosing_field_types: dict[str, str]
    enclosing_field_java_types: dict[str, str]


@dataclass(frozen=True)
class _AnonymousMethodHeader:
    params: list[ParameterInfo]
    is_static: bool
    lines: list[str]


@dataclass(frozen=True)
class _AnonymousMethodContextSnapshot:
    param_names: set[str]
    local_names: set[str]
    spread_param_names: set[str]
    variable_types: dict[str, str]
    variable_java_types: dict[str, str]
    class_fields: set[str]
    class_field_types: dict[str, str]
    class_field_java_types: dict[str, str]
    enclosing_class_fields: set[str]
    enclosing_class_field_types: dict[str, str]
    enclosing_class_field_java_types: dict[str, str]
    in_instance_method: bool
    in_method: bool
    allow_local_helpers: bool
    outer_self_alias: str | None
    map_like_receiver_names: set[str]


def _translate_object_creation(node: JavaNode, ctx: TranslationContext) -> str:
    type_node = node.child_by_field("type")
    arg_nodes = _constructor_arg_nodes(first_child_by_type(node, "argument_list"))
    body_node = first_child_by_type(node, "class_body")
    arguments = _ordered_expressions(arg_nodes, ctx)
    raw_type = type_node.text if type_node is not None else "object"
    base_type = raw_type.split("<", 1)[0]

    if body_node is not None:
        return _translate_anonymous_class(node, body_node, base_type, ", ".join(arguments), ctx)

    return _translate_regular_object_creation(node, base_type, arguments, arg_nodes, ctx)


def _translate_regular_object_creation(
    node: JavaNode,
    base_type: str,
    arguments: list[str],
    arg_nodes: list[JavaNode],
    ctx: TranslationContext,
) -> str:
    args = ", ".join(arguments)
    py_base_type = translate_class_name(base_type)
    local_inner = _translate_local_inner_constructor(node, py_base_type, args, ctx)
    if local_inner is not None:
        return local_inner
    nested = (
        None
        if has_local_type_before(node, base_type)
        else _translate_nested_constructor(node, base_type, py_base_type, args, ctx)
    )
    if nested is not None:
        return nested

    runtime_type = runtime_class_name(node, base_type, ctx, constructor=True)
    if runtime_type is None:
        return f"__j2py_todo__({node.text!r})"

    # Bare java.lang.Object → Python object(). This is the canonical dedicated-lock
    # idiom (`private final Object lock = new Object();`); `Object` has no Python
    # name, so the fallback would emit an undefined `Object()` and raise NameError.
    if base_type in {"Object", "java.lang.Object"} and not args:
        return "object()"

    if (
        base_type in {"String", "java.lang.String"}
        and reference_type_name(base_type, ctx) == "java.lang.String"
    ):
        return _translate_string_constructor(arg_nodes, arguments, ctx)

    if base_type in {"StringBuilder", "java.lang.StringBuilder"}:
        # A Java char selects the int capacity overload. It has the same
        # Python representation as a one-character String after translation.
        operands = list(arguments)
        if len(arg_nodes) == 1:
            argument = unwrap_parens(arg_nodes[0])
            source = resolved_reference_type(argument, ctx)
            if source == "char":
                operands[0] = f"ord({args})"
            elif source == "java.lang.Character":
                operands[0] = _unbox_argument(node, args, source, ctx)
            elif (
                source in {None, "var"}
                and argument.type not in {"null_literal", "binary_expression"}
                and infer_expression_py_type(argument, ctx) != "int"
            ):
                ctx.diagnostics.record(
                    argument,
                    supported=False,
                    reason="unresolved StringBuilder capacity or initial text",
                )
            size_error = implicit_exception_type(node, "NegativeArraySizeException", ctx)
            if size_error != "ValueError":
                operands.append(f"size_error={size_error}")
        return _checked_read(node, "StringBuilder", operands, ctx)

    collection_constructor = _translate_collection_constructor(
        node, base_type, arg_nodes, arguments, ctx
    )
    if collection_constructor is not None:
        return collection_constructor

    return f"{runtime_type}({args})"


def _translate_local_inner_constructor(
    node: JavaNode,
    py_base_type: str,
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if py_base_type not in ctx.local_class_names_requiring_outer:
        return None
    if ctx.in_instance_method:
        constructor_args = f"self, {args}" if args else "self"
        return f"{py_base_type}({constructor_args})"
    ctx.diagnostics.record(
        node,
        supported=False,
        reason="qualified outer this in static context requires manual capture",
    )
    return f"__j2py_todo__({node.text!r})"


def _translate_nested_constructor(
    node: JavaNode,
    base_type: str,
    py_base_type: str,
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if not ctx.containing_class_name:
        return None
    direct = py_base_type in ctx.nested_class_names
    if direct and ctx.in_instance_method and py_base_type in ctx.inner_class_names_requiring_outer:
        constructor_args = f"self, {args}" if args else "self"
        return f"self.{py_base_type}({constructor_args})"
    # Once a body runs, a nested class is reachable only through its enclosing classes,
    # also from a sibling nested class. A nested name hides a top-level class in scope.
    if ctx.in_method or ctx.in_instance_method:
        path = reference_type_name(base_type, ctx, scope=enclosing_type_path(node))
        if path and "." in path and path in ctx.name_resolver.bindings.declared_classes:
            return f"{path}({args})"
    return f"{ctx.containing_class_name}.{py_base_type}({args})" if direct else None


def _constructor_arg_nodes(args_node: JavaNode | None) -> list[JavaNode]:
    return (
        [child for child in args_node.named_children if not is_comment(child)]
        if args_node is not None
        else []
    )


def _translate_string_constructor(
    arg_nodes: list[JavaNode], arguments: list[str], ctx: TranslationContext
) -> str:
    if len(arg_nodes) == 1:
        value = arguments[0]
        if _is_char_array_expression(arg_nodes[0], ctx):
            return f'"".join({value})'
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_string_from_value")
        return f"_j2py_string_from_value({value})"
    if len(arg_nodes) == 2:
        value, charset = arguments
        ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_string_from_value")
        return f"_j2py_string_from_value({value}, {charset})"
    if len(arg_nodes) == 3:
        return _translate_string_slice_constructor(arg_nodes, arguments, ctx)
    return "str()"


def _translate_string_slice_constructor(
    arg_nodes: list[JavaNode], arguments: list[str], ctx: TranslationContext
) -> str:
    value, offset, count = arguments
    start = offset
    if not (offset.isidentifier() or offset.isdecimal()):
        from j2py.translate.expr.assignments import _next_temp_id

        # The Java offset runs once. A Python slice needs it in both bounds.
        offset = f"_j2py_offset_{_next_temp_id(ctx)}"
        start = f"({offset} := {start})"
    window = f"{value}[{start}:{offset} + {count}]"
    element_kind = _array_element_kind(arg_nodes[0], ctx)
    if element_kind == "char":
        return f'"".join({window})'
    if element_kind == "int":
        return f'"".join([chr(_cp) for _cp in {window}])'
    ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_string_from_value")
    return f"_j2py_string_from_value({window})"


_COLLECTION_LITERALS = {
    "ArrayList": "[]",
    "LinkedList": "[]",
    "Vector": "[]",
    "HashMap": "{}",
    "LinkedHashMap": "{}",
    "TreeMap": "{}",
    "Hashtable": "{}",
    "HashSet": "set()",
    "LinkedHashSet": "set()",
    "TreeSet": "set()",
}
_COLLECTION_COPY_CONSTRUCTORS = {
    "ArrayList": "list",
    "LinkedList": "list",
    "Vector": "list",
    "HashMap": "dict",
    "LinkedHashMap": "dict",
    "TreeMap": "dict",
    "Hashtable": "dict",
    "HashSet": "set",
    "LinkedHashSet": "set",
    "TreeSet": "set",
}


def _translate_collection_constructor(
    node: JavaNode,
    base_type: str,
    arg_nodes: list[JavaNode],
    arguments: list[str],
    ctx: TranslationContext,
) -> str | None:
    if base_type not in _COLLECTION_LITERALS:
        return None
    literal = _COLLECTION_LITERALS[base_type]
    if not arg_nodes:
        return literal
    if _is_collection_allocation_hint_constructor(base_type, arg_nodes, ctx):
        _warn_collection_allocation_hints_ignored(base_type, arg_nodes, ctx)
        return literal
    if len(arg_nodes) == 1:
        return f"{_COLLECTION_COPY_CONSTRUCTORS[base_type]}({arguments[0]})"
    ctx.diagnostics.record(
        node,
        supported=False,
        reason="non-empty collection constructor requires LLM completion",
    )
    return f"__j2py_todo__({node.text!r})"


def _is_collection_allocation_hint_constructor(
    base_type: str,
    arg_nodes: list[JavaNode],
    ctx: TranslationContext,
) -> bool:
    """Return True for Java collection constructors whose args are allocation hints."""
    arity = len(arg_nodes)
    if arity == 1:
        return base_type in _CAPACITY_HINT_COLLECTIONS and _is_integral_arg(arg_nodes[0], ctx)
    if arity == 2:
        return (
            base_type in _CAPACITY_LOAD_FACTOR_COLLECTIONS
            and _is_integral_arg(arg_nodes[0], ctx)
            and _is_floating_arg(arg_nodes[1], ctx)
        )
    if arity == 3:
        return (
            base_type == "LinkedHashMap"
            and _is_integral_arg(arg_nodes[0], ctx)
            and _is_floating_arg(arg_nodes[1], ctx)
            and _is_boolean_arg(arg_nodes[2], ctx)
        )
    return False


_CAPACITY_HINT_COLLECTIONS = frozenset(
    {
        "ArrayList",
        "HashMap",
        "HashSet",
        "Hashtable",
        "LinkedHashMap",
        "LinkedHashSet",
    },
)
_CAPACITY_LOAD_FACTOR_COLLECTIONS = frozenset(
    {
        "HashMap",
        "HashSet",
        "Hashtable",
        "LinkedHashMap",
        "LinkedHashSet",
        "Vector",
    },
)
_INTEGRAL_SIMPLE_TYPES = frozenset(
    {"byte", "short", "int", "long", "Byte", "Short", "Integer", "Long"}
)
_FLOATING_SIMPLE_TYPES = frozenset({"float", "double", "Float", "Double"})


def _is_integral_arg(node: JavaNode, ctx: TranslationContext) -> bool:
    node = unwrap_parens(node)
    java_type = java_expression_type(node, ctx)
    if java_type:
        return java_type_simple_name(java_type) in _INTEGRAL_SIMPLE_TYPES
    return infer_expression_py_type(node, ctx) == "int"


def _is_floating_arg(node: JavaNode, ctx: TranslationContext) -> bool:
    node = unwrap_parens(node)
    java_type = java_expression_type(node, ctx)
    if java_type:
        return java_type_simple_name(java_type) in _FLOATING_SIMPLE_TYPES
    return infer_expression_py_type(node, ctx) == "float"


def _is_boolean_arg(node: JavaNode, ctx: TranslationContext) -> bool:
    node = unwrap_parens(node)
    java_type = java_expression_type(node, ctx)
    if java_type:
        return java_type_simple_name(java_type) in {"boolean", "Boolean"}
    return infer_expression_py_type(node, ctx) == "bool"


def _warn_collection_allocation_hints_ignored(
    base_type: str,
    arg_nodes: list[JavaNode],
    ctx: TranslationContext,
) -> None:
    ctx.diagnostics.warn(
        arg_nodes[0],
        reason=f"{base_type} allocation-size constructor lowered to empty Python collection",
        category="collection_constructor_allocation_hint",
    )
    access_order_node = unwrap_parens(arg_nodes[2]) if len(arg_nodes) == 3 else None
    if (
        base_type == "LinkedHashMap"
        and access_order_node is not None
        and access_order_node.type != "false"
    ):
        ctx.diagnostics.warn(
            arg_nodes[2],
            reason="LinkedHashMap access-order constructor lowered to dict; verify iteration order",
            category="collection_constructor_order_hint",
        )


def _is_char_array_expression(node: JavaNode, ctx: TranslationContext) -> bool:
    node = unwrap_parens(node)
    java_type = java_expression_type(node, ctx)
    if java_type is not None:
        return _is_char_array_type(java_type)
    if node.type == "method_invocation":
        name_node = node.child_by_field("name")
        if name_node is not None:
            return _return_type_includes_char_array(
                ctx.class_method_return_types.get(name_node.text)
            )
    if node.type == "array_creation_expression":
        type_node = node.child_by_field("type")
        if type_node is None:
            return False
        return type_node.text == "char" and any(
            child.type in {"dimensions", "dimensions_expr"} for child in node.named_children
        )
    return False


def _array_element_simple_name(java_type: str) -> str | None:
    """Return the unqualified element type of a Java array type, else ``None``.

    ``"int[]"`` → ``"int"``, ``"char @NonNull []"`` → ``"char"``,
    ``"java.lang.String[]"`` → ``"String"``. Non-array types return ``None``.
    """
    stripped = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", java_type).strip()
    if not stripped.endswith("[]"):
        return None
    return stripped[:-2].strip().rsplit(".", 1)[-1]


def _is_char_array_type(java_type: str) -> bool:
    return _array_element_simple_name(java_type) == "char"


def _array_element_kind(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Return the unqualified array element type for ``node``, else ``None``.

    Mirrors ``_is_char_array_expression`` but reports the element type so the
    multi-arg ``new String(...)`` lowering can distinguish ``char[]``, ``int[]``
    (code points), and ``byte[]`` source arrays.
    """
    node = unwrap_parens(node)
    java_type = java_expression_type(node, ctx)
    if java_type is not None:
        element = _array_element_simple_name(java_type)
        if element is not None:
            return element
    if node.type == "array_creation_expression":
        type_node = node.child_by_field("type")
        if type_node is not None and any(
            child.type in {"dimensions", "dimensions_expr"} for child in node.named_children
        ):
            return type_node.text
    return None


def _return_type_includes_char_array(return_type: str | None) -> bool:
    if return_type is None:
        return False
    return any(part.strip() == "list[str]" for part in return_type.split("|"))


def _translate_anonymous_class(
    node: JavaNode,
    body_node: JavaNode,
    base_type: str,
    args: str,
    ctx: TranslationContext,
) -> str:
    if not ctx.allow_local_helpers:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="anonymous class requires local helper scope",
        )
        return f"__j2py_todo__({node.text!r})"

    helper_id = len(ctx.pending_local_helpers) + 1
    helper_name = f"_J2pyAnonymous{helper_id}"
    base_name = translate_class_name(base_type)
    bound_base_name = file_type_path(
        node, base_type, ctx.name_resolver.bindings
    ) or bind_annotation_type_names(base_name, ctx)
    base_clause = "" if bound_base_name in {"Comparator", "Object"} else f"({bound_base_name})"
    declared_base = ctx.name_resolver.bindings.declared_classes.get(bound_base_name)
    if (
        ctx.in_instance_method
        and base_name in ctx.nested_class_names
        and base_name in ctx.inner_class_names_requiring_outer
    ):
        args = f"self, {args}" if args else "self"
    # An interface has no constructor to call. An unknown base type can be a class.
    super_args: str | None = "*_super_args" if args else ""
    if not base_clause or (declared_base is not None and declared_base.is_interface):
        super_args = None
    outer_self = _anonymous_outer_self_plan(body_node, ctx)
    if outer_self is None:
        ctx.diagnostics.record(
            node,
            supported=False,
            reason="qualified outer this in static context requires manual capture",
        )
        return f"__j2py_todo__({node.text!r})"

    helper_lines: list[str] = []
    if outer_self.bind_alias:
        helper_lines.extend([f"        {outer_self.alias} = self", ""])
    helper_lines.append(f"        class {helper_name}{base_clause}:")

    members = _anonymous_members(body_node, ctx, helper_lines)
    field_scope = _anonymous_field_scope(members.instance_fields, ctx)
    from j2py.translate.classes.methods import class_method_return_types

    previous_return_types = dict(ctx.class_method_return_types)
    ctx.class_method_return_types = class_method_return_types(members.methods, ctx.cfg)
    try:
        wrote_member = _append_anonymous_class_members(
            helper_lines,
            members,
            field_scope,
            helper_name,
            ctx,
            outer_self.alias,
            super_args=super_args,
            base_type=base_type.partition("<")[0],
        )
        wrote_member = _append_anonymous_iterator_protocol(
            helper_lines,
            members.methods,
            base_name,
            ctx,
            wrote_member,
        )
    finally:
        ctx.class_method_return_types = previous_return_types

    if not wrote_member:
        helper_lines.append("            pass")

    ctx.pending_local_helpers.append(helper_lines)
    ctx.diagnostics.record(
        node,
        supported=True,
        reason="translated anonymous class as local helper class",
    )
    return f"{helper_name}({args})"


def _anonymous_outer_self_plan(
    body_node: JavaNode,
    ctx: TranslationContext,
) -> _AnonymousOuterSelfPlan | None:
    current_field_reference = references_enclosing_instance_fields(body_node, ctx.class_fields)
    inherited_field_reference = references_enclosing_instance_fields(
        body_node,
        ctx.enclosing_class_fields,
    )
    needs_outer_self = (
        uses_qualified_this(body_node) or current_field_reference or inherited_field_reference
    )
    reuse_outer_self_alias = inherited_field_reference and not current_field_reference
    if needs_outer_self and reuse_outer_self_alias and ctx.outer_self_alias is not None:
        return _AnonymousOuterSelfPlan(alias=ctx.outer_self_alias, bind_alias=False)
    alias = "_outer_self" if needs_outer_self and ctx.in_instance_method else None
    if needs_outer_self and alias is None:
        return None
    return _AnonymousOuterSelfPlan(alias=alias, bind_alias=alias is not None)


def _anonymous_members(
    body_node: JavaNode,
    ctx: TranslationContext,
    helper_lines: list[str],
) -> _AnonymousMembers:
    members = _AnonymousMembers(
        instance_fields=[],
        static_fields=[],
        init_members=[],
        methods=[],
    )
    for member in body_node.named_children:
        if is_comment(member):
            ctx.diagnostics.warn(member, reason="preserved comment")
            if ctx.cfg.emit_line_comments:
                helper_lines.extend(translate_comment(member, indent="            "))
            continue
        if member.type == "field_declaration":
            _append_anonymous_field_members(member, members, ctx)
            continue
        if member.type == "block":
            ctx.diagnostics.record(
                member,
                supported=True,
                reason="translated anonymous class member block",
            )
            members.init_members.append(member)
            continue
        if member.type == "method_declaration":
            members.methods.append(member)
            continue
        ctx.diagnostics.record(
            member,
            supported=False,
            reason=f"unsupported anonymous class member {member.type}",
        )
        helper_lines.append(
            f"            # TODO(j2py): unsupported anonymous class member {member.type}",
        )
    return members


def _append_anonymous_field_members(
    member: JavaNode,
    members: _AnonymousMembers,
    ctx: TranslationContext,
) -> None:
    from j2py.translate.classes.fields import field_infos_from_declaration

    for field in field_infos_from_declaration(member, ctx.cfg):
        if field.is_static:
            ctx.diagnostics.record(
                member,
                supported=True,
                reason="translated anonymous class static field",
            )
            members.static_fields.append(field)
            continue
        ctx.diagnostics.record(
            member,
            supported=True,
            reason="translated anonymous class instance field",
        )
        members.instance_fields.append(field)
        members.init_members.append(field)


def _anonymous_field_scope(
    instance_fields: list[FieldInfo],
    ctx: TranslationContext,
) -> _AnonymousFieldScope:
    from j2py.translate.classes.fields import _instance_field_names, _instance_field_types

    instance_field_names = _instance_field_names(instance_fields)
    enclosing_field_names = (ctx.class_fields | ctx.enclosing_class_fields) - instance_field_names
    return _AnonymousFieldScope(
        instance_field_names=instance_field_names,
        instance_field_types=_instance_field_types(instance_fields),
        instance_field_java_types={field.name: field.java_type for field in instance_fields},
        enclosing_field_names=enclosing_field_names,
        enclosing_field_types={
            name: py_type
            for name, py_type in {
                **ctx.enclosing_class_field_types,
                **ctx.class_field_types,
            }.items()
            if name in enclosing_field_names
        },
        enclosing_field_java_types={
            name: java_type
            for name, java_type in {
                **ctx.enclosing_class_field_java_types,
                **ctx.class_field_java_types,
            }.items()
            if name in enclosing_field_names
        },
    )


def _append_anonymous_class_members(
    helper_lines: list[str],
    members: _AnonymousMembers,
    field_scope: _AnonymousFieldScope,
    helper_name: str,
    ctx: TranslationContext,
    outer_self_alias: str | None,
    *,
    super_args: str | None,
    base_type: str,
) -> bool:
    wrote_member = _append_anonymous_static_fields(
        helper_lines,
        members.static_fields,
        ctx,
        helper_name,
    )
    if members.init_members:
        if wrote_member:
            helper_lines.append("")
        helper_lines.extend(
            _anonymous_helper_init_lines(
                members.instance_fields,
                ctx,
                super_args=super_args,
                base_type=base_type if super_args is not None else None,
                init_members=members.init_members,
                extra_self_dispatch_methods=_receiverless_method_invocation_names(
                    members.init_members, ctx
                ),
                enclosing_field_names=field_scope.enclosing_field_names,
                enclosing_field_types=field_scope.enclosing_field_types,
                enclosing_field_java_types=field_scope.enclosing_field_java_types,
                outer_self_alias=outer_self_alias,
            ),
        )
        wrote_member = True
    return _append_anonymous_methods(
        helper_lines,
        members.methods,
        field_scope,
        ctx,
        outer_self_alias,
        wrote_member,
    )


def _append_anonymous_static_fields(
    helper_lines: list[str],
    static_fields: list[FieldInfo],
    ctx: TranslationContext,
    helper_name: str,
) -> bool:
    for field in static_fields:
        helper_lines.extend(_anonymous_static_field_lines(field, ctx, helper_name))
    return bool(static_fields)


def _append_anonymous_methods(
    helper_lines: list[str],
    methods: list[JavaNode],
    field_scope: _AnonymousFieldScope,
    ctx: TranslationContext,
    outer_self_alias: str | None,
    wrote_member: bool,
) -> bool:
    for method in methods:
        if wrote_member:
            helper_lines.append("")
        helper_lines.extend(
            _anonymous_method_lines(
                method,
                ctx,
                instance_field_names=field_scope.instance_field_names,
                instance_field_types=field_scope.instance_field_types,
                instance_field_java_types=field_scope.instance_field_java_types,
                enclosing_field_names=field_scope.enclosing_field_names,
                enclosing_field_types=field_scope.enclosing_field_types,
                enclosing_field_java_types=field_scope.enclosing_field_java_types,
                outer_self_alias=outer_self_alias,
            ),
        )
        wrote_member = True
    for line in equality_dunder_wrappers(methods, methods, ctx.cfg, ctx.diagnostics):
        helper_lines.append(f"        {line}" if line else "")
    return wrote_member


def _append_anonymous_iterator_protocol(
    helper_lines: list[str],
    methods: list[JavaNode],
    base_name: str,
    ctx: TranslationContext,
    wrote_member: bool,
) -> bool:
    method_names = _anonymous_method_names(methods, ctx)
    has_next_name = translate_method_name("hasNext", snake_case=ctx.cfg.snake_case_methods)
    next_name = translate_method_name("next", snake_case=ctx.cfg.snake_case_methods)
    if base_name != "Iterator" or not {has_next_name, next_name} <= method_names:
        return wrote_member
    if wrote_member:
        helper_lines.append("")
    helper_lines.extend(_anonymous_iterator_protocol_lines(has_next_name, next_name))
    return True


def _anonymous_method_names(methods: list[JavaNode], ctx: TranslationContext) -> set[str]:
    names: set[str] = set()
    for method in methods:
        name_node = method.child_by_field("name")
        if name_node is not None:
            names.add(
                translate_method_name(
                    name_node.text,
                    snake_case=ctx.cfg.snake_case_methods,
                ),
            )
    return names


def _anonymous_iterator_protocol_lines(
    has_next_name: str,
    next_name: str,
    *,
    def_indent: str = "            ",
    body_indent: str = "                ",
) -> list[str]:
    return [
        f"{def_indent}def __iter__(self):",
        f"{body_indent}return self",
        "",
        f"{def_indent}def __next__(self):",
        f"{body_indent}if not self.{has_next_name}():",
        f"{body_indent}    raise StopIteration",
        f"{body_indent}return self.{next_name}()",
    ]


def _anonymous_helper_init_lines(
    fields: list[FieldInfo],
    ctx: TranslationContext,
    *,
    super_args: str | None = None,
    base_type: str | None = None,
    init_members: list[FieldInfo | JavaNode] | None = None,
    extra_self_dispatch_methods: set[str] | None = None,
    enclosing_field_names: set[str] | None = None,
    enclosing_field_types: dict[str, str] | None = None,
    enclosing_field_java_types: dict[str, str] | None = None,
    outer_self_alias: str | None = None,
    def_indent: str = "            ",
    body_indent: str = "                ",
) -> list[str]:
    from j2py.translate.classes.fields import (
        _class_field_types,
        _field_assignment,
        _instance_field_names,
        _is_constant,
        _visible_to_superclass,
        early_default,
        report_hidden_field,
    )
    from j2py.translate.stmt.facade import translate_body

    header = [f"{def_indent}def __init__(self{', ' + super_args if super_args else ''}):"]
    super_lines = [] if super_args is None else [f"{body_indent}super().__init__({super_args})"]
    default_lines: list[str] = []
    lines: list[str] = []
    field_ctx = TranslationContext(
        cfg=ctx.cfg,
        diagnostics=ctx.diagnostics,
        class_fields=_instance_field_names(fields),
        class_field_types=_class_field_types(fields),
        class_field_java_types={field.name: field.java_type for field in fields},
        declared_type_fields=dict(ctx.declared_type_fields),
        declared_type_java_fields=dict(ctx.declared_type_java_fields),
        name_resolver=ctx.name_resolver,
        in_instance_method=True,
        outer_self_alias=outer_self_alias,
        enclosing_class_fields=set(enclosing_field_names or set()),
        enclosing_class_field_types=dict(enclosing_field_types or {}),
        enclosing_class_field_java_types=dict(enclosing_field_java_types or {}),
        class_methods=set(ctx.class_methods) | set(extra_self_dispatch_methods or set()),
    )
    for member in init_members or fields:
        if not isinstance(member, FieldInfo):
            start_index = len(field_ctx.pending_local_helpers)
            body_lines = translate_body(member, field_ctx, indent=body_indent)
            nested_helpers = field_ctx.pending_local_helpers[start_index:]
            del field_ctx.pending_local_helpers[start_index:]
            for helper in nested_helpers:
                lines.extend(reindent_helper_lines(helper, target_base_indent=body_indent))
            lines.extend(body_lines)
            continue

        field = member
        if base_type is not None:
            report_hidden_field(field, base_type, ctx)
        if field.initializer is not None:
            target = _field_assignment(f"self.{field.py_name}", field.py_type, ctx.cfg)
            if base_type is not None and _is_constant(field):
                value = translate_expression(field.initializer, field_ctx)
                default_lines.append(f"{body_indent}{target} = {value}")
                continue
            if base_type is not None and _visible_to_superclass(field, base_type):
                default_lines.append(f"{body_indent}{target} = {early_default(field, field_ctx)}")
                target = f"self.{field.py_name}"
            assignment = f"{target} = {translate_expression(field.initializer, field_ctx)}"
        else:
            default_value = java_default_value(field.java_type)
            annotation = field.py_type if default_value != "None" else f"{field.py_type} | None"
            assignment = (
                f"{_field_assignment(f'self.{field.py_name}', annotation, ctx.cfg)} = "
                f"{default_value}"
            )
            if super_args is not None:
                default_lines.append(f"{body_indent}{assignment}")
                continue
        lines.append(f"{body_indent}{assignment}")
    return [*header, *default_lines, *super_lines, *lines]


def _anonymous_static_field_lines(
    field: FieldInfo,
    ctx: TranslationContext,
    helper_name: str,
    *,
    indent: str = "            ",
) -> list[str]:
    from j2py.translate.classes.fields import _field_assignment

    static_ctx = TranslationContext(
        cfg=ctx.cfg,
        diagnostics=ctx.diagnostics,
        class_field_types={field.name: field.py_type},
        class_field_java_types={field.name: field.java_type},
        declared_type_fields=dict(ctx.declared_type_fields),
        declared_type_java_fields=dict(ctx.declared_type_java_fields),
        name_resolver=ctx.name_resolver,
        containing_class_name=helper_name,
    )
    if field.initializer is not None:
        value = translate_expression(field.initializer, static_ctx)
    else:
        value = java_default_value(field.java_type)
    if ctx.cfg.emit_type_hints:
        annotation = field.py_type if value != "None" else f"{field.py_type} | None"
        ctx.diagnostics.imports.need_type_annotation(annotation)
        target = _field_assignment(field.py_name, annotation, ctx.cfg)
    else:
        target = field.py_name

    lines: list[str] = []
    for helper in static_ctx.pending_local_helpers:
        lines.extend(reindent_helper_lines(helper, target_base_indent=indent))
    lines.append(f"{indent}{target} = {value}")
    return lines


def _receiverless_method_invocation_names(
    members: list[FieldInfo | JavaNode],
    ctx: TranslationContext,
) -> set[str]:
    names: set[str] = set()
    for member in members:
        if isinstance(member, FieldInfo):
            continue
        for invocation in member.find_all("method_invocation"):
            named = invocation.named_children
            args_node = first_child_by_type(invocation, "argument_list")
            if args_node is None or len(named) < 2:
                continue
            args_index = named.index(args_node)
            if args_index > 1:
                continue
            method_node = named[args_index - 1]
            names.add(
                translate_method_name(method_node.text, snake_case=ctx.cfg.snake_case_methods)
            )
    return names


def _anonymous_method_lines(
    method: JavaNode,
    ctx: TranslationContext,
    *,
    instance_field_names: set[str],
    instance_field_types: dict[str, str],
    instance_field_java_types: dict[str, str],
    enclosing_field_names: set[str],
    enclosing_field_types: dict[str, str],
    enclosing_field_java_types: dict[str, str],
    outer_self_alias: str | None,
    member_indent: str = "            ",
    body_indent: str = "                ",
    nested_helper_indent: str = "        ",
    supported_reason: str = "translated anonymous class method",
) -> list[str]:
    header = _anonymous_method_header(
        method,
        ctx,
        member_indent=member_indent,
        supported_reason=supported_reason,
    )
    lines = list(header.lines)
    snapshot = _anonymous_method_context_snapshot(ctx)
    _enter_anonymous_method_context(
        ctx,
        header,
        instance_field_names=instance_field_names,
        instance_field_types=instance_field_types,
        instance_field_java_types=instance_field_java_types,
        enclosing_field_names=enclosing_field_names,
        enclosing_field_types=enclosing_field_types,
        enclosing_field_java_types=enclosing_field_java_types,
        outer_self_alias=outer_self_alias,
    )
    start_index = len(ctx.pending_local_helpers)
    try:
        _append_anonymous_method_body(
            lines,
            method,
            ctx,
            start_index=start_index,
            body_indent=body_indent,
            nested_helper_indent=nested_helper_indent,
        )
    finally:
        _restore_anonymous_method_context(ctx, snapshot)

    return lines


def _anonymous_method_header(
    method: JavaNode,
    ctx: TranslationContext,
    *,
    member_indent: str,
    supported_reason: str,
) -> _AnonymousMethodHeader:
    from j2py.translate.annotation_emit import (
        annotation_comment_lines,
        record_annotation_diagnostics,
    )
    from j2py.translate.classes.methods import parameter_infos, return_type
    from j2py.translate.classes.model import _modifiers

    name_node = method.child_by_field("name")
    raw_name = name_node.text if name_node is not None else "unknown"
    py_name = translate_method_name(raw_name, snake_case=ctx.cfg.snake_case_methods)
    record_annotation_diagnostics(
        method,
        ctx.cfg,
        ctx.diagnostics,
        target_kind="method",
        target_name=py_name,
    )
    ctx.diagnostics.record(method, supported=True, reason=supported_reason)

    is_static = "static" in _modifiers(method)
    params = [_bind_anonymous_param_type(param, ctx) for param in parameter_infos(method, ctx.cfg)]
    rendered_params = [
        f"{param.py_name}: {param.py_type}" if ctx.cfg.emit_type_hints else param.py_name
        for param in params
    ]
    if not is_static:
        rendered_params.insert(0, "self")
    returns = f" -> {return_type(method, ctx.cfg)}" if ctx.cfg.emit_type_hints else ""
    lines = annotation_comment_lines(method, ctx.cfg, indent=member_indent)
    if is_static:
        lines.append(f"{member_indent}@staticmethod")
    lines.append(f"{member_indent}def {py_name}({', '.join(rendered_params)}){returns}:")
    return _AnonymousMethodHeader(params=params, is_static=is_static, lines=lines)


def _bind_anonymous_param_type(
    param: ParameterInfo,
    ctx: TranslationContext,
) -> ParameterInfo:
    return type(param)(
        raw_name=param.raw_name,
        py_name=param.py_name,
        py_type=bind_annotation_type_names(param.py_type, ctx),
        java_type=param.java_type,
        is_spread=param.is_spread,
        py_annotations=param.py_annotations,
    )


def _anonymous_method_context_snapshot(
    ctx: TranslationContext,
) -> _AnonymousMethodContextSnapshot:
    return _AnonymousMethodContextSnapshot(
        param_names=set(ctx.param_names),
        local_names=set(ctx.local_names),
        spread_param_names=set(ctx.spread_param_names),
        variable_types=dict(ctx.variable_types),
        variable_java_types=dict(ctx.variable_java_types),
        class_fields=set(ctx.class_fields),
        class_field_types=dict(ctx.class_field_types),
        class_field_java_types=dict(ctx.class_field_java_types),
        enclosing_class_fields=set(ctx.enclosing_class_fields),
        enclosing_class_field_types=dict(ctx.enclosing_class_field_types),
        enclosing_class_field_java_types=dict(ctx.enclosing_class_field_java_types),
        in_instance_method=ctx.in_instance_method,
        in_method=ctx.in_method,
        allow_local_helpers=ctx.allow_local_helpers,
        outer_self_alias=ctx.outer_self_alias,
        map_like_receiver_names=set(ctx.map_like_receiver_names),
    )


def _enter_anonymous_method_context(
    ctx: TranslationContext,
    header: _AnonymousMethodHeader,
    *,
    instance_field_names: set[str],
    instance_field_types: dict[str, str],
    instance_field_java_types: dict[str, str],
    enclosing_field_names: set[str],
    enclosing_field_types: dict[str, str],
    enclosing_field_java_types: dict[str, str],
    outer_self_alias: str | None,
) -> None:
    ctx.local_names = set()
    ctx.param_names = set()
    ctx.spread_param_names = set()
    ctx.map_like_receiver_names = set()
    for param in header.params:
        ctx.param_names.add(param.raw_name)
        if param.is_spread:
            ctx.spread_param_names.add(param.raw_name)
        ctx.variable_types[param.raw_name] = param.py_type
        ctx.variable_java_types[param.raw_name] = param.java_type
    ctx.class_fields = instance_field_names
    ctx.class_field_types = instance_field_types
    ctx.class_field_java_types = instance_field_java_types
    ctx.enclosing_class_fields = enclosing_field_names
    ctx.enclosing_class_field_types = enclosing_field_types
    ctx.enclosing_class_field_java_types = enclosing_field_java_types
    ctx.in_instance_method = not header.is_static
    ctx.in_method = True
    ctx.allow_local_helpers = True
    ctx.outer_self_alias = outer_self_alias


def _append_anonymous_method_body(
    lines: list[str],
    method: JavaNode,
    ctx: TranslationContext,
    *,
    start_index: int,
    body_indent: str,
    nested_helper_indent: str,
) -> None:
    from j2py.translate.classes.methods import method_body
    from j2py.translate.stmt.facade import translate_body

    body = method_body(method)
    body_lines = translate_body(body, ctx, indent=body_indent) if body else [f"{body_indent}pass"]
    nested_helpers = ctx.pending_local_helpers[start_index:]
    del ctx.pending_local_helpers[start_index:]
    for helper in nested_helpers:
        lines.append("")
        lines.extend(f"{nested_helper_indent}{line}" if line else line for line in helper)
    lines.extend(body_lines)


def _restore_anonymous_method_context(
    ctx: TranslationContext,
    snapshot: _AnonymousMethodContextSnapshot,
) -> None:
    ctx.param_names = snapshot.param_names
    ctx.local_names = snapshot.local_names
    ctx.spread_param_names = snapshot.spread_param_names
    ctx.variable_types = snapshot.variable_types
    ctx.variable_java_types = snapshot.variable_java_types
    ctx.class_fields = snapshot.class_fields
    ctx.class_field_types = snapshot.class_field_types
    ctx.class_field_java_types = snapshot.class_field_java_types
    ctx.enclosing_class_fields = snapshot.enclosing_class_fields
    ctx.enclosing_class_field_types = snapshot.enclosing_class_field_types
    ctx.enclosing_class_field_java_types = snapshot.enclosing_class_field_java_types
    ctx.in_instance_method = snapshot.in_instance_method
    ctx.in_method = snapshot.in_method
    ctx.allow_local_helpers = snapshot.allow_local_helpers
    ctx.outer_self_alias = snapshot.outer_self_alias
    ctx.map_like_receiver_names = snapshot.map_like_receiver_names
