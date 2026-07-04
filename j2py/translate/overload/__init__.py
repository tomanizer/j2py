"""Overload translation package facade."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = ["overload_call_targets_for_group", "translate_overloaded_members"]


def __getattr__(name: str) -> Any:
    facade = import_module(f"{__name__}.facade")
    if not hasattr(facade, name):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(facade, name)
