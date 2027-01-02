"""Member indexing, Javadoc, and static-dispatch helpers for class translation."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from tree_sitter import Node

from j2py.config.loader import TranslationConfig
from j2py.parse.java_ast import JavaNode
from j2py.translate.classes.model import TYPE_DECLARATION_NODES, _modifiers
from j2py.translate.comments import (
    is_comment,
    is_javadoc_comment,
    translate_comment,
    translate_javadoc_docstring,
)
from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
from j2py.translate.name_resolution import (
    _TYPE_DECLARATION_NODES,
    FileNameBindings,
    NameResolver,
    NameScope,
    enclosing_type_path,
    file_type_path,
)
from j2py.translate.node_utils import direct_children_by_type, first_child_by_type
from j2py.translate.rules.naming import translate_class_name, translate_method_name

_NodeKey = tuple[int, int, int, int, str]


def type_metadata_comment_lines(node: JavaNode, *, indent: str) -> list[str]:
    modifiers = _modifiers(node)
    lines: list[str] = []
    permits = permits_names(node)
    if "sealed" in modifiers:
        if permits:
            lines.append(f"{indent}# sealed: permits {', '.join(permits)}")
        else:
            lines.append(f"{indent}# sealed")
    if "non-sealed" in modifiers:
        lines.append(f"{indent}# non-sealed")
    if "final" in modifiers and node.type == "class_declaration":
        lines.append(f"{indent}# final")
    return lines


def sealed_type_alias_lines(
    node: JavaNode,
    body: JavaNode | None,
    class_name: str,
    *,
    indent: str,
) -> list[str]:
    permits = permits_names(node)
    if not permits or body is None:
        return []
    nested_names = direct_nested_type_names(body)
    if any(name not in nested_names for name in permits):
        return []
    alias = f"{class_name}Permitted"
    return [f"{indent}{alias} = {' | '.join(permits)}  # sealed permitted subclasses"]


def permits_names(node: JavaNode) -> list[str]:
    permits_node = first_child_by_type(node, "permits")
    if permits_node is None:
        return []
    names: list[str] = []
    for child in permits_node.walk():
        if child.type in {"type_identifier", "scoped_type_identifier", "identifier"}:
            names.append(translate_class_name(child.text))
    return names


def direct_nested_type_names(body: JavaNode) -> set[str]:
    names: set[str] = set()
    for child in direct_nested_type_declarations(body):
        type_name = type_name_of(node=child)
        if type_name is not None:
            names.add(type_name)
    return names


def direct_nested_type_declarations(body: JavaNode) -> Iterable[JavaNode]:
    return (child for child in body.named_children if child.type in TYPE_DECLARATION_NODES)


def iter_type_declarations(node: JavaNode) -> Iterable[JavaNode]:
    if node.type not in TYPE_DECLARATION_NODES:
        return
    yield node
    body = node.child_by_field("body")
    if body is None:
        return
    for child in direct_nested_type_declarations(body):
        yield from iter_type_declarations(child)


def iter_class_declarations(node: JavaNode) -> Iterable[JavaNode]:
    if node.type != "class_declaration":
        return
    yield node
    body = node.child_by_field("body")
    if body is None:
        return
    for child in direct_nested_type_declarations(body):
        yield from iter_class_declarations(child)


def nested_type_names_using_qualified_this(body: JavaNode | None) -> set[str]:
    if body is None:
        return set()
    names: set[str] = set()
    for child in body.named_children:
        if child.type != "class_declaration":
            continue
        type_name = type_name_of(node=child)
        if type_name is not None and uses_qualified_this(child):
            names.add(type_name)
    # A subclass needs the outer object too, to pass it to the superclass constructor.
    grown = True
    while grown:
        grown = False
        for child in body.named_children:
            type_name = type_name_of(node=child)
            if type_name and type_name not in names and _extends_sibling(child, names):
                names.add(type_name)
                grown = True
    return names


def _extends_sibling(node: JavaNode, siblings: set[str]) -> bool:
    """Is the superclass one of these classes from the same scope, and not ``Other.Base``?"""
    path = superclass_path(node)
    if path is None or path.rpartition(".")[2] not in siblings:
        return False
    scope = enclosing_type_path(node).rpartition(".")[0]
    return "." not in path or f".{scope}.{path.rpartition('.')[2]}".endswith(f".{path}")


def superclass_path(node: JavaNode) -> str | None:
    """Return the superclass as the source names it, without type arguments."""
    superclass = node.child_by_field("superclass")
    if node.type != "class_declaration" or superclass is None or not superclass.named_children:
        return None
    return superclass.named_children[0].text.partition("<")[0].strip()


SUPER_CALL = "        super().__init__("


def superclass_outer_argument(node: JavaNode) -> str:
    """Return the outer-object argument that the superclass constructor needs, if any."""
    declaration = _class_around(node)
    if declaration is None or not _extends_sibling(declaration, captured_siblings(declaration)):
        return ""
    return "_outer_self"


def own_outer_argument(node: JavaNode) -> str:
    """Return the outer-object argument that the other constructors of this class need."""
    declaration = _class_around(node)
    name = declaration.child_by_field("name") if declaration else None
    return _outer_argument(name.text, declaration) if declaration and name else ""


def own_class_path(node: JavaNode) -> str | None:
    """Return the name by which code can reach the class around it, or None for an enum.

    Python creates enum constants before the name of the enum exists. A local class
    has no enclosing path, because its name is a local variable.
    """
    current: Node | None = node.node
    names: list[str] = []
    while current is not None:
        if names and current.type in {"block", "constructor_body"}:
            break
        if not names and current.type == "enum_declaration":
            return None
        name = type_name_of(node=JavaNode(current, node.source))
        if name and current.type in _TYPE_DECLARATION_NODES:
            names.insert(0, name)
        current = current.parent
    return ".".join(names) or None


def _class_around(node: JavaNode) -> JavaNode | None:
    current = node.node
    while current.type != "class_declaration":
        if current.parent is None:
            return None
        current = current.parent
    return JavaNode(current, node.source)


def _outer_argument(name: str | None, declaration: JavaNode) -> str:
    return "_outer_self" if name in captured_siblings(declaration) else ""


def captured_siblings(node: JavaNode) -> set[str]:
    """Return the classes in the scope of this declaration that need the outer object."""
    parent = node.node.parent
    if parent is None:
        return set()
    return nested_type_names_using_qualified_this(JavaNode(parent, node.source))


def implicit_super_line(node: JavaNode) -> str:
    return f"{SUPER_CALL}{superclass_outer_argument(node)})"


def constructor_prologue(
    member: JavaNode, pre_body_lines: list[str] | None, ctx: TranslationContext
) -> list[str]:
    """Return the lines to write before a constructor body.

    Java runs the field initializers directly after the superclass constructor. If the
    body calls it, the initializers wait in ``ctx`` until that call is written.
    """
    lines = list(pre_body_lines or [])
    split = next((i for i, line in enumerate(lines) if line.startswith(SUPER_CALL)), None)
    body = member.child_by_field("body") or first_child_by_type(member, "constructor_body")
    if split is None or body is None:
        return lines
    call = first_child_by_type(body, "explicit_constructor_invocation")
    if call is None or not direct_children_by_type(call, "super"):
        return lines
    ctx.field_initializer_lines = lines[split + 1 :]
    return lines[:split]


def type_name_of(*, node: JavaNode) -> str | None:
    name_node = node.child_by_field("name")
    if name_node is None:
        return None
    return translate_class_name(name_node.text)


def uses_qualified_this(node: JavaNode) -> bool:
    if node.type == "field_access":
        children = node.named_children
        if (
            len(children) == 2
            and children[0].type
            in {"identifier", "type_identifier", "scoped_identifier", "scoped_type_identifier"}
            and children[1].type == "this"
        ):
            return True
    return any(uses_qualified_this(child) for child in node.named_children)


def references_enclosing_instance_fields(
    node: JavaNode,
    enclosing_fields: set[str],
    *,
    exclude_fields: set[str] | None = None,
) -> bool:
    """Return True when a class body references outer-instance fields by simple name."""
    if not enclosing_fields:
        return False
    excluded = exclude_fields or set()
    candidate_fields = enclosing_fields - excluded
    if not candidate_fields:
        return False

    class_scope_names = _direct_field_declaration_names(node)

    def has_simple_reference(current: JavaNode, declared_names: set[str]) -> bool:
        if current.type in {"method_declaration", "constructor_declaration"}:
            method_names = declared_names | _parameter_declaration_names(current)
            body = current.child_by_field("body") or first_child_by_type(
                current,
                "block",
                "constructor_body",
            )
            return body is not None and has_simple_reference(body, method_names)
        if current.type in {"block", "constructor_body"}:
            block_names = set(declared_names)
            for child in current.named_children:
                if has_simple_reference(child, block_names):
                    return True
                block_names.update(_local_names_declared_by_statement(child))
            return False
        if current.type == "local_variable_declaration":
            for child in current.named_children:
                if child.type != "variable_declarator":
                    continue
                value_node = child.child_by_field("value")
                if value_node is not None and has_simple_reference(value_node, declared_names):
                    return True
            return False
        if current.type == "enhanced_for_statement":
            name_node = current.child_by_field("name")
            value_node = current.child_by_field("value")
            body_node = current.child_by_field("body")
            if value_node is not None and has_simple_reference(value_node, declared_names):
                return True
            loop_names = set(declared_names)
            if name_node is not None:
                loop_names.add(name_node.text)
            return body_node is not None and has_simple_reference(body_node, loop_names)
        if current.type == "for_statement":
            init_node = current.child_by_field("init")
            condition_node = current.child_by_field("condition")
            update_node = current.child_by_field("update")
            body_node = current.child_by_field("body")
            loop_names = set(declared_names)
            if init_node is not None:
                if has_simple_reference(init_node, loop_names):
                    return True
                loop_names.update(_local_names_declared_by_statement(init_node))
            for part in (condition_node, update_node):
                if part is not None and has_simple_reference(part, loop_names):
                    return True
            return body_node is not None and has_simple_reference(body_node, loop_names)
        if current.type == "field_access":
            return any(
                has_simple_reference(child, declared_names) for child in current.named_children[:-1]
            )
        if current.type == "method_invocation":
            name_node = current.child_by_field("name")
            skipped = {node_key(name_node)} if name_node is not None else set()
            return any(
                has_simple_reference(child, declared_names)
                for child in current.named_children
                if node_key(child) not in skipped
            )
        if current.type in {
            "field_declaration",
            "variable_declarator",
            "formal_parameter",
            "catch_formal_parameter",
        }:
            name_node = current.child_by_field("name")
            skipped = {node_key(name_node)} if name_node is not None else set()
            return any(
                has_simple_reference(child, declared_names)
                for child in current.named_children
                if node_key(child) not in skipped
            )
        if current.type == "identifier":
            return current.text in candidate_fields and current.text not in declared_names
        return any(has_simple_reference(child, declared_names) for child in current.named_children)

    return has_simple_reference(node, class_scope_names)


def _direct_field_declaration_names(node: JavaNode) -> set[str]:
    names: set[str] = set()
    for member in node.named_children:
        if member.type != "field_declaration":
            continue
        for child in member.walk():
            if child.type == "variable_declarator":
                name_node = child.child_by_field("name")
                if name_node is not None:
                    names.add(name_node.text)
    return names


def _parameter_declaration_names(node: JavaNode) -> set[str]:
    names: set[str] = set()
    parameters = first_child_by_type(node, "formal_parameters")
    if parameters is None:
        return names
    for child in parameters.walk():
        if child.type == "formal_parameter":
            name_node = child.child_by_field("name")
            if name_node is not None:
                names.add(name_node.text)
    return names


def _local_names_declared_by_statement(node: JavaNode) -> set[str]:
    names: set[str] = set()
    if node.type != "local_variable_declaration":
        return names
    for child in node.named_children:
        if child.type != "variable_declarator":
            continue
        name_node = child.child_by_field("name")
        if name_node is not None:
            names.add(name_node.text)
    return names


def _superclass_type_node(superclass: JavaNode) -> JavaNode | None:
    """Return the type-name node of an ``extends`` clause.

    The superclass may be a bare ``type_identifier``/``scoped_type_identifier`` or a
    ``generic_type`` wrapper such as ``Pair<L, R>``. In the generic case the bare name
    lives one level down, so descend into it.
    """
    type_node = first_child_by_type(superclass, "type_identifier", "scoped_type_identifier")
    if type_node is not None:
        return type_node
    generic = first_child_by_type(superclass, "generic_type")
    if generic is not None:
        return first_child_by_type(generic, "type_identifier", "scoped_type_identifier")
    return None


def base_suffix(
    node: JavaNode,
    diagnostics: TranslationDiagnostics | None = None,
    *,
    cfg: TranslationConfig | None = None,
    resolver: NameResolver | None = None,
    scope: NameScope | None = None,
    extra_bases: list[str] | None = None,
) -> str:
    bases: list[str] = []

    def add_base(base: str) -> None:
        if base not in bases:
            bases.append(base)

    superclass = node.child_by_field("superclass")
    if superclass is not None:
        type_node = _superclass_type_node(superclass)
        if type_node is not None:
            add_base(_superclass_binding(node, type_node.text, diagnostics, cfg, resolver, scope))
    for base in extra_bases or []:
        add_base(base)
    if "abstract" in _modifiers(node):
        add_base("ABC")
    if not bases:
        return ""
    return f"({', '.join(bases)})"


def _superclass_binding(
    node: JavaNode,
    raw_name: str,
    diagnostics: TranslationDiagnostics | None,
    cfg: TranslationConfig | None,
    resolver: NameResolver | None,
    scope: NameScope | None,
) -> str:
    """Resolve the Python base-class name and request its import if needed.

    Reuses the deterministic type-reference resolution in
    :class:`~j2py.translate.name_resolution.NameResolver` (ADR 0016): an explicit Java
    import or configured import-map binding wins, then a same-package sibling import,
    falling back to a default-package module import. A superclass declared in the same
    compilation unit (and therefore the same Python module) needs no import. The
    ``translate_class_name`` fallback keeps a class name when no binding source resolves.
    """
    simple = raw_name.rsplit(".", 1)[-1]
    identity, configured = (resolver or NameResolver.empty()).exception_binding(raw_name, cfg)
    if identity in {"RuntimeException", "java.lang.RuntimeException"}:
        # The default RuntimeException -> Exception map is for catch/throw lowering.
        # Superclass binding uses the runtime shim so Throwable.getMessage survives.
        if configured is not None and configured != "Exception":
            return configured
        if diagnostics is not None:
            diagnostics.imports.need_line("from j2py_runtime import RuntimeException")
        return "RuntimeException"
    if configured is not None:
        return configured
    if resolver is None or scope is None:
        return translate_class_name(simple)
    if path := file_type_path(node, raw_name, resolver.bindings):
        reference = _header_reference(node, path, resolver.bindings)
        if reference is None and diagnostics is not None:
            diagnostics.record(
                node,
                supported=False,
                reason=f"superclass {path} does not exist yet when Python creates this class",
            )
        return reference or path
    head, _, rest = raw_name.partition(".")
    if rest and head[:1].isupper():
        owner = resolver.resolve_identifier(head, scope)
        if owner.is_type_reference:
            if diagnostics is not None and owner.import_line:
                diagnostics.imports.need_line(owner.import_line)
            return ".".join([owner.python_name, *map(translate_class_name, rest.split("."))])
    py_name = translate_class_name(simple)
    # A superclass declared in the same compilation unit shares the Python module, so it
    # needs no import. Check this before the resolver, whose same-package fallback would
    # otherwise emit a self-referential cross-module import.
    if py_name in resolver.bindings.compilation_unit_types:
        return py_name
    resolved = resolver.resolve_identifier(simple, scope)
    if not resolved.is_type_reference:
        return translate_class_name(simple)
    if diagnostics is not None and resolved.import_line:
        diagnostics.imports.need_line(resolved.import_line)
    return resolved.python_name


def _header_reference(node: JavaNode, path: str, bindings: FileNameBindings) -> str | None:
    """Return the name that reaches a class of this file in the header of another one.

    Python runs a class body from top to bottom. The header sees the finished classes
    of the module and of the body directly around it, but no other enclosing class.
    """
    outermost = node
    parent = node.node.parent
    while parent is not None:
        if parent.type in {"block", "constructor_body", "switch_block_statement_group"}:
            return path  # A method runs when all classes of the module exist.
        if parent.type in TYPE_DECLARATION_NODES:
            outermost = JavaNode(parent, node.source)
        parent = parent.parent
    scope = enclosing_type_path(node).rpartition(".")[0]
    if scope and path.startswith(f"{scope}."):
        local = path.removeprefix(f"{scope}.")
        return local if _written_before(node, local.partition(".")[0], bindings) else None
    return path if _written_before(outermost, path.partition(".")[0], bindings) else None


def _written_before(node: JavaNode, name: str, bindings: FileNameBindings) -> bool:
    if node.node.parent is None:
        return False
    for declaration in superclasses_first(JavaNode(node.node.parent, node.source), bindings):
        if declaration.node == node.node:
            return False
        if _python_type_name(declaration) == name:
            return True
    return False


def superclasses_first(parent: JavaNode, bindings: FileNameBindings) -> list[JavaNode]:
    """Return the types of one scope in Java order, but each superclass before its subclass."""
    declarations = [
        child for child in parent.named_children if child.type in TYPE_DECLARATION_NODES
    ]
    by_name = {_python_type_name(declaration): declaration for declaration in declarations}
    ordered: list[JavaNode] = []
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        visited.add(name)
        for needed in _superclass_scopes(by_name[name], bindings):
            if needed in by_name:
                visit(needed)
        ordered.append(by_name[name])

    for name in by_name:
        visit(name)
    return ordered


def _superclass_scopes(declaration: JavaNode, bindings: FileNameBindings) -> Iterator[str]:
    """Name the types of the same scope that hold a superclass used in this declaration."""
    scope = enclosing_type_path(declaration).rpartition(".")[0]
    prefix = f"{scope}." if scope else ""
    for inner in iter_type_declarations(declaration):
        superclass = inner.child_by_field("superclass")
        type_node = _superclass_type_node(superclass) if superclass is not None else None
        path = file_type_path(inner, type_node.text, bindings) if type_node is not None else None
        if path and path.startswith(prefix):
            yield path.removeprefix(prefix).partition(".")[0]


def _python_type_name(declaration: JavaNode) -> str:
    return translate_class_name(type_name_of(node=declaration) or "")


STATIC_INSTANCE_STATIC_SUFFIX = "_static"


def _member_java_parameter_count(member: JavaNode) -> int:
    params_node = member.child_by_field("parameters")
    if params_node is None:
        return 0
    return sum(1 for child in params_node.named_children if child.type == "formal_parameter")


def _member_translated_python_name(member: JavaNode, cfg: TranslationConfig) -> str:
    return translate_method_name(raw_member_name(member), snake_case=cfg.snake_case_methods)


def is_to_string_override(member: JavaNode) -> bool:
    """Whether a Java method declaration is an Object.toString() override."""
    return (
        member.type == "method_declaration"
        and raw_member_name(member) == "toString"
        and "static" not in _modifiers(member)
        and _member_java_parameter_count(member) == 0
    )


def group_has_to_string_override(group: list[JavaNode]) -> bool:
    return any(is_to_string_override(member) for member in group)


def to_string_dunder_wrapper(cfg: TranslationConfig) -> list[str]:
    method_name = translate_method_name("toString", snake_case=cfg.snake_case_methods)
    return [
        "",
        "    def __str__(self) -> str:",
        f"        return self.{method_name}()",
    ]


def equality_dunder_wrappers(
    group: list[JavaNode],
    members: list[JavaNode],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
) -> list[str]:
    """Let Python's ==, sets and dictionaries use equals and hashCode of a Java class."""
    lines: list[str] = []
    writes_hash = any(
        _overrides_object_method(member, "hashCode", ()) for member in members
    ) or _hides_inherited(members, "hashCode", ())
    if any(_overrides_object_method(member, "equals", ("Object",)) for member in group):
        name = translate_method_name("equals", snake_case=cfg.snake_case_methods)
        call = f"self.{name}(other)"
        if overloads_equals_of_object(group):
            # The overload dispatcher would choose equals(Key) for a Key at run time.
            call = _object_equals_call(group[0], cfg, diagnostics) or call
        lines += [
            "",
            _dunder_signature("__eq__", "other: object", "bool", cfg),
            f"        return {call}",
        ]
        if not writes_hash:
            # Python removes the inherited hash from a class that defines __eq__.
            lines += [
                "",
                _dunder_signature("__hash__", "", "int", cfg),
                "        return super().__hash__()",
            ]
    elif _hides_inherited(group, "equals", ("Object",)) and (
        object_equals := _object_equals_call(group[0], cfg, diagnostics)
    ):
        lines += [
            "",
            _dunder_signature("__eq__", "other: object", "bool", cfg),
            f"        return {object_equals}",
        ]
        if not writes_hash:
            lines += [
                "",
                _dunder_signature("__hash__", "", "int", cfg),
                "        return super().__hash__()",
            ]
    if any(_overrides_object_method(member, "hashCode", ()) for member in group):
        name = translate_method_name("hashCode", snake_case=cfg.snake_case_methods)
        lines += [
            "",
            _dunder_signature("__hash__", "", "int", cfg),
            f"        return self.{name}()",
        ]
    elif _hides_inherited(group, "hashCode", ()):
        diagnostics.imports.need_line("from j2py_runtime import _j2py_object_hash")
        lines += [
            "",
            _dunder_signature("__hash__", "", "int", cfg),
            "        return _j2py_object_hash(self)",
        ]
    return lines


def overloads_equals_of_object(group: list[JavaNode]) -> bool:
    """Does this group hold equals(Object) and another equals with one parameter?"""
    return (
        any(_overrides_object_method(member, "equals", ("Object",)) for member in group)
        and sum(_has_one_parameter(member) for member in group) > 1
    )


def overloads_object_method(group: list[JavaNode]) -> bool:
    """Does this group hold equals(Object) or hashCode() and another method of that name?"""
    return len(group) > 1 and any(
        _overrides_object_method(member, "equals", ("Object",))
        or _overrides_object_method(member, "hashCode", ())
        for member in group
    )


def _hides_inherited(group: list[JavaNode], name: str, parameters: tuple[str, ...]) -> bool:
    """In Python, equals(Sub) in a subclass replaces the inherited equals(Object)."""
    if any(_overrides_object_method(member, name, parameters) for member in group):
        return False
    member = next(
        (
            member
            for member in group
            if member.type == "method_declaration" and raw_member_name(member) == name
        ),
        None,
    )
    body = member.node.parent if member is not None else None
    owner = body.parent if body is not None else None
    if member is None or owner is None:
        return False
    return owner.type == "object_creation_expression" or (
        owner.child_by_field_name("superclass") is not None
    )


def _object_equals_call(
    member: JavaNode, cfg: TranslationConfig, diagnostics: TranslationDiagnostics
) -> str | None:
    if not cfg.emit_type_hints:
        diagnostics.warn(
            member, reason="without type hints, == can call an equals overload; verify equality"
        )
        return None
    diagnostics.imports.need_line("from j2py_runtime import _j2py_object_equals")
    return "_j2py_object_equals(self, other)"


def _dunder_signature(name: str, parameter: str, result: str, cfg: TranslationConfig) -> str:
    if not cfg.emit_type_hints:
        parameter, result = parameter.partition(":")[0], ""
    arguments = f"self, {parameter}" if parameter else "self"
    return f"    def {name}({arguments}){f' -> {result}' if result else ''}:"


def _has_one_parameter(member: JavaNode) -> bool:
    node = member.child_by_field("parameters")
    return (
        node is not None
        and len(direct_children_by_type(node, "formal_parameter")) == 1
        and not direct_children_by_type(node, "spread_parameter")
    )


def _overrides_object_method(member: JavaNode, name: str, parameters: tuple[str, ...]) -> bool:
    if (
        member.type != "method_declaration"
        or raw_member_name(member) != name
        or "static" in _modifiers(member)
    ):
        return False
    node = member.child_by_field("parameters")
    if node is not None and direct_children_by_type(node, "spread_parameter"):
        return False
    declared = direct_children_by_type(node, "formal_parameter") if node is not None else []
    if any(parameter.child_by_field("dimensions") for parameter in declared):
        return False  # equals(Object o[]) takes an array
    types = [parameter.child_by_field("type") for parameter in declared]
    names = tuple(t.text.removeprefix("java.lang.") for t in types if t is not None)
    if "Object" in names and any(t.text == "Object" for t in types if t is not None):
        return names == parameters and not _replaces_java_object(member)
    return names == parameters


def _replaces_java_object(member: JavaNode) -> bool:
    """Does the file declare or import its own class called Object?"""
    root = member.node
    while root.parent is not None:
        root = root.parent
    source = JavaNode(root, member.source)
    declared = (node.child_by_field("name") for node in source.find_all(*TYPE_DECLARATION_NODES))
    if any(name is not None and name.text == "Object" for name in declared):
        return True
    imports = (node.text.rstrip("; ") for node in source.find_all("import_declaration"))
    return any(n.endswith(".Object") and not n.endswith("java.lang.Object") for n in imports)


def static_instance_collision_python_names(
    members: Iterable[JavaNode],
    cfg: TranslationConfig,
) -> frozenset[str]:
    """Python names shared by both static and instance Java overload members."""
    grouped: dict[str, list[JavaNode]] = {}
    for member in members:
        if member.type != "method_declaration":
            continue
        name = _member_translated_python_name(member, cfg)
        grouped.setdefault(name, []).append(member)
    collisions: set[str] = set()
    for name, group in grouped.items():
        if len(group) < 2:
            continue
        has_static = any("static" in _modifiers(item) for item in group)
        has_instance = any("static" not in _modifiers(item) for item in group)
        if has_static and has_instance:
            collisions.add(name)
    return frozenset(collisions)


def static_instance_collision_static_python_name(canonical_name: str) -> str:
    """Rename static overload members when an instance overload shares the name."""
    return f"{canonical_name}{STATIC_INSTANCE_STATIC_SUFFIX}"


def static_instance_collision_static_aliases(
    members: Iterable[JavaNode],
    cfg: TranslationConfig,
) -> dict[str, str]:
    """Map canonical Python method names to emitted static overload names."""
    return {
        name: static_instance_collision_static_python_name(name)
        for name in static_instance_collision_python_names(members, cfg)
    }


def static_instance_collision_zero_arg_names(
    members: Iterable[JavaNode],
    cfg: TranslationConfig,
) -> tuple[frozenset[str], frozenset[str]]:
    """Return collision names with a zero-parameter overload on each side."""
    grouped: dict[str, list[JavaNode]] = {}
    for member in members:
        if member.type != "method_declaration":
            continue
        name = _member_translated_python_name(member, cfg)
        grouped.setdefault(name, []).append(member)

    instance_zero: set[str] = set()
    static_zero: set[str] = set()
    for name, group in grouped.items():
        if len(group) < 2:
            continue
        static_members = [item for item in group if "static" in _modifiers(item)]
        instance_members = [item for item in group if "static" not in _modifiers(item)]
        if not static_members or not instance_members:
            continue
        if any(_member_java_parameter_count(item) == 0 for item in static_members):
            static_zero.add(name)
        if any(_member_java_parameter_count(item) == 0 for item in instance_members):
            instance_zero.add(name)
    return frozenset(instance_zero), frozenset(static_zero)


def member_method_names(members: Iterable[JavaNode], cfg: TranslationConfig) -> set[str]:
    return {_member_translated_python_name(member, cfg) for member in members}


def member_static_method_names(members: Iterable[JavaNode], cfg: TranslationConfig) -> set[str]:
    collisions = static_instance_collision_python_names(members, cfg)
    names: set[str] = set()
    for member in members:
        if member.type != "method_declaration" or "static" not in _modifiers(member):
            continue
        py_name = _member_translated_python_name(member, cfg)
        if py_name in collisions:
            names.add(static_instance_collision_static_python_name(py_name))
        else:
            names.add(py_name)
    return names


def _method_and_constructor_members(body: JavaNode | None) -> list[JavaNode]:
    if body is None:
        return []
    return [
        child
        for child in body.named_children
        if child.type in {"constructor_declaration", "method_declaration"}
    ]


def collect_file_class_static_methods(
    root: JavaNode,
    cfg: TranslationConfig,
) -> dict[str, set[str]]:
    """Map translated class name to static method names declared in that class."""
    result: dict[str, set[str]] = {}

    for child in root.named_children:
        for node in iter_class_declarations(child):
            name_node = node.child_by_field("name")
            if name_node is None:
                continue
            py_name = translate_class_name(name_node.text)
            body = node.child_by_field("body")
            members = _method_and_constructor_members(body)
            names = member_static_method_names(members, cfg)
            result[py_name] = names
            result[enclosing_type_path(node)] = names
    return result


def collect_file_class_static_instance_aliases(
    root: JavaNode,
    cfg: TranslationConfig,
) -> dict[str, dict[str, str]]:
    """Map translated class name to static/instance collision rename aliases."""
    result: dict[str, dict[str, str]] = {}

    for child in root.named_children:
        for node in iter_class_declarations(child):
            name_node = node.child_by_field("name")
            if name_node is None:
                continue
            py_name = translate_class_name(name_node.text)
            body = node.child_by_field("body")
            members = _method_and_constructor_members(body)
            aliases = static_instance_collision_static_aliases(members, cfg)
            if aliases:
                result[py_name] = aliases
                result[enclosing_type_path(node)] = aliases
    return result


def collect_file_class_declarations(root: JavaNode) -> dict[str, JavaNode]:
    """Map translated class name to class declaration nodes in one compilation unit."""
    result: dict[str, JavaNode] = {}

    for child in root.named_children:
        for node in iter_class_declarations(child):
            name_node = node.child_by_field("name")
            if name_node is None:
                continue
            result[translate_class_name(name_node.text)] = node
            result[enclosing_type_path(node)] = node
    return result


def merge_class_static_method_indexes(
    *indexes: dict[str, set[str]],
) -> dict[str, set[str]]:
    """Merge per-class static-method indexes (later indexes override earlier ones)."""
    merged: dict[str, set[str]] = {}
    for index in indexes:
        merged.update(index)
    return merged


def merge_class_static_instance_alias_indexes(
    *indexes: dict[str, dict[str, str]],
) -> dict[str, dict[str, str]]:
    """Merge per-class static/instance collision alias maps."""
    merged: dict[str, dict[str, str]] = {}
    for index in indexes:
        merged.update(index)
    return merged


def merge_class_declaration_indexes(
    *indexes: dict[str, JavaNode],
) -> dict[str, JavaNode]:
    """Merge per-class declaration nodes from multiple compilation units."""
    merged: dict[str, JavaNode] = {}
    for index in indexes:
        merged.update(index)
    return merged


def _inherited_from_file_superclasses(
    node: JavaNode,
    file_class_static_methods: dict[str, set[str]],
    file_class_static_instance_aliases: dict[str, dict[str, str]],
    file_class_declarations: dict[str, JavaNode],
    bindings: FileNameBindings,
) -> tuple[dict[str, str], dict[str, str]]:
    """Collect inherited static dispatch and collision aliases across ``extends``."""
    dispatch: dict[str, str] = {}
    aliases: dict[str, str] = {}
    current: JavaNode | None = node
    seen: set[str] = set()
    while current is not None:
        super_py = _superclass_key(current, bindings if _same_file(current, node) else None)
        if super_py is None or super_py in seen:
            break
        seen.add(super_py)
        for method in file_class_static_methods.get(super_py, set()):
            dispatch.setdefault(method, super_py)
        for canonical, static_name in file_class_static_instance_aliases.get(super_py, {}).items():
            aliases.setdefault(canonical, static_name)
            dispatch.setdefault(canonical, super_py)
        current = file_class_declarations.get(super_py)
    return dispatch, aliases


def _superclass_key(node: JavaNode, bindings: FileNameBindings | None) -> str | None:
    """Return the path of the superclass, or its simple name if another file declares it."""
    superclass = node.child_by_field("superclass")
    type_node = _superclass_type_node(superclass) if superclass is not None else None
    if type_node is None:
        return None
    path = file_type_path(node, type_node.text, bindings) if bindings is not None else None
    return path or translate_class_name(type_node.text.rsplit(".", 1)[-1])


def _same_file(node: JavaNode, other: JavaNode) -> bool:
    return node.source is other.source or node.source == other.source


def inherited_static_dispatch(
    node: JavaNode,
    file_class_static_methods: dict[str, set[str]],
    file_class_static_instance_aliases: dict[str, dict[str, str]],
    file_class_declarations: dict[str, JavaNode],
    cfg: TranslationConfig,
    bindings: FileNameBindings,
) -> dict[str, str]:
    del cfg
    dispatch, _ = _inherited_from_file_superclasses(
        node,
        file_class_static_methods,
        file_class_static_instance_aliases,
        file_class_declarations,
        bindings,
    )
    return dispatch


def inherited_static_instance_static_aliases(
    node: JavaNode,
    file_class_static_instance_aliases: dict[str, dict[str, str]],
    file_class_declarations: dict[str, JavaNode],
    cfg: TranslationConfig,
    bindings: FileNameBindings,
) -> dict[str, str]:
    del cfg
    _, aliases = _inherited_from_file_superclasses(
        node,
        {},
        file_class_static_instance_aliases,
        file_class_declarations,
        bindings,
    )
    return aliases


def inherited_static_instance_zero_arg_names(
    node: JavaNode,
    file_class_declarations: dict[str, JavaNode],
    cfg: TranslationConfig,
    bindings: FileNameBindings,
) -> tuple[frozenset[str], frozenset[str]]:
    """Collect inherited zero-argument collision metadata across ``extends``."""
    instance_zero: set[str] = set()
    static_zero: set[str] = set()
    current: JavaNode | None = node
    seen: set[str] = set()
    while current is not None:
        super_py = _superclass_key(current, bindings if _same_file(current, node) else None)
        if super_py is None or super_py in seen:
            break
        seen.add(super_py)
        parent_node = file_class_declarations.get(super_py)
        if parent_node is not None:
            body = parent_node.child_by_field("body")
            members = _method_and_constructor_members(body)
            parent_instance_zero, parent_static_zero = static_instance_collision_zero_arg_names(
                members,
                cfg,
            )
            instance_zero.update(parent_instance_zero)
            static_zero.update(parent_static_zero)
        current = parent_node
    return frozenset(instance_zero), frozenset(static_zero)


def enclosing_static_dispatch_for_nested_types(
    *,
    class_name: str,
    class_static_methods: set[str],
    enclosing_static_dispatch: dict[str, str],
) -> dict[str, str]:
    dispatch = dict(enclosing_static_dispatch)
    for method in class_static_methods:
        dispatch[method] = class_name
    return dispatch


def raw_member_name(member: JavaNode) -> str:
    if member.type == "constructor_declaration":
        return "__init__"
    name_node = member.child_by_field("name")
    return name_node.text if name_node is not None else "unknown"


def member_groups(members: list[JavaNode]) -> list[list[JavaNode]]:
    order: list[str] = []
    groups: dict[str, list[JavaNode]] = {}
    for member in members:
        name = member_python_name(member)
        if name not in groups:
            order.append(name)
            groups[name] = []
        groups[name].append(member)
    return [groups[name] for name in order]


def member_python_name(member: JavaNode) -> str:
    if member.type == "constructor_declaration":
        return "__init__"
    name_node = member.child_by_field("name")
    raw_name = name_node.text if name_node is not None else "unknown"
    return translate_method_name(raw_name)


def node_key(node: JavaNode) -> _NodeKey:
    location = node.location
    return (
        location.line,
        location.column,
        location.end_line,
        location.end_column,
        node.type,
    )


def member_docstrings(body: JavaNode | None, cfg: TranslationConfig) -> dict[_NodeKey, list[str]]:
    if body is None:
        return {}
    docstrings: dict[_NodeKey, list[str]] = {}
    pending: list[str] | None = None
    for child in body.named_children:
        if is_javadoc_comment(child):
            pending = javadoc_docstring(child, cfg, indent="        ")
            continue
        if child.type in {"constructor_declaration", "method_declaration"}:
            if pending:
                docstrings[node_key(child)] = pending
            pending = None
            continue
        if not is_comment(child):
            pending = None
    return docstrings


def docstring_for_group(
    group: list[JavaNode],
    docstrings: dict[_NodeKey, list[str]],
) -> list[str] | None:
    for member in reversed(group):
        docstring = docstrings.get(node_key(member))
        if docstring:
            return docstring
    return None


def javadoc_docstring(
    node: JavaNode,
    cfg: TranslationConfig,
    *,
    indent: str,
) -> list[str] | None:
    if not cfg.emit_line_comments:
        return None
    if not cfg.emit_docstrings:
        return translate_comment(node, indent=indent)
    return translate_javadoc_docstring(node, indent=indent)
