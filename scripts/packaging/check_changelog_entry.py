"""Fail feat/fix PRs that change library code without a changelog entry."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CHANGELOG_PATH = "CHANGELOG.md"
SKIP_LABEL = "skip-changelog"
USER_VISIBLE_PREFIXES = ("feat", "fix")


@dataclass(frozen=True)
class PullRequestChange:
    title: str
    labels: tuple[str, ...]
    changed_files: tuple[str, ...]


def changelog_errors(change: PullRequestChange) -> list[str]:
    """Return changelog policy errors for a pull request change set."""
    labels = {label.lower() for label in change.labels}
    if SKIP_LABEL in labels:
        return []
    if not _has_user_visible_title(change.title):
        return []
    if not any(path.startswith("j2py/") for path in change.changed_files):
        return []
    if CHANGELOG_PATH in change.changed_files:
        return []
    return [
        (
            "feat/fix PRs that touch j2py/ must update CHANGELOG.md "
            f"or carry the {SKIP_LABEL!r} label"
        )
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base",
        default=_default_base_ref(),
        help="Git base ref used to compute changed files.",
    )
    parser.add_argument("--head", default="HEAD", help="Git head ref used to compute changes.")
    parser.add_argument("--event-path", type=Path, default=_default_event_path())
    parser.add_argument("--title", default=None, help="PR title override for tests/local checks.")
    parser.add_argument("--label", action="append", default=[], help="PR label override.")
    parser.add_argument(
        "--changed-file",
        action="append",
        default=[],
        help="Changed file override; repeat for multiple files.",
    )
    args = parser.parse_args(argv)

    event = _load_event(args.event_path)
    title = args.title if args.title is not None else _event_title(event)
    labels = tuple(args.label) if args.label else _event_labels(event)
    if not title:
        print("No pull request title found; skipping changelog guard.")
        return 0

    changed_files = (
        tuple(args.changed_file)
        if args.changed_file
        else tuple(_changed_files(args.base, args.head))
    )
    errors = changelog_errors(PullRequestChange(title, labels, changed_files))
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print("Changelog guard passed.")
    return 0


def _has_user_visible_title(title: str) -> bool:
    prefix = title.split(":", 1)[0]
    bare_prefix = prefix.split("(", 1)[0].lower()
    return bare_prefix in USER_VISIBLE_PREFIXES and ":" in title


def _load_event(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def _event_title(event: dict[str, Any]) -> str | None:
    pull_request = event.get("pull_request")
    if not isinstance(pull_request, dict):
        return None
    title = pull_request.get("title")
    return title if isinstance(title, str) else None


def _event_labels(event: dict[str, Any]) -> tuple[str, ...]:
    pull_request = event.get("pull_request")
    if not isinstance(pull_request, dict):
        return ()
    labels = pull_request.get("labels")
    if not isinstance(labels, list):
        return ()
    names: list[str] = []
    for label in labels:
        if not isinstance(label, dict):
            continue
        name = label.get("name")
        if isinstance(name, str):
            names.append(name)
    return tuple(names)


def _changed_files(base: str, head: str) -> list[str]:
    try:
        completed = subprocess.run(
            ["git", "diff", "--name-only", f"{base}...{head}"],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        suffix = f": {stderr}" if stderr else ""
        print(f"git diff failed{suffix}", file=sys.stderr)
        raise
    return [line for line in completed.stdout.splitlines() if line]


def _default_base_ref() -> str:
    base_ref = os.environ.get("GITHUB_BASE_REF")
    return f"origin/{base_ref}" if base_ref else "origin/main"


def _default_event_path() -> Path | None:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    return Path(event_path) if event_path else None


if __name__ == "__main__":
    raise SystemExit(main())
