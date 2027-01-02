"""Shared Java member and type-shape binding helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from j2py.analyze.symbols import MethodSymbol, parse_method
from j2py.config.loader import TranslationConfig
from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.name_resolution import enclosing_type_path
from j2py.translate.node_utils import unwrap_parens
from j2py.translate.overload import erase_py_type
from j2py.translate.rules.naming import translate_class_name, translate_field_name
from j2py.translate.rules.types import _split_type_params, translate_type

if TYPE_CHECKING:
    from j2py.translate.diagnostics import TranslationContext

JavaMemberKind = Literal["method", "field", "unknown"]
JavaMemberSource = Literal[
    "config",
    "explicit_static_import",
    "wildcard_static_import",
    "qualified_receiver",
    "same_class",
    "inherited",
    "fallback",
]
JavaTypeCategory = Literal[
    "primitive",
    "numeric",
    "string",
    "collection",
    "map",
    "callable",
    "enum",
    "object",
    "unknown",
]


@dataclass(frozen=True)
class JavaMemberBinding:
    """A source-level Java member binding preserved for deterministic lowering."""

    owner: str
    member: str
    kind: JavaMemberKind
    source: JavaMemberSource
    python_owner: str | None
    python_member: str
    intrinsic: str | None = None
    return_type: str | None = None
    return_shape: str | None = None


@dataclass(frozen=True)
class JavaOverloadCallTarget:
    """Body-backed overload branch available for source-proven call-site binding."""

    member: str
    python_member: str
    java_shape_signature: tuple[str, ...]
    is_static: bool
    helper_name: str


@dataclass(frozen=True)
class JavaTypeShape:
    """Java type facts retained before translation erases them to Python shapes."""

    raw: str
    simple: str
    python_erasure: str
    category: JavaTypeCategory
    type_args: tuple[JavaTypeShape, ...] = ()


def static_import_binding(
    imported_name: str,
    cfg: TranslationConfig,
    *,
    kind: JavaMemberKind,
    intrinsic: str | None = None,
) -> JavaMemberBinding:
    """Bind an explicit static import to owner/member plus Python fallback names."""
    configured = configured_member_binding(imported_name, cfg, source="explicit_static_import")
    if configured is not None:
        if kind != "unknown" and configured.kind == "unknown":
            return JavaMemberBinding(
                owner=configured.owner,
                member=configured.member,
                kind=kind,
                source=configured.source,
                python_owner=configured.python_owner,
                python_member=configured.python_member,
                intrinsic=intrinsic or configured.intrinsic,
                return_type=configured.return_type,
                return_shape=configured.return_shape,
            )
        return configured
    owner, _, member = imported_name.rpartition(".")
    python_owner = translate_class_name(owner.rsplit(".", 1)[-1]) if owner else None
    python_member = (
        translate_field_name(member, snake_case=cfg.snake_case_fields)
        if kind == "field"
        else _translate_member_method_name(member, cfg)
    )
    return JavaMemberBinding(
        owner=owner,
        member=member,
        kind=kind,
        source="explicit_static_import",
        python_owner=python_owner,
        python_member=python_member,
        intrinsic=intrinsic,
    )


def configured_member_binding(
    qualified_member: str,
    cfg: TranslationConfig,
    *,
    source: JavaMemberSource = "config",
) -> JavaMemberBinding | None:
    """Return a configured project member binding if one exists."""
    entry = cfg.member_map.get(qualified_member)
    if entry is None:
        return None
    owner, _, member = qualified_member.rpartition(".")
    python_owner = entry.python_owner
    if python_owner is None and owner:
        python_owner = translate_class_name(owner.rsplit(".", 1)[-1])
    python_member = entry.python_member
    if python_member is None:
        python_member = (
            translate_field_name(member, snake_case=cfg.snake_case_fields)
            if entry.kind == "field"
            else _translate_member_method_name(member, cfg)
        )
    return JavaMemberBinding(
        owner=owner,
        member=member,
        kind=entry.kind,
        source=source,
        python_owner=python_owner,
        python_member=python_member,
        intrinsic=entry.intrinsic or None,
        return_type=entry.return_type,
        return_shape=entry.return_shape,
    )


def configured_member_binding_for_receiver(
    receiver: str,
    member: str,
    ctx: TranslationContext,
    *,
    source: JavaMemberSource = "config",
) -> JavaMemberBinding | None:
    """Resolve configured member facts for a possibly simple receiver name."""
    for qualified_member in _qualified_member_candidates(receiver, member, ctx):
        binding = configured_member_binding(qualified_member, ctx.cfg, source=source)
        if binding is not None:
            return binding
    return None


def _qualified_member_candidates(
    receiver: str,
    member: str,
    ctx: TranslationContext,
) -> tuple[str, ...]:
    candidates: list[str] = [f"{receiver}.{member}"]
    type_binding = ctx.name_resolver.bindings.imported_types.get(receiver)
    if type_binding is not None and type_binding.import_line:
        imported_owner = _owner_from_python_import_line(type_binding.import_line)
        if imported_owner:
            candidates.append(f"{imported_owner}.{member}")
    if ctx.name_resolver.bindings.package_name and "." not in receiver:
        candidates.append(f"{ctx.name_resolver.bindings.package_name}.{receiver}.{member}")
    return tuple(dict.fromkeys(candidates))


def _owner_from_python_import_line(import_line: str) -> str | None:
    match = re.match(r"from\s+([\w.]+)\s+import\s+\w+\s*$", import_line.strip())
    if match is None:
        return None
    return match.group(1)


def wildcard_static_import_binding(
    owner: str,
    member: str,
    ctx: TranslationContext,
    *,
    kind: JavaMemberKind = "unknown",
) -> JavaMemberBinding | None:
    """Resolve a wildcard static import using local/configured member facts only."""
    configured = configured_member_binding(
        f"{owner}.{member}",
        ctx.cfg,
        source="wildcard_static_import",
    )
    if configured is not None:
        if kind != "unknown" and configured.kind == "unknown":
            return JavaMemberBinding(
                owner=configured.owner,
                member=configured.member,
                kind=kind,
                source=configured.source,
                python_owner=configured.python_owner,
                python_member=configured.python_member,
                intrinsic=configured.intrinsic,
                return_type=configured.return_type,
                return_shape=configured.return_shape,
            )
        return configured

    simple_owner = owner.rsplit(".", 1)[-1]
    py_owner = translate_class_name(simple_owner)
    py_member = (
        translate_field_name(member, snake_case=ctx.cfg.snake_case_fields)
        if kind == "field"
        else _translate_member_method_name(member, ctx.cfg)
    )
    local_static_methods = ctx.declared_type_method_return_types.get(py_owner) or {}
    local_static_fields = ctx.declared_type_java_fields.get(py_owner) or {}
    if kind in {"method", "unknown"} and member in local_static_methods:
        return JavaMemberBinding(
            owner=owner,
            member=member,
            kind="method",
            source="wildcard_static_import",
            python_owner=py_owner,
            python_member=py_member,
            return_type=local_static_methods.get(member),
        )
    if kind in {"field", "unknown"} and member in local_static_fields:
        return JavaMemberBinding(
            owner=owner,
            member=member,
            kind="field",
            source="wildcard_static_import",
            python_owner=py_owner,
            python_member=py_member,
            return_type=local_static_fields.get(member),
        )
    return None


def resolve_unqualified_member(
    member: str,
    ctx: TranslationContext,
    *,
    kind: JavaMemberKind = "method",
) -> JavaMemberBinding | None:
    """Resolve a receiverless member reference from shared class/static bindings."""
    py_method = _translate_member_method_name(member, ctx.cfg)
    py_field = translate_field_name(member, snake_case=ctx.cfg.snake_case_fields)
    if kind in {"method", "unknown"}:
        static_py_method = ctx.static_instance_static_aliases.get(py_method, py_method)
        if static_py_method in ctx.class_static_methods and ctx.containing_class_name:
            return JavaMemberBinding(
                owner=ctx.containing_class_name,
                member=member,
                kind="method",
                source="same_class",
                python_owner=ctx.containing_class_name,
                python_member=static_py_method,
                return_type=ctx.class_method_return_types.get(member),
            )
        if member in ctx.self_dispatch_methods and ctx.in_instance_method:
            return JavaMemberBinding(
                owner=ctx.containing_class_name or "",
                member=member,
                kind="method",
                source="same_class",
                python_owner="self",
                python_member=py_method,
                return_type=ctx.class_method_return_types.get(member),
            )
        if ctx.in_instance_method and py_method in ctx.class_methods:
            return JavaMemberBinding(
                owner=ctx.containing_class_name or "",
                member=member,
                kind="method",
                source="same_class",
                python_owner="self",
                python_member=py_method,
                return_type=ctx.class_method_return_types.get(member),
            )
        inherited_owner = ctx.enclosing_static_dispatch.get(py_method)
        if inherited_owner is not None:
            return JavaMemberBinding(
                owner=inherited_owner,
                member=member,
                kind="method",
                source="inherited",
                python_owner=inherited_owner,
                python_member=static_py_method,
            )
    if kind in {"field", "unknown"}:
        if member in ctx.class_fields and ctx.in_instance_method:
            return JavaMemberBinding(
                owner=ctx.containing_class_name or "",
                member=member,
                kind="field",
                source="same_class",
                python_owner="self",
                python_member=py_field,
                return_type=ctx.class_field_java_types.get(member),
            )
        if member in ctx.class_field_java_types and ctx.containing_class_name:
            return JavaMemberBinding(
                owner=ctx.containing_class_name,
                member=member,
                kind="field",
                source="same_class",
                python_owner=ctx.containing_class_name,
                python_member=py_field,
                return_type=ctx.class_field_java_types.get(member),
            )
    return None


# No supertype can declare these, and translated classes do not have them.
_FINAL_OBJECT_METHODS = frozenset({"getClass", "notify", "notifyAll", "wait"})
_TYPE_BODIES = frozenset({"class_body", "enum_body", "interface_body"})
_TYPE_NODES = frozenset({"type_identifier", "generic_type", "scoped_type_identifier"})


def inherited_method(
    node: JavaNode,
    member: str,
    ctx: TranslationContext,
) -> Literal["instance", "static", "ambiguous", "unknown"] | None:
    """Find a method that the type around a receiverless call declares or inherits.

    ``ambiguous`` means that a static and an instance method both fit the call.
    ``unknown`` means that a supertype from another file must declare it, because
    neither this file nor a static import does.
    """
    bindings = ctx.name_resolver.bindings
    body = _enclosing_type_body(node)
    if body is None:
        return None
    bodies = [body]
    if body.node.parent is not None and body.node.parent.type == "enum_constant":
        # The body of a constant is an anonymous subclass of the enum around it.
        enum_body = _enclosing_type_body(body)
        bodies += [enum_body] if enum_body is not None else []
    declared = [parse_method(method) for group in bodies for method in _declared_methods(group)]
    found = [method for method in declared if method is not None and method.name == member]
    supertypes = _supertype_names(body)
    for supertype in supertypes:
        for owner in bindings.type_hierarchy(supertype):
            found += [
                method
                for method in bindings.declared_classes[owner].methods
                if method.name == member and not method.is_private
            ]
    if found:
        return _choose_overload(node, found, ctx)
    if (
        member in _FINAL_OBJECT_METHODS
        or member in bindings.static_method_imports
        or ctx.wildcard_static_imports
        or not any(bindings.missing_supertype(supertype) for supertype in supertypes)
        or _outer_type_has_method(body, member, ctx)
    ):
        return None
    return "unknown"


_UNTYPED_DECLARATIONS = frozenset(
    {
        "catch_formal_parameter",
        "inferred_parameters",
        "instanceof_expression",
        "record_pattern_component",
        "resource",
        "type_pattern",
    }
)


def _visible_type(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Return the type of an argument only if the source shows it directly.

    Other expressions have no certain type here: an operator can promote its operands.
    """
    from j2py.translate.java_types import java_expression_type

    if node.type == "identifier":
        types = _declared_variable_types(node)
        return types.pop() if len(types) == 1 else None
    if node.type in {"cast_expression", "object_creation_expression", "true", "false"} or (
        node.type.endswith("_literal")
    ):
        return java_expression_type(node, ctx)
    return None


def _declared_variable_types(use: JavaNode) -> set[str | None]:
    """Return the type of each variable in the file that has the name of this one."""
    root = use.node
    while root.parent is not None:
        root = root.parent
    types: set[str | None] = set()
    for identifier in JavaNode(root, use.source).find_all("identifier"):
        parent = identifier.node.parent
        if identifier.text != use.text or parent is None:
            continue
        declaration = JavaNode(parent, use.source)
        name = declaration.child_by_field("name")
        is_name = name is not None and name.node == identifier.node
        if declaration.type == "lambda_expression":
            parameter = declaration.child_by_field("parameters")
            if parameter is not None and parameter.node == identifier.node:
                types.add(None)
        elif declaration.type in _UNTYPED_DECLARATIONS:
            # A tested value in instanceof is a use, but asking for review is harmless.
            types.add(None)
        elif is_name and declaration.type in {
            "formal_parameter",
            "enhanced_for_statement",
            "variable_declarator",
        }:
            owner = declaration
            if declaration.type == "variable_declarator" and parent.parent is not None:
                owner = JavaNode(parent.parent, use.source)
            java_type = owner.child_by_field("type")
            uncertain = owner.type == "spread_parameter" or declaration.child_by_field("dimensions")
            types.add(None if uncertain or java_type is None else java_type.text)
    return types


def _choose_overload(
    node: JavaNode, found: list[MethodSymbol], ctx: TranslationContext
) -> Literal["instance", "static", "ambiguous"]:
    """Choose between static and instance overloads, nearest first, by the arguments."""
    arguments = node.child_by_field("arguments")
    nodes = [arg for arg in arguments.named_children if not is_comment(arg)] if arguments else []
    accepted = [
        method
        for method in found
        if len(nodes) == len(method.param_types)
        or (method.is_varargs and len(nodes) >= len(method.param_types) - 1)
    ] or found[:1]
    if len({method.is_static for method in accepted}) > 1:
        given = [_visible_type(unwrap_parens(arg), ctx) for arg in nodes]
        names = [(java_type or "").removeprefix("java.lang.") for java_type in given]
        accepted = [
            method
            for method in accepted
            if not method.is_varargs
            and names == [param.removeprefix("java.lang.") for param in method.param_types]
        ]
        if len({method.is_static for method in accepted}) != 1:
            return "ambiguous"
    return "static" if accepted[0].is_static else "instance"


def _declared_methods(body: JavaNode) -> list[JavaNode]:
    """Return the methods of a type body. An enum keeps them after its constants."""
    return [
        method
        for group in [body, *body.children_by_type("enum_body_declarations")]
        for method in group.children_by_type("method_declaration")
    ]


def _enclosing_type_body(node: JavaNode) -> JavaNode | None:
    current = node.node.parent
    while current is not None:
        if current.type in _TYPE_BODIES:
            return JavaNode(current, node.source)
        current = current.parent
    return None


def _supertype_names(body: JavaNode) -> list[str]:
    """Return the direct supertypes of a declaration or an anonymous class."""
    if body.node.parent is None:
        return []
    declaration = JavaNode(body.node.parent, body.source)
    if declaration.type == "enum_constant":
        # The body of a constant is an anonymous subclass of the enum.
        return [enclosing_type_path(declaration)]
    if declaration.type == "object_creation_expression":
        created = declaration.child_by_field("type")
        return [created.text.partition("<")[0]] if created is not None else []
    return [
        supertype.text.partition("<")[0]
        for clause in declaration.named_children
        if clause.type in {"superclass", "super_interfaces", "extends_interfaces"}
        for group in ([clause] if clause.type == "superclass" else clause.named_children)
        for supertype in group.named_children
        if supertype.type in _TYPE_NODES
    ]


def _outer_type_has_method(body: JavaNode, member: str, ctx: TranslationContext) -> bool:
    """Could the call reach a method of an enclosing type instead?"""
    bindings = ctx.name_resolver.bindings
    outer = _enclosing_type_body(body)
    while outer is not None:
        if any(
            (name := method.child_by_field("name")) is not None and name.text == member
            for method in _declared_methods(outer)
        ) or any(
            symbol.name == member and not symbol.is_private
            for supertype in _supertype_names(outer)
            for owner in bindings.type_hierarchy(supertype)
            for symbol in bindings.declared_classes[owner].methods
        ):
            return True
        outer = _enclosing_type_body(outer)
    return False


def java_type_shape_of_value(
    node: JavaNode,
    ctx: TranslationContext,
) -> JavaTypeShape | None:
    """Return Java type-shape facts for a value expression when locally knowable."""
    from j2py.translate.java_types import java_expression_type

    java_type = java_expression_type(node, ctx)
    if java_type is None:
        return None
    return java_type_shape(java_type, ctx.cfg)


def static_import_field_fallback(binding: JavaMemberBinding, cfg: TranslationConfig) -> str:
    """Return a reviewable Python field reference for a static import binding."""
    if binding.python_owner is None:
        return translate_field_name(binding.member, snake_case=cfg.snake_case_fields)
    py_member = translate_field_name(binding.member, snake_case=cfg.snake_case_fields)
    return f"{binding.python_owner}.{py_member}"


def static_import_method_fallback(
    binding: JavaMemberBinding,
    args: list[str],
    cfg: TranslationConfig,
) -> str:
    """Return a reviewable Python method call for a static import binding."""
    if binding.python_owner is None:
        return f"{binding.python_member}({', '.join(args)})"
    py_method = binding.python_member
    return f"{binding.python_owner}.{py_method}({', '.join(args)})"


def java_type_shape(java_type: str, cfg: TranslationConfig) -> JavaTypeShape:
    """Classify a Java type before Python erasure removes source-level distinctions."""
    raw = _normalize_java_type(java_type)
    simple = _simple_java_type(raw)
    type_args = _type_arg_shapes(raw, cfg)
    py_type = translate_type(_type_text_for_translation(raw), cfg)
    return JavaTypeShape(
        raw=raw,
        simple=simple,
        python_erasure=erase_py_type(py_type),
        category=_type_category(simple, raw, cfg),
        type_args=type_args,
    )


def java_type_shape_signature(
    java_types: list[str],
    cfg: TranslationConfig,
) -> tuple[str, ...]:
    """Return stable, compact signatures for overload classifier diagnostics."""
    return tuple(_shape_signature(java_type_shape(java_type, cfg)) for java_type in java_types)


def source_overload_target(
    targets: list[JavaOverloadCallTarget], java_types: list[str], cfg: TranslationConfig
) -> tuple[JavaOverloadCallTarget, bool] | None:
    """Return the unique body-backed branch and whether its argument needs unboxing."""
    signature = java_type_shape_signature(java_types, cfg)
    matches = [target for target in targets if target.java_shape_signature == signature]
    unbox = False
    if not matches and len(java_types) == 1:
        # Unboxing is valid for an int/long pair only after reference
        # overloads have been ruled out. Byte, Short and Character widen to int first.
        boxed = java_types[0].removeprefix("java.lang.")
        if boxed in {"Byte", "Short", "Character", "Integer", "Long"}:
            narrow = java_type_shape_signature(["int"], cfg)
            wide = java_type_shape_signature(["long"], cfg)
            unary = [t for t in targets if len(t.java_shape_signature) == 1]
            if {t.java_shape_signature for t in unary} == {narrow, wide}:
                unboxed = wide if boxed == "Long" else narrow
                matches = [t for t in unary if t.java_shape_signature == unboxed]
                unbox = True
    return (matches[0], unbox) if len(matches) == 1 else None


def _translate_member_method_name(member: str, cfg: TranslationConfig) -> str:
    from j2py.translate.rules.naming import translate_method_name

    return translate_method_name(member, snake_case=cfg.snake_case_methods)


def _normalize_java_type(java_type: str) -> str:
    text = java_type.strip()
    text = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", text).strip()
    return re.sub(r"\s+", " ", text)


def _simple_java_type(java_type: str) -> str:
    text = java_type
    while text.endswith("[]"):
        text = text[:-2].strip()
    if text.endswith("..."):
        text = text[:-3].strip()
    text = text.split("<", 1)[0].strip()
    return text.rsplit(".", 1)[-1]


def _type_text_for_translation(java_type: str) -> str:
    raw = java_type.strip()
    match = re.match(r"^([\w.]+)\s*<(.+)>$", raw)
    if match is not None:
        simple = match.group(1).rsplit(".", 1)[-1]
        return f"{simple}<{match.group(2)}>"
    if raw.endswith("[]"):
        return f"{_type_text_for_translation(raw[:-2])}[]"
    if raw.endswith("..."):
        return f"{_type_text_for_translation(raw[:-3])}..."
    return raw.rsplit(".", 1)[-1]


def _type_arg_shapes(java_type: str, cfg: TranslationConfig) -> tuple[JavaTypeShape, ...]:
    match = re.match(r"^[\w.]+\s*<(.+)>$", java_type)
    if match is None:
        return ()
    return tuple(java_type_shape(param, cfg) for param in _split_type_params(match.group(1)))


def _type_category(
    simple: str,
    java_type: str,
    cfg: TranslationConfig,
) -> JavaTypeCategory:
    if simple in {"boolean", "Boolean"}:
        return "primitive"
    if simple in {
        "byte",
        "short",
        "int",
        "long",
        "float",
        "double",
        "Byte",
        "Short",
        "Integer",
        "Long",
        "Float",
        "Double",
        "Number",
    }:
        return "numeric"
    if simple in {"char", "Character", "String", "CharSequence"}:
        return "string"
    if simple in {"Function", "Predicate", "Consumer", "Supplier", "Callable"}:
        return "callable"
    if simple in {"Map", "HashMap", "LinkedHashMap", "TreeMap", "Hashtable", "Properties"}:
        return "map"
    if simple in cfg.collection_map and cfg.collection_map[simple].startswith("dict"):
        return "map"
    if simple in cfg.collection_map:
        return "collection"
    if simple.endswith("Map") or simple.endswith("Multimap"):
        return "map"
    if java_type in {"Object", "java.lang.Object"} or simple == "Object":
        return "object"
    return "unknown"


def _shape_signature(shape: JavaTypeShape) -> str:
    suffix = ""
    if shape.type_args:
        suffix = "[" + ",".join(_shape_signature(arg) for arg in shape.type_args) + "]"
    return f"{shape.category}:{shape.simple}->{shape.python_erasure}{suffix}"
