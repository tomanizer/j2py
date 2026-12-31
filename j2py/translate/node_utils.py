"""Small tree-sitter node helpers used by the skeleton translator."""

from __future__ import annotations

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment


def unwrap_parens(node: JavaNode) -> JavaNode:
    """Strip nested parenthesized_expression wrappers, returning the inner node."""
    while node.type == "parenthesized_expression" and len(node.named_children) == 1:
        node = node.named_children[0]
    return node


def is_get_class_call(node: JavaNode) -> bool:
    if node.type != "method_invocation":
        return False
    name = node.child_by_field("name")
    args = node.child_by_field("arguments")
    return (
        name is not None
        and name.text == "getClass"
        and args is not None
        and all(is_comment(arg) for arg in args.named_children)
    )


def first_child_by_type(node: JavaNode, *types: str) -> JavaNode | None:
    for child in node.named_children:
        if child.type in types:
            return child
    return None


def type_parameter_names(node: JavaNode) -> set[str]:
    """Read declared type parameters, ignoring annotations and bounds."""
    params = first_child_by_type(node, "type_parameters")
    if params is None:
        return set()
    return {
        name.text
        for param in params.children_by_type("type_parameter")
        if (name := first_child_by_type(param, "identifier", "type_identifier"))
    }


def direct_children_by_type(node: JavaNode, *types: str) -> list[JavaNode]:
    return [child for child in node.named_children if child.type in types]


def ternary_expression_operands(node: JavaNode) -> tuple[JavaNode, JavaNode, JavaNode] | None:
    condition = node.child_by_field("condition")
    consequence = node.child_by_field("consequence")
    alternative = node.child_by_field("alternative")
    if condition is not None and consequence is not None and alternative is not None:
        return condition, consequence, alternative

    children = [child for child in node.named_children if not is_comment(child)]
    if len(children) == 3:
        return children[0], children[1], children[2]
    return None


def class_body_needs_pass(lines: list[str]) -> bool:
    class_header_index = next(
        (index for index, line in enumerate(lines) if line.lstrip().startswith("class ")),
        None,
    )
    if class_header_index is None:
        return True
    class_body_lines = lines[class_header_index + 1 :]
    if not class_body_lines:
        return True
    return all(not line.strip() or line.lstrip().startswith("#") for line in class_body_lines)


def reindent_helper_lines(
    helper_lines: list[str],
    *,
    target_base_indent: str,
    source_base_indent: str = "        ",
) -> list[str]:
    indent_shift = len(target_base_indent) - len(source_base_indent)
    reindented: list[str] = []
    for line in helper_lines:
        if not line.strip():
            reindented.append(line)
            continue
        leading_spaces = len(line) - len(line.lstrip(" "))
        new_leading = max(0, leading_spaces + indent_shift)
        reindented.append(" " * new_leading + line.lstrip(" "))
    return reindented


def null_argument_names(constructor: JavaNode) -> set[str]:
    """Return the parameters that receive a null literal from a call in the same file.

    The argument count must identify the constructor. Overload resolution between
    constructors of the same length needs types that are not known here.
    """
    body = constructor.node.parent
    owner, root = body, constructor.node
    while owner is not None and owner.type not in {"class_declaration", "enum_declaration"}:
        owner = owner.parent
    while root.parent is not None:
        root = root.parent
    if body is None or owner is None:
        return set()
    declaration = JavaNode(owner, constructor.source)
    class_name = declaration.child_by_field("name")
    siblings = [
        other
        for other in JavaNode(body, constructor.source).named_children
        if other.type == "constructor_declaration"
    ]
    parameters = _constructor_parameters(constructor)
    if class_name is None or any(
        parameter.type == "spread_parameter"
        for other in siblings
        for parameter in _constructor_parameters(other)
    ):
        return set()
    if sum(len(_constructor_parameters(other)) == len(parameters) for other in siblings) != 1:
        return set()
    names: set[str] = set()
    calls = [
        call
        for call in JavaNode(root, constructor.source).find_all("object_creation_expression")
        if (created := call.child_by_field("type")) is not None
        and created.text.partition("<")[0] == class_name.text
    ]
    for other in siblings:
        calls += [
            call
            for call in other.find_all("explicit_constructor_invocation")
            if (target := call.child_by_field("constructor")) is not None and target.type == "this"
        ]
    for call in calls:
        arguments = first_child_by_type(call, "argument_list")
        values = (
            [value for value in arguments.named_children if not is_comment(value)]
            if arguments is not None
            else []
        )
        if len(values) == len(parameters):
            names |= {
                name.text
                for value, parameter in zip(values, parameters, strict=True)
                if unwrap_parens(value).type == "null_literal"
                and (name := parameter.child_by_field("name")) is not None
            }
    return names


def _constructor_parameters(constructor: JavaNode) -> list[JavaNode]:
    parameters = constructor.child_by_field("parameters")
    if parameters is None:
        return []
    return [
        child
        for child in parameters.named_children
        if child.type in {"formal_parameter", "spread_parameter"}
    ]
