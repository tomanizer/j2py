"""Validation pipeline for translated Python output."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

ValidationTier = Literal["syntax", "lint", "full"]


@dataclass
class ValidationResult:
    path: Path
    tier: ValidationTier = "full"
    syntax_ok: bool = False
    mypy_ok: bool = False
    ruff_ok: bool = False
    syntax_errors: list[str] = field(default_factory=list)
    mypy_errors: list[str] = field(default_factory=list)
    ruff_errors: list[str] = field(default_factory=list)
    # Whether the external checkers were importable in this environment. When False the
    # corresponding check was skipped (not failed) — mypy/ruff are optional runtime deps
    # (`pip install 'j2py-converter[validate]'`), so a missing tool must not be reported
    # as a translation error.
    ruff_available: bool = True
    mypy_available: bool = True
    ruff_skipped_reason: str | None = None
    mypy_skipped_reason: str | None = None
    incomplete: bool = False

    @property
    def ok(self) -> bool:
        # An unavailable tool cannot clear previously recorded failures.
        if self.incomplete or self.syntax_errors or self.ruff_errors or self.mypy_errors:
            return False
        ruff_ok = self.ruff_ok or self.ruff_skipped_reason is not None
        mypy_ok = self.mypy_ok or self.mypy_skipped_reason is not None
        return self.syntax_ok and ruff_ok and mypy_ok

    @property
    def skipped_checks(self) -> list[str]:
        """Names of checks skipped because their tool was unavailable or tier-excluded."""
        skipped = []
        if self.ruff_skipped_reason is not None:
            skipped.append("ruff")
        if self.mypy_skipped_reason is not None:
            skipped.append("mypy")
        return skipped

    @property
    def skipped_by_tier(self) -> list[str]:
        """Names of checks intentionally skipped by the configured validation tier."""
        skipped = []
        if self.ruff_skipped_reason == "tier":
            skipped.append("ruff")
        if self.mypy_skipped_reason == "tier":
            skipped.append("mypy")
        return skipped

    @property
    def skipped_unavailable(self) -> list[str]:
        """Names of checks skipped because their checker was not installed."""
        skipped = []
        if self.ruff_skipped_reason == "unavailable":
            skipped.append("ruff")
        if self.mypy_skipped_reason == "unavailable":
            skipped.append("mypy")
        return skipped


def _tool_available(module: str) -> bool:
    """Whether an optional checker (``ruff``/``mypy``) is importable in this environment."""
    return importlib.util.find_spec(module) is not None


def validate_source(
    source: str,
    path: Path | None = None,
    *,
    tier: ValidationTier = "full",
    use_mypy_daemon: bool | None = None,
) -> ValidationResult:
    """Run all validation checks on Python source text."""
    p = path or Path("<string>")
    result = _syntax_validation_result(source, p, tier=tier)
    if not result.syntax_ok or tier == "syntax":
        return result

    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".py", mode="w", encoding="utf-8", delete=False) as f:
        f.write(source)
        tmp = Path(f.name)

    try:
        _validate_tools(tmp, {tmp: p}, {p: result}, tier, use_mypy_daemon)
    finally:
        tmp.unlink(missing_ok=True)

    return result


def validate_directory(
    files: dict[Path, str],
    *,
    tier: ValidationTier = "full",
    use_mypy_daemon: bool | None = None,
) -> dict[Path, ValidationResult]:
    """Batch validation, with one uncached recheck for stale mypy paths."""
    results = {
        path: _syntax_validation_result(source, path, tier=tier) for path, source in files.items()
    }
    syntax_ok_files = {path: source for path, source in files.items() if results[path].syntax_ok}
    if not syntax_ok_files or tier == "syntax":
        return results

    import tempfile

    relative_paths = _relative_validation_paths(syntax_ok_files.keys())
    with tempfile.TemporaryDirectory() as tmpdir:
        temp_root = Path(tmpdir)
        temp_to_original: dict[Path, Path] = {}
        for original_path, source in syntax_ok_files.items():
            temp_path = temp_root / relative_paths[original_path]
            temp_path.parent.mkdir(parents=True, exist_ok=True)
            # A case-insensitive filesystem can alias distinct input paths.
            with temp_path.open("x", encoding="utf-8") as staged:
                staged.write(source)
            temp_to_original[temp_path] = original_path

        _validate_tools(temp_root, temp_to_original, results, tier, use_mypy_daemon)
    return results


def _validate_tools(
    target: Path,
    temp_to_original: dict[Path, Path],
    results: dict[Path, ValidationResult],
    tier: ValidationTier,
    use_mypy_daemon: bool | None,
) -> None:
    ruff_available = _tool_available("ruff")
    mypy_available = tier == "full" and _tool_available("mypy")
    ruff_by_path: dict[Path, list[str]] = {}
    mypy_by_path: dict[Path, list[str]] = {}
    ruff_incomplete = mypy_incomplete = False
    if ruff_available:
        ruff_by_path, ruff_incomplete = _checked_errors(
            "ruff", target, temp_to_original, _run_ruff(target)
        )
    if mypy_available:
        outcome = _run_mypy(target, use_daemon=use_mypy_daemon)
        mypy_by_path, mypy_incomplete = _checked_errors("mypy", target, temp_to_original, outcome)

    for path in temp_to_original.values():
        result = results[path]
        result.incomplete = ruff_incomplete or mypy_incomplete
        result.ruff_available = ruff_available
        result.mypy_available = mypy_available
        result.ruff_errors = ruff_by_path.get(path, [])
        result.mypy_errors = mypy_by_path.get(path, [])
        if ruff_available:
            result.ruff_ok = not result.ruff_errors
        else:
            result.ruff_skipped_reason = result.ruff_skipped_reason or "unavailable"
        if mypy_available:
            result.mypy_ok = not result.mypy_errors
        else:
            result.mypy_skipped_reason = result.mypy_skipped_reason or "unavailable"


def validate_file(
    path: Path,
    *,
    tier: ValidationTier = "full",
    use_mypy_daemon: bool | None = None,
) -> ValidationResult:
    return validate_source(
        path.read_text(encoding="utf-8"),
        path,
        tier=tier,
        use_mypy_daemon=use_mypy_daemon,
    )


def _syntax_validation_result(source: str, path: Path, *, tier: ValidationTier) -> ValidationResult:
    result = ValidationResult(path=path, tier=tier)
    try:
        ast.parse(source)
        result.syntax_ok = True
        _mark_tier_skips(result, tier)
    except SyntaxError as e:
        result.syntax_errors.append(f"SyntaxError: {e}")
    return result


def _mark_tier_skips(result: ValidationResult, tier: ValidationTier) -> None:
    if tier == "syntax":
        result.ruff_skipped_reason = "tier"
        result.mypy_skipped_reason = "tier"
    elif tier == "lint":
        result.mypy_skipped_reason = "tier"


def _relative_validation_paths(paths: Iterable[Path]) -> dict[Path, Path]:
    path_list = list(paths)
    if not path_list:
        return {}
    # Normalize '..' before staging, without following links in user output paths.
    absolute_paths = [Path(os.path.abspath(path)) for path in path_list]
    if len(set(absolute_paths)) != len(absolute_paths):
        raise ValueError("Two validation inputs refer to the same file")
    common_parent = Path(os.path.commonpath([str(path.parent) for path in absolute_paths]))
    return {
        original_path: absolute_path.relative_to(common_parent)
        for original_path, absolute_path in zip(path_list, absolute_paths, strict=True)
    }


def _checked_errors(
    tool: str,
    target: Path,
    temp_to_original: dict[Path, Path],
    outcome: tuple[bool, list[str]],
) -> tuple[dict[Path, list[str]], bool]:
    """Return the per-file errors and whether the checker left any file unverified."""
    ok, errors = outcome
    mapped = _errors_by_original_path(errors, temp_to_original)
    if sum(map(len, mapped.values())) == len(errors) and (ok or errors):
        return mapped, False

    if (
        tool == "mypy"
        and target.is_dir()
        and errors
        and all(": error:" in error for error in errors)
    ):
        # A warm cache can replay diagnostics from a deleted temporary directory.
        # Only a new check on these exact inputs can disambiguate same-named files.
        retry_ok, fresh = _run_plain_mypy(target, uncached=True)
        rechecked = _errors_by_original_path(fresh, temp_to_original)
        if (
            not retry_ok
            and sum(map(len, rechecked.values())) == len(fresh)
            and _mypy_diagnostics(errors, target) <= _mypy_diagnostics(fresh, target)
            and all(Counter(mapped[p]) <= Counter(rechecked[p]) for p in mapped)
        ):
            return rechecked, False
        for path, messages in rechecked.items():
            mapped[path].extend(message for message in messages if message not in mapped[path])

    # Never leak checker stderr, configuration details or obsolete temporary paths.
    if errors and errors[-1].endswith(" did not complete"):
        reason = "checker did not complete"
    else:
        reason = "unattributed diagnostics" if errors else "no usable diagnostics"
    for path in mapped:
        mapped[path].append(f"{path}: {tool} validation incomplete ({reason})")
    return mapped, True


def _mypy_diagnostics(errors: list[str], target: Path) -> Counter[tuple[Path, str]]:
    """Ignore only the temporary root name. Preserve packages, positions and counts."""
    counts: Counter[tuple[Path, str]] = Counter()
    cwd = Path.cwd()
    for error in errors:
        location, _, message = error.partition(": error:")
        path = cwd / location
        if path.is_relative_to(target.parent):
            # Cached mypy results name a sibling of the current temporary directory.
            path = Path(*path.relative_to(target.parent).parts[1:])
        counts[path, message] += 1
    return counts


def _errors_by_original_path(
    errors: list[str],
    temp_to_original: dict[Path, Path],
) -> dict[Path, list[str]]:
    by_path: dict[Path, list[str]] = {path: [] for path in temp_to_original.values()}
    if not errors:
        return by_path
    cwd = Path.cwd()
    for error in errors:
        # Ruff can abbreviate paths beneath cwd. Only match exact staged files,
        # including the whole package path. Never follow a reported path on disk.
        name = re.split(r":(?=\d+:| error:)", error, maxsplit=1)[0]
        original = temp_to_original.get(cwd / name)
        if original is not None:
            by_path[original].append(f"{original}{error[len(name) :]}")
    return by_path


def _checker_output(command: list[str], *, mypy: bool = False) -> tuple[int, list[str]]:
    try:
        proc = subprocess.run(
            command, env=_mypy_environment() if mypy else None, capture_output=True, text=True
        )
    except OSError:
        return 2, []
    return proc.returncode, proc.stdout.splitlines() + proc.stderr.splitlines()


def _run_ruff(path: Path) -> tuple[bool, list[str]]:
    # --isolated ignores user configuration. Concise findings include a row and column.
    status, output = _checker_output(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "E,F",
            "--isolated",
            "--output-format=concise",
            str(path),
        ]
    )
    errors = [line for line in output if re.search(r":\d+:\d+: ", line)]
    if status not in (0, 1):
        errors.append("ruff did not complete")
    return status == 0, errors


def _run_mypy(path: Path, *, use_daemon: bool | None = None) -> tuple[bool, list[str]]:
    if use_daemon is None:
        use_daemon = os.environ.get("J2PY_VALIDATE_DAEMON") == "1"
    if use_daemon and _dmypy_available():
        ok, errors = _run_dmypy(path)
        if ok or errors:
            return ok, errors
        # Daemon failed without normal mypy diagnostics; fall back to plain mypy.
    return _run_plain_mypy(path)


def _dmypy_available() -> bool:
    return shutil.which("dmypy") is not None


def _mypy_environment() -> dict[str, str]:
    """Make generated runtime imports resolvable before the CLI writes the module."""
    runtime = Path(__file__).resolve().parents[1] / "translate" / "runtime"
    paths = [str(runtime)]
    if existing := os.environ.get("MYPYPATH"):
        paths.append(existing)
    return {**os.environ, "MYPYPATH": os.pathsep.join(paths)}


def _run_plain_mypy(path: Path, *, uncached: bool = False) -> tuple[bool, list[str]]:
    command = [sys.executable, "-m", "mypy", "--ignore-missing-imports", "--no-error-summary"]
    if uncached:
        command.extend(["--no-incremental", "--cache-dir", os.devnull])
    status, output = _checker_output([*command, str(path)], mypy=True)
    errors = [line for line in output if ": error:" in line]
    if status not in (0, 1):
        errors.append("mypy did not complete")
    return status == 0, errors


def _run_dmypy(path: Path) -> tuple[bool, list[str]]:
    status, output = _checker_output(
        ["dmypy", "run", "--", "--ignore-missing-imports", "--no-error-summary", str(path)],
        mypy=True,
    )
    errors = [line for line in output if ": error:" in line and not line.startswith("dmypy:")]
    if status not in (0, 1) and errors:
        errors.append("dmypy did not complete")
    return status == 0, errors
