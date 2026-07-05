"""Compatibility and structure coverage for expression/stream routers."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_expr_ops_facade_preserves_direct_import_surface() -> None:
    from j2py.translate.expr import ops as expr_ops
    from j2py.translate.expr.assignments import (
        _desugar_embedded_assign,
        _translate_assignment_expression,
        _translate_update_expression,
    )
    from j2py.translate.expr.binary import _translate_binary_expression
    from j2py.translate.expr.switch import (
        _switch_condition,
        _switch_label_values,
        _translate_switch_expression,
    )

    assert expr_ops._desugar_embedded_assign is _desugar_embedded_assign
    assert expr_ops._switch_condition is _switch_condition
    assert expr_ops._switch_label_values is _switch_label_values
    assert expr_ops._translate_assignment_expression is _translate_assignment_expression
    assert expr_ops._translate_binary_expression is _translate_binary_expression
    assert expr_ops._translate_switch_expression is _translate_switch_expression
    assert callable(expr_ops._translate_ternary_expression)
    assert callable(expr_ops._translate_unary_expression)
    assert expr_ops._translate_update_expression is _translate_update_expression


def test_expr_and_stream_micro_modules_stay_folded() -> None:
    obsolete_modules = [
        REPO_ROOT / "j2py/translate/expr/conditionals.py",
        REPO_ROOT / "j2py/translate/expr/unary.py",
        REPO_ROOT / "j2py/translate/stream/sources.py",
    ]
    existing = [path for path in obsolete_modules if path.exists()]
    assert not existing, f"Obsolete modules still exist: {existing}"

    checked_dirs = [
        REPO_ROOT / "j2py/translate/expr",
        REPO_ROOT / "j2py/translate/stream",
    ]
    violations = []
    for directory in checked_dirs:
        for path in directory.glob("*.py"):
            if path.name == "__init__.py":
                continue
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            if line_count < 50:
                violations.append(f"{path.relative_to(REPO_ROOT)} has {line_count} lines")

    assert not violations, (
        "expr/stream modules must stay above the micro-module floor: " + "; ".join(violations)
    )
