"""Deterministic Java identifier binding for the rule translator."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

from j2py.config.default import EXCEPTION_MAP
from j2py.parse.java_ast import JavaNode
from j2py.translate.node_utils import is_get_class_call, type_parameter_names, unwrap_parens
from j2py.translate.rules.imports import implicit_java_lang_type_policy, java_import_policy
from j2py.translate.rules.imports import (
    python_binding_from_import_map as _python_binding_from_import_map,
)
from j2py.translate.rules.naming import translate_class_name, translate_field_name

if TYPE_CHECKING:
    from tree_sitter import Node

    from j2py.analyze.symbols import ClassSymbol, FieldSymbol, FileSymbols
    from j2py.config.loader import TranslationConfig
    from j2py.parse.java_ast import ParsedFile
    from j2py.translate.diagnostics import TranslationContext


ResolvedNameKind = Literal[
    "expression_alias",
    "static_field_alias",
    "parameter",
    "local",
    "field",
    "imported_type",
    "file_type",
    "enum_constant",
    "containing_type",
    "nested_type",
    "package_type",
    "compilation_unit_type",
    "unknown",
]

TypeBindingSource = Literal[
    "explicit_import",
    "drop_import",
    "import_map",
    "java_lang_builtin",
    "platform_placeholder",
    "external_placeholder",
    "package",
    "compilation_unit",
]

IMPLICIT_JAVA_LANG_NO_IMPORT_TYPES: frozenset[str] = frozenset(
    {
        "Integer",
        "Long",
        "Math",
        "String",
        "StringBuilder",
        "System",
    },
)


@dataclass(frozen=True)
class ResolvedName:
    raw_name: str
    python_name: str
    kind: ResolvedNameKind
    import_line: str | None = None
    is_type_reference: bool = False
    is_static_value: bool = False
    reason: str = ""


@dataclass(frozen=True)
class TypeBinding:
    raw_name: str
    python_name: str
    import_line: str | None = None
    source: TypeBindingSource = "explicit_import"
    java_name: str | None = None


@dataclass(frozen=True)
class FileNameBindings:
    package_name: str = ""
    imported_types: dict[str, TypeBinding] = field(default_factory=dict)
    java_type_imports: dict[str, str] = field(default_factory=dict)
    wildcard_packages: frozenset[str] = frozenset()
    compilation_unit_types: set[str] = field(default_factory=set)
    compared_class_literals: frozenset[str] = frozenset()
    file_type_paths: dict[str, str] = field(default_factory=dict)
    concrete_type_paths: dict[str, str] = field(default_factory=dict)
    declared_classes: dict[str, ClassSymbol] = field(default_factory=dict)
    type_parameters: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    interface_names: dict[str, tuple[str, ...]] = field(default_factory=dict)
    enum_constant_paths: dict[str, str] = field(default_factory=dict)
    wildcard_static_method_owners: dict[str, str] = field(default_factory=dict)
    static_field_aliases: dict[str, str] = field(default_factory=dict)
    static_method_imports: dict[str, str] = field(default_factory=dict)
    # Nested classes written after their outermost class, in that order (ADR 0043).
    moved_types: tuple[str, ...] = ()

    def type_hierarchy(self, owner: str) -> Iterator[str]:
        """Search declared supertypes before the enclosing lexical scope."""
        pending = [owner]
        seen: set[str] = set()
        while pending:
            name = pending.pop()
            current = (
                name if name in self.declared_classes else self.file_type_paths.get(name, name)
            )
            declaration = self.declared_classes.get(current)
            if current in seen or not declaration:
                continue
            seen.add(current)
            yield current
            pending.extend(path for path in self._supertype_paths(current) if path)

    def _supertype_paths(self, owner: str) -> list[str | None]:
        """Find the direct supertypes of a declared type; None stands for another file."""
        names = list(self.interface_names.get(owner, ()))
        if superclass := self.declared_classes[owner].superclass:
            names.append(superclass.partition("<")[0])
        # The header of a class belongs to the scope around it.
        scope = owner.rpartition(".")[0]
        return [self.resolve_type(name, scope) for name in names]

    def resolve_type(self, name: str, scope: str) -> str | None:
        """Find the class of this file that a Java type name means inside ``scope``.

        ``scope`` is the path of the type around the name. Java looks for the first
        segment in that type and its supertypes, then in each type further out.
        """
        first, *rest = (translate_class_name(part.strip()) for part in name.split("."))
        path: str | None = None
        while scope and path is None:
            path = self._member_type(scope, first)
            scope = scope.rpartition(".")[0]
        if path is None and first in self.declared_classes:
            path = first
        for segment in rest:
            path = self._member_type(path, segment) if path else None
        return path

    def seen_from(self, scope: str) -> FileNameBindings:
        """Return the bindings with the simple type names as Java sees them in ``scope``.

        Two nested classes can share a name. The file as a whole has no path for that
        name, but each class that uses it does.
        """
        if scope not in self.declared_classes:
            return self
        paths = dict(self.file_type_paths)
        for name in {path.rpartition(".")[2] for path in self.declared_classes if "." in path}:
            path = self.resolve_type(name, scope)
            if path is not None and "." in path:
                paths[name] = path
            elif path is not None:
                paths.pop(name, None)  # A top-level class needs no path.
        return self if paths == self.file_type_paths else replace(self, file_type_paths=paths)

    def _member_type(self, owner: str, name: str) -> str | None:
        paths = (f"{current}.{name}" for current in self.type_hierarchy(owner))
        return next((path for path in paths if path in self.declared_classes), None)

    def missing_supertype(self, owner: str) -> bool:
        """Is part of this type's hierarchy declared outside the file?"""
        return any(None in self._supertype_paths(current) for current in self.type_hierarchy(owner))

    def lexical_field(self, containing: str, name: str) -> tuple[str, FieldSymbol, bool] | None:
        """Return the declaring type, field and whether it needs an enclosing instance."""
        owner = self.file_type_paths.get(containing, containing)
        enclosing = False
        while owner:
            for current in self.type_hierarchy(owner):
                for member in self.declared_classes[current].fields:
                    if member.name == name:
                        return current, member, enclosing and not member.is_static
            owner = owner.rpartition(".")[0]
            enclosing = True
        return None


@dataclass(frozen=True)
class NameScope:
    expression_aliases: dict[str, str] = field(default_factory=dict)
    static_field_aliases: dict[str, str] = field(default_factory=dict)
    param_names: set[str] = field(default_factory=set)
    local_names: set[str] = field(default_factory=set)
    class_fields: set[str] = field(default_factory=set)
    class_field_types: dict[str, str] = field(default_factory=dict)
    enclosing_class_fields: set[str] = field(default_factory=set)
    enclosing_class_field_types: dict[str, str] = field(default_factory=dict)
    outer_self_alias: str | None = None
    in_instance_method: bool = False
    in_method: bool = False
    containing_class_name: str | None = None
    nested_class_names: set[str] = field(default_factory=set)
    snake_case_fields: bool = True


class NameResolver:
    """Resolves the current deterministic subset of Java identifier bindings."""

    def __init__(self, bindings: FileNameBindings) -> None:
        self.bindings = bindings

    @classmethod
    def empty(cls) -> NameResolver:
        return cls(FileNameBindings())

    def exception_binding(
        self, java_type: str, cfg: TranslationConfig | None
    ) -> tuple[str, str | None]:
        """Resolve the same Java identity and Python mapping for extends, throw and catch."""
        identity = java_type
        imported = self.bindings.imported_types.get(java_type)
        if imported and imported.java_name:
            identity = imported.java_name
        elif (
            java_type in self.bindings.compilation_unit_types
            or java_type in self.bindings.file_type_paths
        ):
            # A declared project class can shadow an implicit java.lang exception.
            local = self.bindings.file_type_paths.get(java_type, java_type)
            identity = f"{self.bindings.package_name}.{local.replace('.', '$')}"
        if cfg is None:
            return identity, None
        mapped = cfg.effective_exception_map().get(identity)
        if mapped is None and java_type not in EXCEPTION_MAP:
            # Preserve explicit short project mappings for unqualified Java syntax.
            mapped = cfg.exception_map.get(java_type)
        return identity, mapped

    def resolve_identifier(self, raw_name: str, scope: NameScope) -> ResolvedName:
        if raw_name in scope.expression_aliases:
            return ResolvedName(
                raw_name=raw_name,
                python_name=scope.expression_aliases[raw_name],
                kind="expression_alias",
                reason="expression alias binding",
            )

        static_alias = scope.static_field_aliases.get(
            raw_name,
            self.bindings.static_field_aliases.get(raw_name),
        )
        if static_alias is not None:
            return ResolvedName(
                raw_name=raw_name,
                python_name=static_alias,
                kind="static_field_alias",
                is_static_value=True,
                reason="static field alias binding",
            )

        py_name = translate_field_name(raw_name, snake_case=scope.snake_case_fields)
        if raw_name in scope.param_names:
            return ResolvedName(
                raw_name=raw_name,
                python_name=py_name,
                kind="parameter",
                reason="parameter shadows type-like bindings",
            )
        if raw_name in scope.local_names:
            return ResolvedName(
                raw_name=raw_name,
                python_name=py_name,
                kind="local",
                reason="local shadows type-like bindings",
            )

        # An anonymous class can share the enclosing type's symbol table.
        # Keep its captured fields on the explicit outer receiver below.
        if raw_name in scope.class_field_types or (
            scope.in_method
            and not scope.outer_self_alias
            and scope.containing_class_name
            and self.bindings.lexical_field(scope.containing_class_name, raw_name)
        ):
            return ResolvedName(
                raw_name=raw_name,
                python_name=self._field_python_name(raw_name, py_name, scope),
                kind="field",
                reason="class field binding",
            )

        if (
            scope.outer_self_alias
            and scope.in_instance_method
            and raw_name in scope.enclosing_class_fields
            and raw_name not in scope.class_fields
        ):
            return ResolvedName(
                raw_name=raw_name,
                python_name=f"{scope.outer_self_alias}.{py_name}",
                kind="field",
                reason="enclosing instance field binding",
            )

        # A constant of a file-declared enum, brought into bare scope by a static
        # import (``import static Outer.Kind.*``), is reachable through its enum
        # (``Outer.Kind.DOT``) from a method body but is a class-body local inside the
        # enum itself, so only qualify in a method context.
        if scope.in_method:
            enum_path = self.bindings.enum_constant_paths.get(raw_name)
            if enum_path is not None:
                return ResolvedName(
                    raw_name=raw_name,
                    python_name=enum_path,
                    kind="enum_constant",
                    reason="file enum constant binding",
                )

        imported_type = self.bindings.imported_types.get(raw_name)
        if imported_type is not None:
            return ResolvedName(
                raw_name=raw_name,
                python_name=imported_type.python_name,
                kind="imported_type",
                import_line=imported_type.import_line,
                is_type_reference=True,
                reason=f"{imported_type.source} type binding",
            )

        # An all-caps name is a constant unless this file declares a nested type by that name.
        if raw_name[:1].isupper() and (
            not raw_name.isupper()
            or translate_class_name(raw_name) in self.bindings.file_type_paths
        ):
            class_name = translate_class_name(raw_name)
            # Nested types are reachable as bare locals inside a class body (where the
            # enclosing class name is not yet bound), so only qualify references that
            # appear inside a method body, where the bare name would be undefined.
            if scope.in_method:
                file_path = self.bindings.file_type_paths.get(class_name)
                if file_path is not None:
                    return ResolvedName(
                        raw_name=raw_name,
                        python_name=file_path,
                        kind="file_type",
                        is_type_reference=True,
                        reason="file-declared nested type binding",
                    )
            if class_name == scope.containing_class_name:
                return ResolvedName(
                    raw_name=raw_name,
                    python_name=class_name,
                    kind="containing_type",
                    is_type_reference=True,
                    reason="containing type binding",
                )
            if class_name in scope.nested_class_names:
                return ResolvedName(
                    raw_name=raw_name,
                    python_name=class_name,
                    kind="nested_type",
                    is_type_reference=True,
                    reason="nested type binding",
                )
            implicit_java_lang = (
                implicit_java_lang_type_policy(raw_name)
                if raw_name in IMPLICIT_JAVA_LANG_NO_IMPORT_TYPES
                else None
            )
            if implicit_java_lang is not None:
                return ResolvedName(
                    raw_name=raw_name,
                    python_name=implicit_java_lang.python_name,
                    kind="imported_type",
                    is_type_reference=True,
                    reason="implicit java.lang type binding",
                )
            if class_name in self.bindings.compilation_unit_types:
                return ResolvedName(
                    raw_name=raw_name,
                    python_name=class_name,
                    kind="compilation_unit_type",
                    is_type_reference=True,
                    reason="compilation-unit type binding",
                )
            if self.bindings.package_name:
                return ResolvedName(
                    raw_name=raw_name,
                    python_name=class_name,
                    kind="package_type",
                    import_line=(
                        f"from {self.bindings.package_name}.{class_name} import {class_name}"
                    ),
                    is_type_reference=True,
                    reason="same-package type fallback",
                )

        if raw_name in scope.class_fields and scope.in_instance_method:
            return ResolvedName(
                raw_name=raw_name,
                python_name=f"self.{py_name}",
                kind="field",
                reason="instance field fallback",
            )

        return ResolvedName(
            raw_name=raw_name,
            python_name=py_name,
            kind="unknown",
            reason="value-name fallback",
        )

    def _field_python_name(self, raw_name: str, py_name: str, scope: NameScope) -> str:
        if scope.in_instance_method and raw_name in scope.class_fields:
            return f"self.{py_name}"
        if (
            scope.in_method
            and raw_name not in scope.class_fields
            and scope.containing_class_name is not None
        ):
            containing = self.bindings.file_type_paths.get(
                scope.containing_class_name,
                scope.containing_class_name,
            )
            binding = self.bindings.lexical_field(containing, raw_name)
            if binding:
                owner, member, needs_outer = binding
                if member.is_static:
                    return f"{owner}.{py_name}"
                if scope.in_instance_method:
                    if needs_outer and scope.outer_self_alias:
                        return f"{scope.outer_self_alias}.{py_name}"
                    if not needs_outer:
                        return f"self.{py_name}"
            return f"{containing}.{py_name}"
        return py_name


def scope_from_context(ctx: TranslationContext) -> NameScope:
    return NameScope(
        expression_aliases=ctx.expression_aliases,
        static_field_aliases=ctx.static_field_aliases,
        param_names=ctx.param_names,
        local_names=ctx.local_names,
        class_fields=ctx.class_fields,
        class_field_types=ctx.class_field_types,
        enclosing_class_fields=ctx.enclosing_class_fields,
        enclosing_class_field_types=ctx.enclosing_class_field_types,
        outer_self_alias=ctx.outer_self_alias,
        in_instance_method=ctx.in_instance_method,
        in_method=ctx.in_method,
        containing_class_name=ctx.containing_class_name,
        nested_class_names=ctx.nested_class_names,
        snake_case_fields=ctx.cfg.snake_case_fields,
    )


def build_file_name_bindings(
    parsed: ParsedFile,
    symbols: FileSymbols,
    cfg: TranslationConfig,
    *,
    static_field_aliases: dict[str, str] | None = None,
    static_method_imports: dict[str, str] | None = None,
    wildcard_static_imports: dict[str, str] | None = None,
    declared_type_method_return_types: dict[str, dict[str, str]] | None = None,
) -> FileNameBindings:
    compilation_unit_types = {translate_class_name(cls.name) for cls in symbols.classes}
    file_type_paths, declared_classes = _file_type_index(symbols)
    concrete_type_paths, type_parameters, interface_names, literals = _file_declaration_index(
        parsed.root
    )
    java_type_imports: dict[str, str] = {}
    return FileNameBindings(
        package_name=symbols.package,
        imported_types=imported_type_bindings(parsed, cfg, java_names=java_type_imports),
        java_type_imports=java_type_imports,
        wildcard_packages=frozenset(
            java_import_name(node)
            for node in parsed.root.named_children
            if node.type == "import_declaration"
            and not is_static_import(node)
            and node.children_by_type("asterisk")
        ),
        compilation_unit_types=compilation_unit_types,
        file_type_paths=file_type_paths,
        concrete_type_paths=concrete_type_paths,
        compared_class_literals=literals,
        type_parameters=type_parameters,
        interface_names=interface_names,
        declared_classes=declared_classes,
        enum_constant_paths=_file_enum_constant_paths(parsed.root),
        wildcard_static_method_owners=_wildcard_static_method_owners(
            wildcard_static_imports or {},
            declared_type_method_return_types or {},
            file_type_paths,
            compilation_unit_types,
        ),
        static_field_aliases=dict(static_field_aliases or {}),
        static_method_imports=dict(static_method_imports or {}),
    )


def _wildcard_static_method_owners(
    wildcard_static_imports: dict[str, str],
    declared_type_method_return_types: dict[str, dict[str, str]],
    file_type_paths: dict[str, str],
    compilation_unit_types: set[str],
) -> dict[str, str]:
    """Map a wildcard-static-imported method name to its enclosing-qualified owner.

    ``import static Outer.Validators.*`` lets the source call ``nonNegative(...)`` bare.
    Most member contexts resolve this through their per-class wildcard maps, but some
    (merged/dispatched overload bodies) are built without them. Recording the owner at
    file scope — where the wildcard imports live — lets the call resolve in any context
    to ``Outer.Validators.non_negative(...)``. Only owners declared in this file are
    eligible; names that collide across owners are dropped so no owner is guessed.
    """
    owners: dict[str, str] = {}
    collisions: set[str] = set()
    for simple_owner in wildcard_static_imports:
        raw_owner = simple_owner.rsplit(".", 1)[-1]
        py_owner = translate_class_name(raw_owner)
        owner_path = file_type_paths.get(py_owner)
        if owner_path is None:
            if py_owner not in compilation_unit_types:
                continue
            owner_path = py_owner
        method_types = declared_type_method_return_types.get(py_owner)
        if method_types is None:
            method_types = declared_type_method_return_types.get(raw_owner, {})
        for java_method in method_types:
            if java_method in owners and owners[java_method] != owner_path:
                collisions.add(java_method)
            owners[java_method] = owner_path
    for name in collisions:
        owners.pop(name, None)
    return owners


def _file_declaration_index(
    root: JavaNode,
) -> tuple[
    dict[str, str],
    dict[tuple[str, str], set[str]],
    dict[str, tuple[str, ...]],
    frozenset[str],
]:
    """Index concrete paths, type parameters, direct interfaces and class literals.

    Classes, enums and records become ordinary Python classes, so ``isinstance`` agrees with
    Java. Interfaces and annotation types do not: they become protocols or decorators and
    ``implements`` is not emitted. A simple name is included only when every declaration
    of it in the file, local classes included, is the same concrete type.
    """
    paths_by_name: dict[str, set[str | None]] = {}
    type_parameters: dict[tuple[str, str], set[str]] = {}
    interface_names: dict[str, tuple[str, ...]] = {}
    literals: set[str] = set()

    def walk(node: JavaNode, prefix: str | None) -> None:
        for child in node.named_children:
            name_node = child.child_by_field("name")
            if child.type == "binary_expression":
                operands = [unwrap_parens(c) for c in child.named_children]
                if any(c.type == "class_literal" for c in operands) and any(
                    is_get_class_call(c) for c in operands
                ):
                    literals.update(
                        c.named_children[0].text
                        for c in operands
                        if c.type == "class_literal" and c.named_children
                    )
                walk(child, prefix)
            elif child.type in {"super_interfaces", "extends_interfaces"} and prefix:
                # Marker<Base> inherits Marker alone. The dependency graph also
                # tracks Base, but its nested types are not visible through Marker.
                interface_names[prefix] = tuple(
                    base.text.partition("<")[0]
                    for items in child.children_by_type("type_list")
                    for base in items.children_by_type(
                        "type_identifier", "scoped_type_identifier", "generic_type"
                    )
                )
            elif child.type == "type_parameters" and prefix:
                # The empty method name denotes the class's own type parameters.
                method = node.child_by_field("name") if node.type == "method_declaration" else None
                if method or node.type in _TYPE_DECLARATION_NODES:
                    key = (prefix, method.text if method else "")
                    type_parameters.setdefault(key, set()).update(type_parameter_names(node))
            elif child.type not in _TYPE_DECLARATION_NODES:
                # A class inside a method body has no path that outside code can use.
                walk(child, None if child.type in {"block", "constructor_body"} else prefix)
            elif name_node is not None:
                py_name = translate_class_name(name_node.text)
                path = None if prefix is None else f"{prefix}.{py_name}".lstrip(".")
                concrete = child.type not in _NON_CLASS_DECLARATION_NODES
                paths_by_name.setdefault(py_name, set()).add(path if concrete else None)
                walk(child, path)

    walk(root, "")
    result = {path: path for paths in paths_by_name.values() for path in paths if path}
    for name, paths in paths_by_name.items():
        only = next(iter(paths)) if len(paths) == 1 else None
        if only is None:
            result.pop(name, None)
        else:
            result[name] = only
    return result, type_parameters, interface_names, frozenset(literals)


def _file_type_index(symbols: FileSymbols) -> tuple[dict[str, str], dict[str, ClassSymbol]]:
    """Index nested type paths and all declared classes by their qualified Python path.

    Nested classes are not module globals in Python: a reference to ``Inner`` from
    anywhere other than its own class body resolves through the enclosing class
    (``Outer.Inner``), and it never needs a peer import because it lives in the same
    module as its encloser. This map records that enclosing-qualified path for every
    nested type so the resolver can qualify references and suppress bogus imports.

    Top-level types are excluded from the nested-name map: the project emits one module per
    top-level class, so their resolution (bare reference vs. ``from X import X``) is
    owned by the existing containing/package/compilation-unit handling. Simple names
    that collide across distinct paths are dropped so the resolver falls back rather
    than guessing a qualification.
    """
    paths: dict[str, str] = {}
    classes: dict[str, ClassSymbol] = {}
    collisions: set[str] = set()

    def walk(cls: ClassSymbol, prefix: str) -> None:
        py_name = translate_class_name(cls.name)
        qualified = f"{prefix}.{py_name}" if prefix else py_name
        classes[qualified] = cls
        if prefix:
            if py_name in paths and paths[py_name] != qualified:
                collisions.add(py_name)
            paths[py_name] = qualified
        for inner in cls.inner_classes:
            walk(inner, qualified)

    for cls in symbols.classes:
        walk(cls, "")
    for name in collisions:
        paths.pop(name, None)
    return paths, classes


def enclosing_type_path(node: JavaNode) -> str:
    """Return the Python path of the innermost type declaration around ``node``.

    The simple name alone cannot tell a nested ``Node`` from a top-level ``Node``.
    """
    names: list[str] = []
    current: Node | None = node.node
    while current is not None:
        if current.type in _TYPE_DECLARATION_NODES:
            name = JavaNode(current, node.source).child_by_field("name")
            if name is not None:
                names.insert(0, translate_class_name(name.text))
        current = current.parent
    return ".".join(names)


_TYPE_DECLARATION_NODES = frozenset(
    {
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
        "annotation_type_declaration",
    }
)
_NON_CLASS_DECLARATION_NODES = frozenset({"interface_declaration", "annotation_type_declaration"})


def file_type_path(node: JavaNode, name: str, bindings: FileNameBindings) -> str | None:
    """Return the path of the class of this file that a type name means at the node."""
    if has_local_type_before(node, name.partition(".")[0]):
        return None
    scope = enclosing_type_path(node)
    if node.type in _TYPE_DECLARATION_NODES:
        scope = scope.rpartition(".")[0]  # The header belongs to the scope around it.
    return bindings.resolve_type(name, scope)


def nested_type_path(node: JavaNode, name: str, bindings: FileNameBindings) -> str | None:
    """Like ``file_type_path``, but None for a top-level class, which needs no path."""
    path = file_type_path(node, name, bindings)
    return path if path is not None and "." in path else None


def has_local_type_before(node: JavaNode, name: str) -> bool:
    """Check enclosing blocks for a local type visible at this use site."""
    if "." in name:
        return False
    current = node.node
    while (parent := current.parent) is not None:
        if parent.type in {"block", "constructor_body", "switch_block_statement_group"}:
            sibling: Node | None = current  # A local class can also name itself.
            while sibling is not None:
                if sibling.type in _TYPE_DECLARATION_NODES:
                    declared = sibling.child_by_field_name("name")
                    if declared is not None and declared.text == name.encode():
                        return True
                sibling = sibling.prev_named_sibling
        current = parent
    return False


def _file_enum_constant_paths(root: JavaNode) -> dict[str, str]:
    """Map each file-declared enum constant's name to its enclosing-qualified path.

    A static import of an enum's constants (``import static Outer.Kind.*``) lets the
    Java source name them bare (``DOT``). In Python a constant is reached through its
    enum (``Outer.Kind.DOT``), so record that path for every enum constant declared in
    the file. Names that collide across enums are dropped so the resolver leaves them
    unqualified rather than guessing the wrong enum.
    """
    paths: dict[str, str] = {}
    collisions: set[str] = set()

    def nested_type_decls(body: JavaNode) -> list[JavaNode]:
        decls: list[JavaNode] = []
        for child in body.named_children:
            if child.type in _TYPE_DECLARATION_NODES:
                decls.append(child)
            elif child.type == "enum_body_declarations":
                decls.extend(c for c in child.named_children if c.type in _TYPE_DECLARATION_NODES)
        return decls

    def walk(type_node: JavaNode, prefix: str) -> None:
        name_node = type_node.child_by_field("name")
        if name_node is None:
            return
        qualified = translate_class_name(name_node.text)
        if prefix:
            qualified = f"{prefix}.{qualified}"
        body = type_node.child_by_field("body")
        if body is None:
            return
        if type_node.type == "enum_declaration":
            for child in body.named_children:
                if child.type != "enum_constant":
                    continue
                const_node = child.child_by_field("name")
                const_name = (
                    const_node.text
                    if const_node is not None
                    else child.text.split("(", 1)[0].strip()
                )
                const_path = f"{qualified}.{const_name}"
                if const_name in paths and paths[const_name] != const_path:
                    collisions.add(const_name)
                paths[const_name] = const_path
        for nested in nested_type_decls(body):
            walk(nested, qualified)

    for child in root.named_children:
        if child.type in _TYPE_DECLARATION_NODES:
            walk(child, "")
    for name in collisions:
        paths.pop(name, None)
    return paths


def imported_type_bindings(
    parsed: ParsedFile,
    cfg: TranslationConfig,
    *,
    java_names: dict[str, str] | None = None,
) -> dict[str, TypeBinding]:
    bindings: dict[str, TypeBinding] = {}
    for java_import in parsed.root.find_all("import_declaration"):
        if is_static_import(java_import):
            continue
        imported_name = java_import_name(java_import)
        if not imported_name:
            continue
        raw_name = imported_name.rsplit(".", 1)[-1]
        # A mapping that suppresses a Python import still shadows an implicit JDK type.
        if java_names is not None and not java_import.children_by_type("asterisk"):
            java_names[raw_name] = imported_name
        policy = java_import_policy(imported_name, cfg)
        if policy is not None:
            if policy.source == "import_map" and not policy.import_lines:
                continue
            import_line = (
                "\n".join(policy.import_lines)
                if policy.source in {"platform_placeholder", "external_placeholder"}
                else ""
            ) or None
            bindings[raw_name] = TypeBinding(
                raw_name=raw_name,
                java_name=imported_name,
                python_name=policy.python_name,
                import_line=import_line,
                source=policy.source,
            )
            continue
        py_name = translate_class_name(raw_name)
        package, _, _ = imported_name.rpartition(".")
        owner_package, _, owner_name = package.rpartition(".")
        if owner_package and owner_name[:1].isupper():
            owner_py_name = translate_class_name(owner_name)
            bindings[raw_name] = TypeBinding(
                raw_name=raw_name,
                java_name=imported_name,
                python_name=f"{owner_py_name}.{py_name}",
                import_line=f"from {owner_package}.{owner_py_name} import {owner_py_name}",
            )
            continue
        bindings[raw_name] = TypeBinding(
            raw_name=raw_name,
            java_name=imported_name,
            python_name=py_name,
            import_line=f"from {package}.{py_name} import {py_name}" if package else None,
        )
    return bindings


def python_binding_from_import_map(import_text: str) -> str | None:
    return _python_binding_from_import_map(import_text)


def java_import_name(node: JavaNode) -> str:
    for child in node.walk():
        if child.type in {"scoped_identifier", "identifier"}:
            return child.text
    return ""


def is_static_import(node: JavaNode) -> bool:
    return any(child.type == "static" for child in node.children)
