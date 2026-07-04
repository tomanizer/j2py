"""Overload translation package facade."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = ["overload_call_targets_for_group", "translate_overloaded_members"]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    facade = import_module(f"{__name__}.facade")
    return getattr(facade, name)


def __dir__() -> list[str]:
    return sorted(list(globals().keys()) + __all__)
