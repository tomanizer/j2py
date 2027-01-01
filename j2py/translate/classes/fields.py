"""Field extraction and field-initializer emission for class translation."""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import TypeVar, cast

from j2py.config.loader import TranslationConfig
from j2py.framework import FrameworkTransformResult
from j2py.parse.java_ast import JavaNode
from j2py.translate.annotation_emit import annotation_comment_lines, record_annotation_diagnostics
from j2py.translate.annotation_types import bind_annotation_type_names
from j2py.translate.classes.members import (
    implicit_super_line,
    iter_type_declarations,
    superclass_path,
)
from j2py.translate.classes.model import TYPE_DECLARATION_NODES, FieldInfo, _modifiers
from j2py.translate.comments import is_comment, is_javadoc_comment, translate_comment
from j2py.translate.diagnostics import (
    DeferredStaticField,
    TranslationContext,
    TranslationDiagnostics,
)
from j2py.translate.expr.facade import translate_expression
from j2py.translate.expr.lambdas import is_class_literal_reference
from j2py.translate.framework_dispatch import (
    ValueField,
    bean_validation_field,
    is_required_field,
    resolve_field,
    spring_value_comment_lines,
    spring_value_field,
    sqlalchemy_model_field_lines,
)
from j2py.translate.name_resolution import NameResolver, enclosing_type_path
from j2py.translate.node_utils import (
    first_child_by_type,
    null_argument_names,
    reindent_helper_lines,
    unwrap_parens,
)
from j2py.translate.rules.naming import translate_class_name, translate_field_name
from j2py.translate.rules.types import java_default_value, translate_type
from j2py.translate.stmt.facade import translate_body

_T = TypeVar("_T")
_SUPPORTED_FIELD_CONTAINER_MEMBERS = frozenset(
    {
        "field_declaration",
        "constructor_declaration",
        "method_declaration",
        "static_initializer",
        "block",
        *TYPE_DECLARATION_NODES,
    }
)


def _class_fields(class_node: JavaNode, cfg: TranslationConfig) -> list[FieldInfo]:
    body = class_node.child_by_field("body")
    if body is None:
        return []

    fields: list[FieldInfo] = []
    for child in body.named_children:
        if child.type == "field_declaration":
            fields.extend(field_infos_from_declaration(child, cfg))
    return fields


def field_infos_from_declaration(node: JavaNode, cfg: TranslationConfig) -> list[FieldInfo]:
    """Extract field metadata from a single ``field_declaration`` node."""
    if node.type != "field_declaration":
        return []

    type_node = node.child_by_field("type")
    java_type = type_node.text if type_node is not None else "Object"
    modifiers = _modifiers(node)
    fields: list[FieldInfo] = []
    for declarator in node.find_all("variable_declarator"):
        name_node = declarator.child_by_field("name")
        if name_node is None:
            continue
        fields.append(
            FieldInfo(
                node=node,
                name=name_node.text,
                py_name=translate_field_name(
                    name_node.text,
                    snake_case=cfg.snake_case_fields,
                ),
                java_type=java_type,
                py_type=translate_type(java_type, cfg),
                is_static="static" in modifiers,
                initializer=declarator.child_by_field("value"),
            ),
        )
    return fields


def _constructor_assigned_fields(class_node: JavaNode) -> set[str]:
    body = class_node.child_by_field("body")
    if body is None:
        return set()

    assigned: set[str] = set()
    for member in body.named_children:
        if member.type != "constructor_declaration":
            continue
        constructor_body = member.child_by_field("body") or first_child_by_type(
            member,
            "constructor_body",
        )
        if constructor_body is None:
            continue
        for assignment in constructor_body.find_all("assignment_expression"):
            children = assignment.named_children
            if not children:
                continue
            field_name = _this_field_name(children[0])
            if field_name is not None:
                assigned.add(field_name)
    return assigned


def _final_constructor_fields(class_node: JavaNode, fields: list[FieldInfo]) -> dict[str, bool]:
    """Map final fields that need no default to whether a constructor can give them null.

    Java assigns a blank final field exactly once. Its default is visible only if other
    code can use the object first, so such fields keep the default.
    """
    body = class_node.child_by_field("body")
    if body is None or class_node.child_by_field("superclass") is not None:
        return {}
    blank = {
        field.name
        for field in fields
        if not field.is_static and field.initializer is None and "final" in _modifiers(field.node)
    }
    result: dict[str, bool] = {}
    for member in body.named_children:
        if member.type in {"field_declaration", "block"}:
            if "static" not in _modifiers(member) and _uses_object(member):
                return {}
        elif member.type == "constructor_declaration":
            constructor_body = member.child_by_field("body") or first_child_by_type(
                member, "constructor_body"
            )
            if constructor_body is None:
                return {}
            local_names = {
                name.text
                for node_type in ("formal_parameter", "spread_parameter", "variable_declarator")
                for node in member.find_all(node_type)
                if (name := node.child_by_field("name")) is not None
            }
            nullable = null_argument_names(member)
            used = False
            for statement in constructor_body.named_children:
                used = used or _uses_object(statement)
                for assignment in statement.find_all("assignment_expression"):
                    left = assignment.child_by_field("left")
                    right = assignment.child_by_field("right")
                    if left is None or right is None:
                        continue
                    target = _this_field_name(left)
                    if (
                        target is None
                        and left.type == "identifier"
                        and left.text not in local_names
                    ):
                        target = left.text
                    if target is None or target not in blank:
                        continue
                    if used:
                        blank.discard(target)
                        result.pop(target, None)
                    else:
                        result[target] = result.get(target, False) or _can_be_null(right, nullable)
    return result


_CONSTANT_TYPES = frozenset(
    {"boolean", "byte", "char", "double", "float", "int", "long", "short", "String"}
)
_CONSTANT_OPERATIONS = frozenset(
    {"binary_expression", "parenthesized_expression", "ternary_expression", "unary_expression"}
)


def _is_constant(field: FieldInfo) -> bool:
    """Java inlines a constant variable, so no code sees its default (JLS 4.12.4)."""
    return (
        field.initializer is not None
        and "final" in _modifiers(field.node)
        and field.java_type.removeprefix("java.lang.") in _CONSTANT_TYPES
        and _is_constant_expression(field.initializer, frozenset({field.name}))
    )


def _is_constant_expression(node: JavaNode, seen: frozenset[str]) -> bool:
    if node.type in {"true", "false"}:
        return True
    if node.type.endswith("_literal"):
        return node.type not in {"null_literal", "class_literal"}
    if node.type in _CONSTANT_OPERATIONS:
        return all(_is_constant_expression(child, seen) for child in node.named_children)
    if node.type == "cast_expression":
        target = node.child_by_field("type")
        value = node.child_by_field("value")
        return (
            target is not None
            and target.text in _CONSTANT_TYPES
            and value is not None
            and _is_constant_expression(value, seen)
        )
    return (
        node.type == "identifier"
        and node.text not in seen
        and _names_constant(node, seen | {node.text})
    )


def _names_constant(name: JavaNode, seen: frozenset[str]) -> bool:
    """Find the field of a surrounding class that a name in an initializer refers to."""
    scope = name.node.parent
    while scope is not None:
        if scope.type in {"class_body", "enum_body_declarations", "interface_body"}:
            for declaration in JavaNode(scope, name.source).children_by_type("field_declaration"):
                for declarator in declaration.children_by_type("variable_declarator"):
                    declared = declarator.child_by_field("name")
                    if declared is None or declared.text != name.text:
                        continue
                    value = declarator.child_by_field("value")
                    java_type = declaration.child_by_field("type")
                    return (
                        value is not None
                        and java_type is not None
                        and java_type.text in _CONSTANT_TYPES
                        and "final" in _modifiers(declaration)
                        and _is_constant_expression(value, seen)
                    )
        scope = scope.parent
    return False


def _visible_to_superclass(field: FieldInfo, base: str) -> bool:
    """Can the superclass constructor run code that reads this field before its initializer?"""
    declaration = _file_class(field.node, base)
    if declaration is not None and not _constructor_uses_object(declaration, set()):
        return False
    if declaration is not None:
        return True
    # Another file holds the superclass. Only code of this class that names the field matters.
    body = JavaNode(parent, field.node.source) if (parent := field.node.node.parent) else None
    return body is not None and any(
        name.text == field.name
        for member in body.named_children
        if member.type not in {"block", "constructor_declaration", "field_declaration"}
        for name in member.find_all("identifier")
    )


def report_hidden_field(field: FieldInfo, base: str, ctx: TranslationContext) -> None:
    """Java keeps a hidden superclass field apart; the Python object has one attribute."""
    bindings = ctx.name_resolver.bindings
    declarations = sum(
        member.name == field.name
        for symbol in bindings.declared_classes.values()
        for member in symbol.fields
    )
    mentions = re.findall(rf"\b{re.escape(field.name)}\b".encode(), field.node.source)
    if len(mentions) <= max(declarations, 2):
        # Padding fields are declared again but never used, so nobody can see the difference.
        return
    superclass = _file_class(field.node, base)
    for owner in bindings.type_hierarchy(enclosing_type_path(superclass) if superclass else base):
        declaration = bindings.declared_classes[owner]
        if not declaration.is_interface and any(
            member.name == field.name and not member.is_static for member in declaration.fields
        ):
            ctx.diagnostics.record(
                field.node,
                supported=False,
                reason=f"field {field.name} hides a field of superclass {owner}",
            )
            return


def _file_class(node: JavaNode, name: str) -> JavaNode | None:
    """Find the class that this name means at the node, if the file declares it.

    Java looks in the innermost type first. The header of a class belongs to the
    scope around it, so ``class Set extends Other.Set`` does not name itself.
    """
    scope = enclosing_type_path(node)
    if node.type in {"class_declaration", "field_declaration"} and not _in_anonymous_body(node):
        scope = scope.rpartition(".")[0]
    root = node.node
    while root.parent is not None:
        root = root.parent
    declared: dict[str, list[JavaNode]] = {}
    for declaration in JavaNode(root, node.source).find_all("class_declaration"):
        declared.setdefault(enclosing_type_path(declaration), []).append(declaration)
    while True:
        found = declared.get(f"{scope}.{name}" if scope else name, [])
        if found or not scope:
            return found[0] if len(found) == 1 else None
        scope = scope.rpartition(".")[0]


def _in_anonymous_body(node: JavaNode) -> bool:
    body = node.node.parent
    return (
        node.type == "field_declaration"
        and body is not None
        and body.parent is not None
        and body.parent.type == "object_creation_expression"
    )


def _constructor_uses_object(declaration: JavaNode, seen: set[str]) -> bool:
    """Can creating an object of this class run a method that a subclass overrides?"""
    body = declaration.child_by_field("body")
    if body is None or any(
        _uses_object(member)
        for member in body.children_by_type("field_declaration", "block", "constructor_declaration")
        if "static" not in _modifiers(member)
    ):
        return True
    base = superclass_path(declaration)
    if base is None or base in {"Object", "java.lang.Object"}:
        return False
    parent = _file_class(declaration, base)
    return parent is None or base in seen or _constructor_uses_object(parent, seen | {base})


def early_default(field: FieldInfo, ctx: TranslationContext) -> str:
    """Return the Java default, typed as the field although it can be null for a moment."""
    default = java_default_value(field.java_type)
    annotation = _field_annotation(field, ctx)
    if default != "None" or not ctx.cfg.emit_type_hints or "None" in annotation:
        return default
    ctx.diagnostics.imports.need_typing("Any")
    ctx.diagnostics.imports.need_line("from typing import cast")
    return "cast(Any, None)"


def _uses_object(node: JavaNode) -> bool:
    """Can this code do more with the object than read and write its fields?

    A name that is not clearly harmless counts as a use. The only cost is an extra default.
    """
    for call in node.find_all("method_invocation"):
        if call.child_by_field("object") is None:
            return True
    for creation in node.find_all("object_creation_expression"):
        created = creation.child_by_field("type")
        # An inner class receives the object, and an anonymous class can capture it.
        if first_child_by_type(creation, "class_body") is not None or (
            created is not None
            and _file_class(creation, created.text.partition("<")[0]) is not None
        ):
            return True
    return any(
        not _only_names_a_field(JavaNode(reference.node, node.source))
        for kind in ("this", "super")
        for reference in node.find_all(kind)
    )


def _only_names_a_field(reference: JavaNode) -> bool:
    parent = reference.node.parent
    if parent is None or parent.type == "explicit_constructor_invocation":
        return parent is not None
    owner = JavaNode(parent, reference.source).child_by_field("object")
    return (
        parent.type == "field_access"
        and owner is not None
        and owner.node.start_byte == reference.node.start_byte
    )


def _can_be_null(node: JavaNode, nullable: set[str]) -> bool:
    node = unwrap_parens(node)
    if node.type != "ternary_expression":
        return node.type == "null_literal" or (node.type == "identifier" and node.text in nullable)
    condition = node.child_by_field("condition")
    checked, operator = _null_check(condition) if condition is not None else ("", "")
    # The branch that follows a null check knows that the name is not null there.
    return any(
        branch is not None
        and _can_be_null(branch, nullable - {checked} if operator == non_null else nullable)
        for branch, non_null in (
            (node.child_by_field("consequence"), "!="),
            (node.child_by_field("alternative"), "=="),
        )
    )


def _null_check(condition: JavaNode) -> tuple[str, str]:
    """Split ``name == null`` or ``name != null`` into its name and operator."""
    condition = unwrap_parens(condition)
    operator = condition.child_by_field("operator")
    if condition.type != "binary_expression" or operator is None:
        return "", ""
    sides = {unwrap_parens(side).type: unwrap_parens(side) for side in condition.named_children}
    if operator.text not in {"==", "!="} or set(sides) != {"identifier", "null_literal"}:
        return "", ""
    return sides["identifier"].text, operator.text


def _this_field_name(node: JavaNode) -> str | None:
    if node.type != "field_access":
        return None
    children = node.named_children
    if len(children) != 2 or children[0].type != "this":
        return None
    return children[1].text


def _instance_field_names(fields: list[FieldInfo]) -> set[str]:
    return {field.name for field in fields if not field.is_static}


def _instance_field_types(fields: list[FieldInfo]) -> dict[str, str]:
    return {field.name: field.py_type for field in fields if not field.is_static}


def _class_field_types(fields: list[FieldInfo]) -> dict[str, str]:
    return {field.name: field.py_type for field in fields}


def _class_field_java_types(fields: list[FieldInfo]) -> dict[str, str]:
    return {field.name: field.java_type for field in fields}


def _collect_declared_type_fields(
    class_node: JavaNode,
    cfg: TranslationConfig,
) -> dict[str, dict[str, str]]:
    return _collect_declared_type_field_values(class_node, cfg, lambda field: field.py_type)


def _collect_declared_type_java_fields(
    class_node: JavaNode,
    cfg: TranslationConfig,
) -> dict[str, dict[str, str]]:
    return _collect_declared_type_field_values(class_node, cfg, lambda field: field.java_type)


def _collect_declared_type_field_values(
    class_node: JavaNode,
    cfg: TranslationConfig,
    value: Callable[[FieldInfo], str],
) -> dict[str, dict[str, str]]:
    return {
        type_name: {name: value(field) for name, field in fields.items()}
        for type_name, fields in _collect_declared_type_field_maps(class_node, cfg).items()
    }


def _collect_declared_type_field_maps(
    class_node: JavaNode,
    cfg: TranslationConfig,
) -> dict[str, dict[str, FieldInfo]]:
    by_type: dict[str, dict[str, FieldInfo]] = {}

    for type_node in iter_type_declarations(class_node):
        name_node = type_node.child_by_field("name")
        if name_node is None:
            continue
        by_type[name_node.text] = {field.name: field for field in _class_fields(type_node, cfg)}
    return by_type


def _translate_fields(
    class_node: JavaNode,
    fields: list[FieldInfo],
    assigned_fields: set[str],
    instance_field_names: set[str],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    *,
    declared_type_fields: dict[str, dict[str, str]] | None = None,
    declared_type_java_fields: dict[str, dict[str, str]] | None = None,
    class_static_methods: set[str] | None = None,
    containing_class_name: str | None = None,
    enclosing_static_dispatch: dict[str, str] | None = None,
    name_resolver: NameResolver | None = None,
    field_transforms: list[FrameworkTransformResult] | None = None,
    pydantic_model: bool = False,
    sqlalchemy_model: bool = False,
    sqlalchemy_entity_table_names: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    body = class_node.child_by_field("body")
    if body is None:
        return [], []

    static_lines: list[str] = []
    instance_init_lines: list[str] = []
    type_fields = declared_type_fields or {}
    type_java_fields = declared_type_java_fields or {}
    resolver = name_resolver or NameResolver.empty()
    static_ctx, instance_ctx = _field_translation_contexts(
        cfg=cfg,
        diagnostics=diagnostics,
        fields=fields,
        instance_field_names=instance_field_names,
        declared_type_fields=type_fields,
        declared_type_java_fields=type_java_fields,
        class_static_methods=class_static_methods or set(),
        containing_class_name=containing_class_name,
        enclosing_static_dispatch=enclosing_static_dispatch or {},
        name_resolver=resolver,
    )
    transforms = _resolved_field_transforms(fields, cfg, diagnostics, field_transforms)
    transform_index = 0
    body_children = body.named_children
    initialization = _StaticInitialization.for_class(class_node, fields)
    final_fields = _final_constructor_fields(class_node, fields)
    default_lines: list[str] = []
    has_superclass = (
        class_node.child_by_field("superclass") is not None
        and not pydantic_model
        and not sqlalchemy_model
    )
    for index, child in enumerate(body_children):
        if child.type == "field_declaration":
            transform_index = _append_field_declaration(
                child,
                transform_index,
                transforms,
                static_lines,
                instance_init_lines,
                assigned_fields,
                static_ctx,
                instance_ctx,
                diagnostics,
                cfg,
                initialization,
                final_fields,
                default_lines if has_superclass else instance_init_lines,
                superclass_path(class_node) if has_superclass else None,
                pydantic_model=pydantic_model,
                sqlalchemy_model=sqlalchemy_model,
                sqlalchemy_entity_table_names=sqlalchemy_entity_table_names or {},
            )
            continue
        _append_non_field_member(
            child,
            index,
            body_children,
            static_lines,
            instance_init_lines,
            static_ctx,
            instance_ctx,
            cfg,
            diagnostics,
        )

    if has_superclass:
        # Java sets the defaults, runs the superclass constructor, then the initializers.
        super_line = implicit_super_line(class_node)
        instance_init_lines = [*default_lines, super_line, *instance_init_lines]
    return static_lines, instance_init_lines


def _field_translation_contexts(
    *,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    fields: list[FieldInfo],
    instance_field_names: set[str],
    declared_type_fields: dict[str, dict[str, str]],
    declared_type_java_fields: dict[str, dict[str, str]],
    class_static_methods: set[str],
    containing_class_name: str | None,
    enclosing_static_dispatch: dict[str, str],
    name_resolver: NameResolver,
) -> tuple[TranslationContext, TranslationContext]:
    class_field_types = _class_field_types(fields)
    class_field_java_types = _class_field_java_types(fields)
    static_ctx = TranslationContext(
        cfg=cfg,
        diagnostics=diagnostics,
        class_fields=instance_field_names,
        class_field_types=class_field_types,
        class_field_java_types=class_field_java_types,
        declared_type_fields=declared_type_fields,
        declared_type_java_fields=declared_type_java_fields,
        class_static_methods=class_static_methods,
        containing_class_name=containing_class_name,
        enclosing_static_dispatch=enclosing_static_dispatch,
        name_resolver=name_resolver,
        allow_local_helpers=True,
    )
    instance_ctx = TranslationContext(
        cfg=cfg,
        diagnostics=diagnostics,
        class_fields=instance_field_names,
        class_field_types=class_field_types,
        class_field_java_types=class_field_java_types,
        declared_type_fields=declared_type_fields,
        declared_type_java_fields=declared_type_java_fields,
        class_static_methods=class_static_methods,
        containing_class_name=containing_class_name,
        enclosing_static_dispatch=enclosing_static_dispatch,
        name_resolver=name_resolver,
        in_instance_method=True,
        in_method=True,
        allow_local_helpers=True,
    )
    return static_ctx, instance_ctx


def _resolved_field_transforms(
    fields: list[FieldInfo],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
    field_transforms: list[FrameworkTransformResult] | None,
) -> list[FrameworkTransformResult]:
    if field_transforms is not None:
        return field_transforms
    return [
        resolve_field(field, cfg, diagnostics, indent="    " if field.is_static else "        ")
        for field in fields
    ]


def _append_field_declaration(
    declaration: JavaNode,
    transform_index: int,
    transforms: list[FrameworkTransformResult],
    static_lines: list[str],
    instance_init_lines: list[str],
    assigned_fields: set[str],
    static_ctx: TranslationContext,
    instance_ctx: TranslationContext,
    diagnostics: TranslationDiagnostics,
    cfg: TranslationConfig,
    initialization: _StaticInitialization,
    final_fields: dict[str, bool],
    default_lines: list[str],
    early_base: str | None,
    *,
    pydantic_model: bool,
    sqlalchemy_model: bool,
    sqlalchemy_entity_table_names: dict[str, str],
) -> int:
    for field in field_infos_from_declaration(declaration, cfg):
        transform = transforms[transform_index]
        transform_index += 1
        if field.is_static:
            static_lines.extend(
                _translate_static_field(
                    field,
                    static_ctx,
                    diagnostics,
                    transform,
                    initialization,
                )
            )
        elif pydantic_model:
            static_lines.extend(
                _translate_pydantic_model_field(field, static_ctx, diagnostics, transform)
            )
        elif sqlalchemy_model:
            static_lines.extend(
                sqlalchemy_model_field_lines(
                    field,
                    diagnostics,
                    entity_table_names=sqlalchemy_entity_table_names,
                )
            )
        else:
            field_lines = _translate_instance_field(
                field,
                assigned_fields,
                instance_ctx,
                diagnostics,
                transform,
                final_fields,
            )
            if early_base is not None:
                report_hidden_field(field, early_base, instance_ctx)
            if (
                not field_lines
                and early_base is not None
                and _visible_to_superclass(field, early_base)
            ):
                # Only the constructor assigns it, which is too late for the superclass.
                target = _field_assignment(
                    f"self.{field.py_name}", _field_annotation(field, instance_ctx), cfg
                )
                default_lines.append(f"        {target} = {early_default(field, instance_ctx)}")
                continue
            if field.initializer is None or (early_base is not None and _is_constant(field)):
                default_lines.extend(field_lines)
                continue
            if early_base is not None and _visible_to_superclass(field, early_base):
                target = f"self.{field.py_name}"
                annotated = _field_assignment(target, _field_annotation(field, instance_ctx), cfg)
                default_lines.append(f"        {annotated} = {early_default(field, instance_ctx)}")
                field_lines[-1] = field_lines[-1].replace(f"{annotated} =", f"{target} =", 1)
            instance_init_lines.extend(field_lines)
    return transform_index


def _append_non_field_member(
    child: JavaNode,
    index: int,
    body_children: list[JavaNode],
    static_lines: list[str],
    instance_init_lines: list[str],
    static_ctx: TranslationContext,
    instance_ctx: TranslationContext,
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
) -> None:
    if child.type == "static_initializer":
        static_lines.extend(_translate_static_initializer(child, static_ctx, diagnostics))
        return
    if child.type == "block":
        instance_init_lines.extend(
            _translate_instance_initializer(child, instance_ctx, diagnostics),
        )
        return
    if child.type in _SUPPORTED_FIELD_CONTAINER_MEMBERS:
        return
    if is_comment(child):
        _append_field_member_comment(child, index, body_children, static_lines, cfg, diagnostics)
        return
    diagnostics.record(child, supported=False, reason=f"unsupported class member {child.type}")
    static_lines.append(f"    # TODO(j2py): unsupported class member {child.type}")


def _append_field_member_comment(
    child: JavaNode,
    index: int,
    body_children: list[JavaNode],
    static_lines: list[str],
    cfg: TranslationConfig,
    diagnostics: TranslationDiagnostics,
) -> None:
    diagnostics.warn(child, reason="preserved comment")
    if is_javadoc_comment(child) and _javadoc_is_consumed_by_declaration(body_children, index):
        return
    if cfg.emit_line_comments:
        static_lines.extend(translate_comment(child, indent="    "))


def _emit_field_annotation_comments(
    lines: list[str],
    field: FieldInfo,
    value: ValueField | None,
    cfg: TranslationConfig,
    *,
    indent: str,
) -> None:
    """Emit comments for a field's annotations, including special handling for @Value."""
    if value is not None:
        lines.extend(spring_value_comment_lines(field, value, indent=indent))
    lines.extend(
        annotation_comment_lines(
            field.node,
            cfg,
            indent=indent,
            skip_names={"Value"} if value is not None else None,
        )
    )


def _translate_pydantic_model_field(
    field: FieldInfo,
    ctx: TranslationContext,
    diagnostics: TranslationDiagnostics,
    transform: FrameworkTransformResult,
) -> list[str]:
    helper_lines, default_value, annotation = _pydantic_field_default_and_annotation(field, ctx)
    value = spring_value_field(field)
    if value is not None and field.initializer is None:
        default_value = value.default_value
        annotation = (
            field.py_type if default_value != "None" else _nullable_annotation(field.py_type)
        )
    validation = bean_validation_field(field, default_value=default_value)
    if validation is not None:
        diagnostics.record(
            field.node,
            supported=True,
            reason="translated Bean Validation field to Pydantic Field",
        )
        diagnostics.imports.need_line("from pydantic import Field")
        if ctx.cfg.emit_type_hints:
            diagnostics.imports.need_type_annotation(annotation)
        validation_lines = helper_lines
        if value is not None:
            validation_lines.extend(spring_value_comment_lines(field, value, indent="    "))
        validation_lines.extend(f"    {comment}" for comment in validation.comment_lines)
        validation_lines.extend(transform.prefix_lines)
        validation_lines.append(
            f"    {_field_assignment(field.py_name, annotation, ctx.cfg)} = "
            f"{validation.expression}",
        )
        return validation_lines

    if not transform.handled:
        record_annotation_diagnostics(
            field.node,
            ctx.cfg,
            diagnostics,
            target_kind="field",
            target_name=field.py_name,
            skip_names={"Value"} if value is not None else None,
        )
    if ctx.cfg.emit_type_hints:
        diagnostics.imports.need_type_annotation(field.py_type)
    lines: list[str] = []
    if not transform.handled:
        _emit_field_annotation_comments(lines, field, value, ctx.cfg, indent="    ")
    lines.extend(transform.prefix_lines)
    if field.initializer is not None:
        diagnostics.record(
            field.node,
            supported=True,
            reason="translated Pydantic model field initializer",
        )
        lines.extend(helper_lines)
        lines.append(
            f"    {_field_assignment(field.py_name, annotation, ctx.cfg)} = {default_value}"
        )
        return lines

    diagnostics.record(
        field.node,
        supported=True,
        reason="translated Java default value for Pydantic model field",
    )
    default_value = (
        value.default_value if value is not None else java_default_value(field.java_type)
    )
    annotation = field.py_type if default_value != "None" else _nullable_annotation(field.py_type)
    if ctx.cfg.emit_type_hints:
        diagnostics.imports.need_type_annotation(annotation)
    lines.append(f"    {_field_assignment(field.py_name, annotation, ctx.cfg)} = {default_value}")
    return lines


def _pydantic_field_default_and_annotation(
    field: FieldInfo,
    ctx: TranslationContext,
) -> tuple[list[str], str, str]:
    helper_lines: list[str] = []
    if field.initializer is not None:
        default_value = translate_expression(field.initializer, ctx)
        _extend_with_local_helpers(helper_lines, ctx, base_indent="    ")
        return helper_lines, default_value, field.py_type

    java_default = java_default_value(field.java_type)
    if java_default != "None":
        return helper_lines, java_default, field.py_type
    if is_required_field(field):
        return helper_lines, "...", field.py_type
    return helper_lines, "None", _nullable_annotation(field.py_type)


def _nullable_annotation(py_type: str) -> str:
    if py_type == "None" or "None" in {part.strip() for part in py_type.split("|")}:
        return py_type
    return f"{py_type} | None"


def _field_annotation(field: FieldInfo, ctx: TranslationContext) -> str:
    return bind_annotation_type_names(field.py_type, ctx)


def _translate_instance_field(
    field: FieldInfo,
    assigned_fields: set[str],
    ctx: TranslationContext,
    diagnostics: TranslationDiagnostics,
    transform: FrameworkTransformResult,
    final_fields: dict[str, bool],
) -> list[str]:
    value = spring_value_field(field)
    if not transform.handled:
        record_annotation_diagnostics(
            field.node,
            ctx.cfg,
            diagnostics,
            target_kind="field",
            target_name=field.py_name,
            skip_names={"Value"} if value is not None else None,
        )
    if transform.init_params:
        init_param = transform.init_params[0]
        if len(transform.init_params) > 1:
            diagnostics.warn(
                field.node,
                reason=(
                    f"framework plugin returned multiple init_params for field "
                    f"{field.py_name}; only the first one ({init_param.py_name}) "
                    "will be assigned"
                ),
            )
        diagnostics.record(
            field.node,
            supported=True,
            reason=(
                "translated framework plugin constructor injection field"
                if transform.handled
                else "translated annotation-mapped constructor injection field"
            ),
        )
        annotation = _field_annotation(field, ctx)
        if ctx.cfg.emit_type_hints:
            diagnostics.imports.need_type_annotation(annotation)
        target = _field_assignment(f"self.{field.py_name}", annotation, ctx.cfg)
        injection_lines: list[str] = []
        if not transform.handled:
            _emit_field_annotation_comments(
                injection_lines, field, value, ctx.cfg, indent="        "
            )
        injection_lines.extend(transform.prefix_lines)
        injection_lines.append(f"        {target} = {init_param.py_name}")
        return injection_lines

    if field.initializer is not None:
        diagnostics.record(
            field.node,
            supported=True,
            reason="translated instance field initializer",
        )
        annotation = _field_annotation(field, ctx)
        if ctx.cfg.emit_type_hints:
            diagnostics.imports.need_type_annotation(annotation)
        initializer = translate_expression(field.initializer, ctx)
        initializer_lines: list[str] = []
        _extend_with_local_helpers(initializer_lines, ctx, base_indent="        ")
        if initializer_lines:
            initializer_lines.append("")
        if not transform.handled:
            _emit_field_annotation_comments(
                initializer_lines, field, value, ctx.cfg, indent="        "
            )
        initializer_lines.extend(transform.prefix_lines)
        initializer_lines.append(
            f"        {_field_assignment(f'self.{field.py_name}', annotation, ctx.cfg)} = "
            f"{initializer}",
        )
        return initializer_lines

    if field.name in assigned_fields:
        diagnostics.record(
            field.node,
            supported=True,
            reason="represented field declaration via constructor assignment",
        )
        return []

    diagnostics.record(
        field.node,
        supported=True,
        reason="translated Java default value for instance field",
    )
    default_value = (
        value.default_value if value is not None else java_default_value(field.java_type)
    )
    field_annotation = _field_annotation(field, ctx)
    declared_only = value is None and field.name in final_fields
    nullable = final_fields[field.name] if declared_only else default_value == "None"
    annotation = f"{field_annotation} | None" if nullable else field_annotation
    if ctx.cfg.emit_type_hints:
        diagnostics.imports.need_type_annotation(annotation)
    target = _field_assignment(f"self.{field.py_name}", annotation, ctx.cfg)
    default_lines: list[str] = []
    if not transform.handled:
        _emit_field_annotation_comments(default_lines, field, value, ctx.cfg, indent="        ")
    default_lines.extend(transform.prefix_lines)
    if not declared_only:
        default_lines.append(f"        {target} = {default_value}")
    elif ctx.cfg.emit_type_hints:
        # The constructor assigns the value. This keeps the Java declaration and its type.
        default_lines.append(f"        {target}")
    return default_lines


def _translate_static_initializer(
    node: JavaNode,
    ctx: TranslationContext,
    diagnostics: TranslationDiagnostics,
) -> list[str]:
    diagnostics.record(node, supported=True, reason="translated static initializer")
    static_body = first_child_by_type(node, "block")
    body_lines = (
        translate_body(
            static_body,
            ctx,
            indent="    ",
        )
        if static_body is not None
        else ["    pass"]
    )
    lines: list[str] = []
    _extend_with_local_helpers(lines, ctx, base_indent="    ")
    lines.extend(body_lines)
    return lines


def _translate_instance_initializer(
    node: JavaNode,
    ctx: TranslationContext,
    diagnostics: TranslationDiagnostics,
) -> list[str]:
    diagnostics.record(node, supported=True, reason="translated instance initializer")
    body_lines = translate_body(node, ctx, indent="        ")
    lines: list[str] = []
    _extend_with_local_helpers(lines, ctx, base_indent="        ")
    lines.extend(body_lines)
    return lines


def _javadoc_is_consumed_by_declaration(children: list[JavaNode], index: int) -> bool:
    for child in children[index + 1 :]:
        if is_comment(child):
            continue
        return child.type in {
            "constructor_declaration",
            "method_declaration",
            *TYPE_DECLARATION_NODES,
        }
    return False


def _translate_static_field(
    field: FieldInfo,
    ctx: TranslationContext,
    diagnostics: TranslationDiagnostics,
    transform: FrameworkTransformResult,
    initialization: _StaticInitialization,
) -> list[str]:
    value = spring_value_field(field)
    if not transform.handled:
        record_annotation_diagnostics(
            field.node,
            ctx.cfg,
            diagnostics,
            target_kind="field",
            target_name=field.py_name,
            skip_names={"Value"} if value is not None else None,
        )
    if field.initializer is None:
        diagnostics.record(
            field.node,
            supported=True,
            reason="translated Java default value for static field",
        )
        default_value = (
            value.default_value if value is not None else java_default_value(field.java_type)
        )
        field_annotation = _field_annotation(field, ctx)
        annotation = field_annotation if default_value != "None" else f"{field_annotation} | None"
        if ctx.cfg.emit_type_hints:
            diagnostics.imports.need_type_annotation(annotation)
        default_lines: list[str] = []
        if not transform.handled:
            _emit_field_annotation_comments(default_lines, field, value, ctx.cfg, indent="    ")
        default_lines.extend(transform.prefix_lines)
        default_lines.append(
            f"    {_field_assignment(field.py_name, annotation, ctx.cfg)} = {default_value}"
        )
        return default_lines

    diagnostics.record(field.node, supported=True, reason="translated static field declaration")
    annotation = _field_annotation(field, ctx)
    if ctx.cfg.emit_type_hints:
        diagnostics.imports.need_type_annotation(annotation)
    initializer = initialization.translate(field.initializer, ctx)
    initializer = _wrap_static_field_initializer(field, initializer)
    lines: list[str] = []
    if not transform.handled:
        _emit_field_annotation_comments(lines, field, value, ctx.cfg, indent="    ")
    lines.extend(transform.prefix_lines)
    _extend_with_local_helpers(lines, ctx, base_indent="    ")
    if is_class_literal_reference(field.initializer):
        # The lambda looks its class up only when called, so it can stay in the class body.
        # A later initializer may call it, so that one has to wait until the class exists.
        initialization.deferred.add(field.py_name)
    elif initialization.must_defer(initializer):
        # The initializer needs a class that Python has not bound yet. Keep a declaration
        # in source order and assign the value after the class blocks. Later fields that
        # depend on this one must also wait. Local helpers, if any, stay in the body.
        diagnostics.deferred_static_fields.append(
            DeferredStaticField(
                owner=initialization.path,
                name=field.py_name,
                initializer=initialization.qualify(initializer),
            )
        )
        initialization.deferred.add(field.py_name)
        if ctx.cfg.emit_type_hints:
            diagnostics.imports.need_typing("ClassVar")
            lines.append(f"    {field.py_name}: ClassVar[{annotation}]")
        return lines
    lines.append(
        f"    {_field_assignment(field.py_name, annotation, ctx.cfg)} = {initializer}",
    )
    return lines


@dataclass
class _StaticInitialization:
    """Which names a static initializer can use while its class body is still running."""

    path: str
    field_names: dict[str, str]
    unbound_types: frozenset[str]
    deferred: set[str] = dataclass_field(default_factory=set)

    @classmethod
    def for_class(cls, class_node: JavaNode, fields: list[FieldInfo]) -> _StaticInitialization:
        path = enclosing_type_path(class_node)
        unbound = {path.partition(".")[0]}
        outermost = class_node.node
        while outermost.parent is not None and outermost.parent.parent is not None:
            outermost = outermost.parent
        sibling = outermost.next_named_sibling
        while sibling is not None:
            name = JavaNode(sibling, class_node.source).child_by_field("name")
            if sibling.type in TYPE_DECLARATION_NODES and name is not None:
                unbound.add(translate_class_name(name.text))
            sibling = sibling.next_named_sibling
        return cls(
            path=path,
            field_names={field.name: field.py_name for field in fields if field.is_static},
            unbound_types=frozenset(unbound),
        )

    def translate(self, initializer: JavaNode, ctx: TranslationContext) -> str:
        """Name nested classes by their full path, as in a method, but keep fields bare."""
        in_method, local_names = ctx.in_method, ctx.local_names
        ctx.in_method, ctx.local_names = True, local_names | set(self.field_names)
        try:
            return translate_expression(initializer, ctx)
        finally:
            ctx.in_method, ctx.local_names = in_method, local_names

    def must_defer(self, initializer: str) -> bool:
        return _initializer_references_deferred_static_field(
            initializer, self.deferred | self.unbound_types
        )

    def qualify(self, initializer: str) -> str:
        """A module-level assignment cannot see the fields in the class body."""
        return _qualify_deferred_static_field_refs(
            initializer, self.path, set(self.field_names.values())
        )


def static_initialization_lines(fields: list[DeferredStaticField]) -> list[str]:
    """Order assignments like Java, which initializes a class when it is first used."""
    by_owner: dict[str, list[DeferredStaticField]] = {}
    for field in fields:
        by_owner.setdefault(field.owner, []).append(field)
    lines: list[str] = []
    started: set[str] = set()

    def initialize(owner: str) -> None:
        if owner in started:
            return
        started.add(owner)
        for field in by_owner[owner]:
            for path in re.findall(r"(?<![\w.])[A-Za-z_]\w*(?:\.\w+)*", field.initializer):
                while path and path not in by_owner:
                    path = path.rpartition(".")[0]
                if path:
                    initialize(path)
            lines.append(f"{field.owner}.{field.name} = {field.initializer}")

    for owner in by_owner:
        initialize(owner)
    return lines


def _wrap_static_field_initializer(field: FieldInfo, initializer: str) -> str:
    if field.initializer is None:
        return initializer
    if field.initializer.type != "method_reference":
        return initializer
    if _raw_java_type(field.java_type) != "Comparator":
        return initializer
    # Narrowly wrap java.util.Comparator static fields initialized from method references,
    # such as Comparator.comparing(...), so later .compare/.reversed calls have state.
    return f"Comparator({initializer})"


def _raw_java_type(java_type: str) -> str:
    return java_type.split("<", 1)[0].rsplit(".", 1)[-1].strip()


def _initializer_references_deferred_static_field(
    initializer: str,
    deferred_static_fields: set[str],
) -> bool:
    if not deferred_static_fields:
        return False
    try:
        expression = ast.parse(initializer, mode="eval")
    except (SyntaxError, UnicodeEncodeError):  # A lone surrogate cannot be parsed.
        return any(
            re.search(rf"\b{re.escape(field_name)}\b", initializer) is not None
            for field_name in deferred_static_fields
        )

    class DeferredStaticFieldReferenceFinder(_DeferredStaticFieldScopeMixin, ast.NodeVisitor):
        def __init__(self) -> None:
            _DeferredStaticFieldScopeMixin.__init__(self)
            self.found = False

        def visit_Lambda(self, node: ast.Lambda) -> None:  # noqa: N802
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if default is not None:
                    self.visit(default)
            self._visit_lambda_body(node.args, lambda: self.visit(node.body))

        def visit_ListComp(self, node: ast.ListComp) -> None:  # noqa: N802
            self._visit_comprehension_expression(node.elt, node.generators)

        def visit_SetComp(self, node: ast.SetComp) -> None:  # noqa: N802
            self._visit_comprehension_expression(node.elt, node.generators)

        def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:  # noqa: N802
            self._visit_comprehension_expression(node.elt, node.generators)

        def visit_DictComp(self, node: ast.DictComp) -> None:  # noqa: N802
            self._visit_comprehension_expression(node.key, node.generators)
            self._visit_comprehension_body(node.generators, lambda: self.visit(node.value))

        def _visit_comprehension_expression(
            self,
            element: ast.AST,
            generators: list[ast.comprehension],
        ) -> None:
            for generator in generators:
                self.visit(generator.iter)

            def visit_body() -> None:
                for generator in generators:
                    for condition in generator.ifs:
                        self.visit(condition)
                self.visit(element)

            self._visit_comprehension_body(generators, visit_body)

        def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
            if (
                isinstance(node.ctx, ast.Load)
                and node.id in deferred_static_fields
                and not self._is_shadowed(node.id)
            ):
                self.found = True

    finder = DeferredStaticFieldReferenceFinder()
    finder.visit(expression)
    return finder.found


def _qualify_deferred_static_field_refs(
    initializer: str,
    class_name: str,
    deferred_static_fields: set[str],
) -> str:
    if not _initializer_references_deferred_static_field(initializer, deferred_static_fields):
        return initializer
    try:
        expression = ast.parse(initializer, mode="eval")
    except (SyntaxError, UnicodeEncodeError):
        return _qualify_deferred_static_field_refs_with_regex(
            initializer,
            class_name,
            deferred_static_fields,
        )

    class QualifyDeferredStaticFields(_DeferredStaticFieldScopeMixin, ast.NodeTransformer):
        def __init__(self) -> None:
            _DeferredStaticFieldScopeMixin.__init__(self)

        def visit_Lambda(self, node: ast.Lambda) -> ast.AST:  # noqa: N802
            node.args.defaults = [self.visit(default) for default in node.args.defaults]
            node.args.kw_defaults = [
                self.visit(default) if default is not None else None
                for default in node.args.kw_defaults
            ]
            node.body = cast(
                ast.expr,
                self._visit_lambda_body(node.args, lambda: self.visit(node.body)),
            )
            return node

        def visit_ListComp(self, node: ast.ListComp) -> ast.AST:  # noqa: N802
            return self._visit_comprehension_expression(node, element_names=("elt",))

        def visit_SetComp(self, node: ast.SetComp) -> ast.AST:  # noqa: N802
            return self._visit_comprehension_expression(node, element_names=("elt",))

        def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.AST:  # noqa: N802
            return self._visit_comprehension_expression(node, element_names=("elt",))

        def visit_DictComp(self, node: ast.DictComp) -> ast.AST:  # noqa: N802
            return self._visit_comprehension_expression(node, element_names=("key", "value"))

        def _visit_comprehension_expression(
            self,
            node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp,
            *,
            element_names: tuple[str, ...],
        ) -> ast.AST:
            for generator in node.generators:
                generator.iter = self.visit(generator.iter)

            def visit_body() -> None:
                for generator in node.generators:
                    generator.ifs = [self.visit(condition) for condition in generator.ifs]
                for element_name in element_names:
                    setattr(node, element_name, self.visit(getattr(node, element_name)))

            self._visit_comprehension_body(node.generators, visit_body)
            return node

        def visit_Name(self, node: ast.Name) -> ast.AST:  # noqa: N802
            if (
                node.id not in deferred_static_fields
                or self._is_shadowed(node.id)
                or not isinstance(node.ctx, ast.Load)
            ):
                return node
            return ast.copy_location(
                ast.Attribute(
                    value=ast.Name(id=class_name, ctx=ast.Load()),
                    attr=node.id,
                    ctx=node.ctx,
                ),
                node,
            )

    qualified = QualifyDeferredStaticFields().visit(expression)
    ast.fix_missing_locations(qualified)
    return ast.unparse(qualified)


class _DeferredStaticFieldScopeMixin:
    def __init__(self) -> None:
        self._local_scopes: list[set[str]] = []

    def _is_shadowed(self, name: str) -> bool:
        return any(name in scope for scope in reversed(self._local_scopes))

    def _visit_lambda_body(self, arguments: ast.arguments, visit_body: Callable[[], _T]) -> _T:
        return self._visit_with_scope(_ast_argument_names(arguments), visit_body)

    def _visit_comprehension_body(
        self,
        generators: list[ast.comprehension],
        visit_body: Callable[[], _T],
    ) -> _T:
        return self._visit_with_scope(_comprehension_target_names(generators), visit_body)

    def _visit_with_scope(self, names: set[str], visit_body: Callable[[], _T]) -> _T:
        self._local_scopes.append(names)
        try:
            return visit_body()
        finally:
            self._local_scopes.pop()


def _ast_argument_names(arguments: ast.arguments) -> set[str]:
    names = {arg.arg for arg in arguments.posonlyargs}
    names.update(arg.arg for arg in arguments.args)
    names.update(arg.arg for arg in arguments.kwonlyargs)
    if arguments.vararg is not None:
        names.add(arguments.vararg.arg)
    if arguments.kwarg is not None:
        names.add(arguments.kwarg.arg)
    return names


def _comprehension_target_names(generators: list[ast.comprehension]) -> set[str]:
    names: set[str] = set()
    for generator in generators:
        names.update(_ast_target_names(generator.target))
    return names


def _ast_target_names(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for element in node.elts:
            names.update(_ast_target_names(element))
        return names
    return set()


def _qualify_deferred_static_field_refs_with_regex(
    initializer: str,
    class_name: str,
    deferred_static_fields: set[str],
) -> str:
    qualified = initializer
    for field_name in sorted(deferred_static_fields, key=len, reverse=True):
        qualified = re.sub(
            rf"(?<!\.)\b{re.escape(field_name)}\b",
            f"{class_name}.{field_name}",
            qualified,
        )
    return qualified


def _extend_with_local_helpers(
    lines: list[str],
    ctx: TranslationContext,
    *,
    base_indent: str,
) -> None:
    if not ctx.pending_local_helpers:
        return
    for helper in ctx.pending_local_helpers:
        if lines and helper:
            lines.append("")
        lines.extend(reindent_helper_lines(helper, target_base_indent=base_indent))
    ctx.pending_local_helpers.clear()


def _field_assignment(name: str, py_type: str, cfg: TranslationConfig) -> str:
    if not cfg.emit_type_hints:
        return name
    return f"{name}: {py_type}"
