"""Class translation package facade."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "FieldInfo",
    "ParameterInfo",
    "collect_file_class_static_methods",
    "field_infos_from_declaration",
    "top_level_classes",
    "translate_class",
    "translate_overloaded_members",
]


def __getattr__(name: str) -> Any:
    facade = import_module(f"{__name__}.facade")
    if not hasattr(facade, name):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(facade, name)
