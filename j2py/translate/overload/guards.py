"""Runtime overload guard construction and rendering helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from j2py.parse.java_ast import JavaNode
from j2py.translate.classes.methods import method_body
from j2py.translate.classes.model import ParameterInfo
from j2py.translate.overload.signatures import erase_py_type, java_simple_type


@dataclass(frozen=True)
class DispatchGuard:
    """A runtime-checkable guard for one overload parameter."""

    key: str
    specificity: int
    condition_template: str | None = None


def member_dispatch_key(
    params: list[ParameterInfo],
    guards: list[DispatchGuard],
) -> tuple[str, ...]:
    """Return the stable arity/type key used to group value-dispatch branches."""
    spread_index = next((index for index, param in enumerate(params) if param.is_spread), None)
    if spread_index is None:
        return ("fixed", str(len(params))) + tuple(guard.key for guard in guards)
    if spread_index != len(params) - 1:
        return ("invalid",)
    return (
        ("varargs", str(spread_index))
        + tuple(guard.key for guard in guards[:spread_index])
        + (f"{guards[spread_index].key}:spread",)
    )


def varargs_value_guards_checkable(
    params: list[ParameterInfo],
    guards: list[DispatchGuard],
) -> bool:
    """Whether a varargs overload branch can be checked by runtime value guards."""
    spread_index = next((index for index, param in enumerate(params) if param.is_spread), None)
    if spread_index is None:
        return all(guard.condition_template is not None for guard in guards)
    if len(guards) > 1 and spread_index != len(params) - 1:
        return False
    if not all(guard.condition_template is not None for guard in guards[:spread_index]):
        return False
    spread_guard = guards[spread_index]
    return spread_guard.condition_template is not None and spread_guard.specificity > 0


def value_dispatch_branch_order_key(
    branch: tuple[JavaNode, list[ParameterInfo], list[DispatchGuard]],
) -> tuple[int, int, int, int]:
    """Sort value-dispatch branches from most specific to least specific."""
    _, params, guards = branch
    spread_index = next((index for index, param in enumerate(params) if param.is_spread), None)
    if spread_index is None:
        return (0, -sum(guard.specificity for guard in guards), len(params), 0)
    return (1, -spread_index, -sum(guard.specificity for guard in guards), len(params))


def value_dispatch_condition(guards: list[DispatchGuard], params: list[ParameterInfo]) -> str:
    """Render the boolean condition for one value-dispatch branch."""
    spread_index = next((index for index, param in enumerate(params) if param.is_spread), None)
    if spread_index is None:
        parts = [f"len(args) == {len(guards)}"]
        for index, guard in enumerate(guards):
            if guard.condition_template is not None:
                parts.append(guard.condition_template.format(arg=f"args[{index}]"))
        return " and ".join(parts)

    parts = [f"len(args) >= {spread_index}"]
    for index in range(spread_index):
        guard = guards[index]
        if guard.condition_template is not None:
            parts.append(guard.condition_template.format(arg=f"args[{index}]"))
    spread_guard = guards[spread_index]
    if spread_guard.condition_template is not None and spread_guard.specificity > 0:
        element_check = spread_guard.condition_template.format(arg="value")
        separate_values = f"all({element_check} for value in args[{spread_index}:])"
        array_value = (
            f"len(args) == {spread_index + 1} "
            f"and isinstance(args[{spread_index}], (list, tuple)) "
            f"and all({element_check} for value in args[{spread_index}])"
        )
        parts.append(f"(({array_value}) or {separate_values})")
    return " and ".join(parts)


def value_dispatch_assignments(
    params: list[ParameterInfo],
    *,
    member: JavaNode,
    indent: str,
) -> list[str]:
    """Render local assignments from ``*args`` for parameters used by a branch body."""
    body = method_body(member)
    body_text = body.text if body is not None else ""

    def should_assign(param: ParameterInfo) -> bool:
        return re.search(rf"\b{re.escape(param.raw_name)}\b", body_text) is not None

    spread_index = next((index for index, param in enumerate(params) if param.is_spread), None)
    if spread_index is None:
        return [
            f"{indent}{param.py_name} = args[{index}]"
            for index, param in enumerate(params)
            if should_assign(param)
        ]
    lines = [
        f"{indent}{params[index].py_name} = args[{index}]"
        for index in range(spread_index)
        if should_assign(params[index])
    ]
    spread_param = params[spread_index]
    if should_assign(spread_param):
        lines.append(
            f"{indent}{spread_param.py_name} = "
            f"None "
            f"if len(args) == {spread_index + 1} "
            f"and args[{spread_index}] is None "
            f"else "
            f"tuple(args[{spread_index}]) "
            f"if len(args) == {spread_index + 1} "
            f"and isinstance(args[{spread_index}], (list, tuple)) "
            f"else args[{spread_index}:]"
        )
    return lines


def dispatch_guard_for_parameter(param: ParameterInfo) -> DispatchGuard | None:
    """Choose the runtime-checkable guard for one Java overload parameter."""
    if java_type_is_array(param.java_type):
        return _array_dispatch_guard(param.java_type)

    simple = java_simple_type(param.java_type)
    simple_guard = _JAVA_SIMPLE_GUARDS.get(simple)
    if simple_guard is not None:
        return simple_guard

    erased = erase_py_type(param.py_type).removeprefix("*")
    base = erased.split(".")[-1]
    py_guard = _PY_TYPE_GUARDS.get(base)
    if py_guard is not None:
        return py_guard
    return DispatchGuard(f"opaque:{base}", 0)


def java_type_is_array(java_type: str) -> bool:
    """Return whether a Java type string denotes an array after annotation stripping."""
    stripped = _strip_java_type_annotations(java_type)
    return stripped.endswith("[]")


def _array_dispatch_guard(java_type: str) -> DispatchGuard:
    element = _java_array_element_simple_type(java_type)
    return _JAVA_ARRAY_ELEMENT_GUARDS.get(element, _PY_TYPE_GUARDS["list"])


def _java_array_element_simple_type(java_type: str) -> str:
    stripped = _strip_java_type_annotations(java_type)
    while stripped.endswith("[]"):
        stripped = stripped[:-2].strip()
    return stripped.rsplit(".", 1)[-1]


def _strip_java_type_annotations(java_type: str) -> str:
    return re.sub(r"@\w+(?:\([^)]*\))?\s*", "", java_type).strip()


_CHAR_GUARD = DispatchGuard(
    "char",
    50,
    "isinstance({arg}, str) and len({arg}) == 1",
)

_JAVA_SIMPLE_GUARDS: dict[str, DispatchGuard] = {
    "Character": _CHAR_GUARD,
    "CharSequence": DispatchGuard("str", 40, "isinstance({arg}, str)"),
    "String": DispatchGuard("str", 40, "isinstance({arg}, str)"),
    "char": _CHAR_GUARD,
}

_JAVA_ARRAY_ELEMENT_GUARDS: dict[str, DispatchGuard] = {
    "byte": DispatchGuard(
        "list:byte",
        40,
        (
            "isinstance({arg}, list) and "
            "all(isinstance(value, int) and not isinstance(value, bool) for value in {arg})"
        ),
    ),
    "char": DispatchGuard(
        "list:char",
        41,
        (
            "isinstance({arg}, list) and "
            "all(isinstance(value, str) and len(value) == 1 for value in {arg})"
        ),
    ),
    "String": DispatchGuard(
        "list:str",
        39,
        "isinstance({arg}, list) and all(isinstance(value, str) for value in {arg})",
    ),
}

_PY_TYPE_GUARDS: dict[str, DispatchGuard] = {
    "Any": DispatchGuard("object", 0),
    "Callable": DispatchGuard("Callable", 35, "callable({arg})"),
    "bool": DispatchGuard("bool", 45, "isinstance({arg}, bool)"),
    "callable": DispatchGuard("Callable", 35, "callable({arg})"),
    "dict": DispatchGuard("dict", 35, "isinstance({arg}, dict)"),
    "float": DispatchGuard(
        "float",
        35,
        "isinstance({arg}, (int, float)) and not isinstance({arg}, bool)",
    ),
    "int": DispatchGuard(
        "int",
        36,
        "isinstance({arg}, int) and not isinstance({arg}, bool)",
    ),
    "list": DispatchGuard("list", 35, "isinstance({arg}, list)"),
    "object": DispatchGuard("object", 0),
    "set": DispatchGuard("set", 35, "isinstance({arg}, set)"),
    "str": DispatchGuard("str", 40, "isinstance({arg}, str)"),
    "type": DispatchGuard("type", 35, "isinstance({arg}, type)"),
}
