"""Tests for the changelog guard."""

from __future__ import annotations

import sys
from pathlib import Path


def _load_module():
    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts/packaging")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import check_changelog_entry

    return check_changelog_entry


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


def test_changed_files_reports_git_diff_stderr(monkeypatch, capsys) -> None:
    module = _load_module()

    def fail_git_diff(*_args, **_kwargs) -> None:
        raise module.subprocess.CalledProcessError(
            128,
            ["git", "diff"],
            stderr="fatal: bad revision 'origin/main...HEAD'\n",
        )

    monkeypatch.setattr(module.subprocess, "run", fail_git_diff)

    try:
        module._changed_files("origin/main", "HEAD")
    except module.subprocess.CalledProcessError:
        pass
    else:  # pragma: no cover - defensive assertion for unexpected success
        raise AssertionError("expected git diff failure")

    assert "git diff failed: fatal: bad revision" in capsys.readouterr().err
