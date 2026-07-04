"""Structural checks for the overload translation package."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OVERLOAD_ROOT = REPO_ROOT / "j2py" / "translate" / "overload"


def test_overload_functions_stay_below_refactor_threshold() -> None:
    violations: list[str] = []
    for path in sorted(OVERLOAD_ROOT.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or node.end_lineno is None:
                continue
            line_count = node.end_lineno - node.lineno + 1
            if line_count >= 120:
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}:{node.lineno} {node.name} spans {line_count} lines")
    assert not violations, "overload helpers must stay below 120 lines: " + "; ".join(violations)
