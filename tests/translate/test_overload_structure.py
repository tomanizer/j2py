"""Structural checks for the overload translation package."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OVERLOAD_ROOT = REPO_ROOT / "j2py" / "translate" / "overload"
PKG_ROOT = REPO_ROOT / "j2py"


def _module_name(path: Path) -> str:
    rel = path.relative_to(REPO_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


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


def test_overload_modules_do_not_import_sibling_private_names() -> None:
    offenders: list[str] = []
    for path in sorted(OVERLOAD_ROOT.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.module is None or not node.module.startswith("j2py.translate.overload"):
                continue
            private_names = sorted(alias.name for alias in node.names if alias.name.startswith("_"))
            if private_names:
                rel = path.relative_to(REPO_ROOT)
                offenders.append(f"{rel}:{node.lineno} imports {', '.join(private_names)}")
    assert not offenders, "overload sibling imports must use public seams: " + "; ".join(offenders)


def test_external_overload_consumers_use_package_facade() -> None:
    offenders: list[str] = []
    for path in sorted(PKG_ROOT.rglob("*.py")):
        if OVERLOAD_ROOT in path.parents:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.module and node.module.startswith("j2py.translate.overload."):
                rel = path.relative_to(REPO_ROOT)
                offenders.append(f"{rel}:{node.lineno} imports {node.module}")
    assert not offenders, "external overload consumers must import j2py.translate.overload facade"
