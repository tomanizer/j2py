"""Statement translation package facade."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "INSTANCE_LOCK_ATTR",
    "TYPE_DECLARATION_NODES",
    "class_uses_synchronized_this",
    "instance_lock_init_line",
    "lock_expression_is_this",
    "translate_body",
    "translate_statement",
]


def __getattr__(name: str) -> Any:
    facade = import_module(f"{__name__}.facade")
    if not hasattr(facade, name):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(facade, name)
