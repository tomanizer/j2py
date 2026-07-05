"""Overload translation package facade."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from j2py.translate.overload.facade import (
        overload_call_targets_for_group as overload_call_targets_for_group,
    )
    from j2py.translate.overload.facade import (
        translate_overloaded_members as translate_overloaded_members,
    )
    from j2py.translate.overload.signatures import erase_py_type as erase_py_type

__all__ = ["erase_py_type", "overload_call_targets_for_group", "translate_overloaded_members"]

_PUBLIC_MODULES = {
    "erase_py_type": "signatures",
    "overload_call_targets_for_group": "facade",
    "translate_overloaded_members": "facade",
}


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(f"{__name__}.{_PUBLIC_MODULES[name]}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(list(globals().keys()) + __all__)
