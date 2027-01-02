"""The order in which Python creates the classes of one file (ADR 0043)."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import replace

from j2py.parse.java_ast import JavaNode
from j2py.translate.classes.members import (
    direct_nested_type_declarations,
    iter_type_declarations,
    superclass_type_node,
    type_name_of,
)
from j2py.translate.classes.model import TYPE_DECLARATION_NODES
from j2py.translate.diagnostics import MovedClass
from j2py.translate.name_resolution import FileNameBindings, enclosing_type_path, file_type_path
from j2py.translate.rules.naming import translate_class_name


def with_moved_types(root: JavaNode, bindings: FileNameBindings) -> FileNameBindings:
    """Record which nested classes Python can only create after their outermost class."""
    moved: list[str] = []
    for outermost in root.named_children:
        if outermost.type in TYPE_DECLARATION_NODES:
            moved.extend(_moved_types(outermost, bindings))
    return replace(bindings, moved_types=tuple(moved)) if moved else bindings


def _moved_types(outermost: JavaNode, bindings: FileNameBindings) -> list[str]:
    root = enclosing_type_path(outermost)
    nested: dict[str, tuple[JavaNode, str]] = {}
    for declaration in iter_type_declarations(outermost):
        superclass = _superclass_path(declaration, bindings)
        path = enclosing_type_path(declaration)
        if path != root and superclass is not None and superclass.partition(".")[0] == root:
            nested[path] = (declaration, superclass)

    needs: dict[str, set[str]] = {}

    def created_before(needed: str, path: str) -> bool:
        seen: set[str] = set()
        pending = [path]
        while pending:
            for earlier in needs.get(pending.pop(), set()) - seen:
                if earlier == needed:
                    return True
                seen.add(earlier)
                pending.append(earlier)
        return False

    changed = True
    while changed:
        changed = False
        for path, (declaration, superclass) in nested.items():
            around = _unit(path.rpartition(".")[0], needs)
            needed = _unit(superclass, needs)
            if path in needs:
                needs[path] = {around, needed}
            elif not (
                _sibling_reference(declaration, superclass, bindings, needs) is not None
                if needed == around
                else created_before(needed, around)
            ):
                needs[path] = {around, needed}
                changed = True

    ordered: list[str] = []
    waiting = [path for path in nested if path in needs]
    while ready := next((path for path in waiting if needs[path] <= {"", *ordered}), None):
        ordered.append(ready)
        waiting.remove(ready)
    return ordered


def _unit(path: str, moved: Collection[str]) -> str:
    """Return the moved class whose text holds the path, or "" for the outermost class."""
    while path and path not in moved:
        path = path.rpartition(".")[0]
    return path


def header_reference(node: JavaNode, path: str, bindings: FileNameBindings) -> str | None:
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
    own_path = enclosing_type_path(node)
    if own_path in bindings.moved_types:
        return path
    moved = bindings.moved_types
    if (local := _sibling_reference(node, path, bindings, moved)) is not None:
        return local
    top_level = path.partition(".")[0]
    if top_level == own_path.partition(".")[0]:
        # A class that stays in a moved class can use everything created before that one.
        return path if any(own_path.startswith(f"{unit}.") for unit in moved) else None
    return path if _written_before(outermost, top_level, bindings, ()) else None


def _sibling_reference(
    node: JavaNode, path: str, bindings: FileNameBindings, moved: Collection[str]
) -> str | None:
    """Return the name of a class that the body around the header has already created."""
    scope = enclosing_type_path(node).rpartition(".")[0]
    if not scope or not path.startswith(f"{scope}."):
        return None
    if _unit(path, moved) != _unit(scope, moved):
        return None
    local = path.removeprefix(f"{scope}.")
    return local if _written_before(node, local.partition(".")[0], bindings, moved) else None


def _written_before(
    node: JavaNode, name: str, bindings: FileNameBindings, moved: Collection[str]
) -> bool:
    if node.node.parent is None:
        return False
    for declaration in superclasses_first(JavaNode(node.node.parent, node.source), bindings, moved):
        if declaration.node == node.node:
            return False
        if _python_type_name(declaration) == name:
            return True
    return False


def superclasses_first(
    parent: JavaNode, bindings: FileNameBindings, moved: Collection[str] = ()
) -> list[JavaNode]:
    """Return the types of one scope in Java order, but each superclass before its subclass.

    Classes that move out of the scope keep their place in the list and need nothing.
    """
    by_name = {
        _python_type_name(declaration): declaration
        for declaration in direct_nested_type_declarations(parent)
    }
    ordered: list[JavaNode] = []
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        visited.add(name)
        for needed in _superclass_scopes(by_name[name], bindings, moved):
            if needed in by_name:
                visit(needed)
        ordered.append(by_name[name])

    for name in by_name:
        visit(name)
    return ordered


def _superclass_scopes(
    declaration: JavaNode, bindings: FileNameBindings, moved: Collection[str]
) -> Iterator[str]:
    """Name the types of the same scope that hold a superclass used in this declaration."""
    scope = enclosing_type_path(declaration).rpartition(".")[0]
    prefix = f"{scope}." if scope else ""
    for inner in iter_type_declarations(declaration):
        if enclosing_type_path(inner) in moved:
            continue
        path = _superclass_path(inner, bindings)
        if path and path.startswith(prefix):
            yield path.removeprefix(prefix).partition(".")[0]


def _superclass_path(declaration: JavaNode, bindings: FileNameBindings) -> str | None:
    superclass = declaration.child_by_field("superclass")
    type_node = superclass_type_node(superclass) if superclass is not None else None
    if type_node is None:
        return None
    return file_type_path(declaration, type_node.text, bindings)


def _python_type_name(declaration: JavaNode) -> str:
    return translate_class_name(type_name_of(node=declaration) or "")


def moved_class(path: str, lines: list[str]) -> MovedClass:
    """Turn the lines of a nested class into a class that the module creates."""
    owner, _, name = path.rpartition(".")
    module_name = f"_{path.replace('.', '_')}"
    header = next(i for i, line in enumerate(lines) if re.match(rf"class {name}\b", line))
    renamed = f"class {module_name}{lines[header].removeprefix(f'class {name}')}"
    return MovedClass(
        path=path,
        lines=[
            *lines[:header],
            renamed,
            *lines[header + 1 :],
            "",
            "",
            f'{module_name}.__name__, {module_name}.__qualname__ = "{name}", "{path}"',
            f"{owner}.{name} = {module_name}",
        ],
    )
