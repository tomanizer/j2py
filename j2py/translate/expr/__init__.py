"""Expression translation package facade."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = ["infer_expression_py_type", "translate_expression"]


def __getattr__(name: str) -> Any:
    facade = import_module(f"{__name__}.facade")
    if not hasattr(facade, name):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(facade, name)
