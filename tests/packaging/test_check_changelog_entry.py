"""Tests for the changelog guard."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module():
    path = Path(__file__).resolve().parents[2] / "scripts/packaging/check_changelog_entry.py"
    spec = importlib.util.spec_from_file_location("check_changelog_entry", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_feat_pr_touching_j2py_requires_changelog() -> None:
    module = _load_module()

    errors = module.changelog_errors(
        module.PullRequestChange(
            title="feat: add parser support",
            labels=(),
            changed_files=("j2py/parse/java_ast.py",),
        )
    )

    assert errors == [
        "feat/fix PRs that touch j2py/ must update CHANGELOG.md or carry the 'skip-changelog' label"
    ]


def test_skip_changelog_label_bypasses_guard() -> None:
    module = _load_module()

    errors = module.changelog_errors(
        module.PullRequestChange(
            title="fix: tune internal import boundary",
            labels=("skip-changelog",),
            changed_files=("j2py/translate/expr_calls.py",),
        )
    )

    assert errors == []


def test_changelog_entry_satisfies_guard() -> None:
    module = _load_module()

    errors = module.changelog_errors(
        module.PullRequestChange(
            title="fix: preserve field lookup",
            labels=(),
            changed_files=("j2py/translate/name_resolution.py", "CHANGELOG.md"),
        )
    )

    assert errors == []


def test_docs_only_feat_title_does_not_require_changelog() -> None:
    module = _load_module()

    errors = module.changelog_errors(
        module.PullRequestChange(
            title="feat: update migration guide",
            labels=(),
            changed_files=("docs/SPRING_CONVERSION.md",),
        )
    )

    assert errors == []


def test_non_feat_fix_title_does_not_require_changelog() -> None:
    module = _load_module()

    errors = module.changelog_errors(
        module.PullRequestChange(
            title="[codex] Share helper implementation",
            labels=(),
            changed_files=("j2py/translate/expr_calls.py",),
        )
    )

    assert errors == []
