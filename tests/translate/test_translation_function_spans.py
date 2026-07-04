"""Structural guardrails for split translation coordinators."""

from __future__ import annotations

import ast
from pathlib import Path

MAX_COORDINATOR_LINES = 120
TARGET_FUNCTIONS = [
    ("j2py/translate/classes/facade.py", "translate_class"),
    ("j2py/translate/classes/enums.py", "translate_enum"),
    ("j2py/translate/classes/interfaces.py", "translate_interface"),
    ("j2py/translate/expr/objects.py", "_translate_anonymous_class"),
    ("j2py/translate/classes/methods.py", "translate_method"),
    ("j2py/translate/stmt/facade.py", "translate_statement"),
    ("j2py/translate/classes/fields.py", "_translate_fields"),
    ("j2py/translate/expr/facade.py", "_translate_expression"),
]


def test_translation_coordinators_stay_split() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    oversized: list[str] = []
    for relative_path, function_name in TARGET_FUNCTIONS:
        function = _function_node(repo_root / relative_path, function_name)
        span = function.end_lineno - function.lineno + 1
        if span >= MAX_COORDINATOR_LINES:
            oversized.append(
                f"{relative_path}::{function_name} spans {span} lines",
            )

    assert not oversized, "\n".join(oversized)


def _function_node(path: Path, function_name: str) -> ast.FunctionDef:
    module = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef) and node.name == function_name:
            return node
    raise AssertionError(f"{path} does not define {function_name}")
