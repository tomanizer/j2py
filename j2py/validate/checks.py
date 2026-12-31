"""Validation pipeline for translated Python output."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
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

    def block_dependency(self, reason: str = "dependency syntax") -> None:
        """An imported module could not be checked reliably."""
        if not self.incomplete:
            self.incomplete = True
            self.mypy_ok = False
            self.mypy_errors.append(f"{self.path}: mypy validation incomplete ({reason})")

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
    output_root: Path | None = None,
    tier: ValidationTier = "full",
    use_mypy_daemon: bool | None = None,
) -> dict[Path, ValidationResult]:
    """Batch validation, with one uncached recheck for stale mypy paths."""
    imports: dict[Path, set[str]] = {path: set() for path in files}
    results = {
        path: _syntax_validation_result(
            source, path, tier=tier, imports=imports[path] if tier == "full" else None
        )
        for path, source in files.items()
    }
    syntax_ok_files = {path: source for path, source in files.items() if results[path].syntax_ok}
    if not syntax_ok_files or tier == "syntax":
        return results

    # A project may map a class to a bare import from a sibling module.
    # Adding an entire package to MYPYPATH gives every module in that
    # package two names. Expose only the specific, unambiguous aliases.
    imported: set[str] = set().union(*imports.values())
    relative_paths = _relative_validation_paths(files, output_root, imported)
    modules = {_module_name(p) for p in relative_paths.values()}
    bare = imported - modules
    aliases: dict[str, list[Path]] = {}
    for path, relative in relative_paths.items():
        if relative.stem in bare:
            aliases.setdefault(relative.stem, []).append(path)

    # A running daemon keeps its original MYPYPATH when the temporary
    # import root changes. It can silently type a missing sibling as Any.
    if aliases or imported & modules or any(name.startswith(".") for name in imported):
        use_mypy_daemon = False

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

        extra_paths = {
            temp_root / path.name: path
            for paths in aliases.values()
            if len(paths) == 1
            for path in paths
            if path in syntax_ok_files
        }
        _validate_tools(temp_root, temp_to_original, results, tier, use_mypy_daemon, extra_paths)
    if tier == "full" and (aliases or len(syntax_ok_files) != len(files)):
        # The Java graph can omit same-package references. Follow the actual
        # Python imports, including transitive ones, without loading any module.
        _block_missing_dependencies(relative_paths, imports, aliases, results)
    return results


def _module_name(path: Path) -> str:
    return ".".join(path.with_suffix("").parts).removesuffix(".__init__")


def _block_missing_dependencies(
    paths: dict[Path, Path],
    imports: dict[Path, set[str]],
    aliases: dict[str, list[Path]],
    results: dict[Path, ValidationResult],
) -> None:
    callers: dict[str, set[Path]] = {}
    modules = {_module_name(p) for p in paths.values()}
    for path, names in imports.items():
        for name in names:
            if name.startswith("."):
                depth = len(name) - len(name.lstrip("."))
                package = paths[path].parts[:-depth]
                name = ".".join((*package, name.lstrip(".")))
            callers.setdefault(name, set()).add(path)

    pending = [
        (path, "dependency syntax") for path, result in results.items() if not result.syntax_ok
    ]
    for name, candidates in aliases.items():
        if len(candidates) > 1:
            for path in callers.pop(name, set()):
                results[path].block_dependency("ambiguous import")
                pending.append((path, "ambiguous import"))
    while pending:
        dependency, reason = pending.pop()
        missing = paths[dependency]
        affected = callers.pop(_module_name(missing), set())
        if missing.stem not in modules:
            affected.update(callers.pop(missing.stem, set()))
        for path in affected:
            if results[path].syntax_ok:
                results[path].block_dependency(reason)
                pending.append((path, reason))


@dataclass(frozen=True)
class _MypyBatch:
    sources: tuple[Path, ...]
    root: Path


def _validate_tools(
    target: Path,
    temp_to_original: dict[Path, Path],
    results: dict[Path, ValidationResult],
    tier: ValidationTier,
    use_mypy_daemon: bool | None,
    aliases: dict[Path, Path] | None = None,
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
        batch = _MypyBatch(tuple(temp_to_original), target) if target.is_dir() else None
        staged = dict(temp_to_original)
        if aliases:
            sources = {original: temp for temp, original in temp_to_original.items()}
            for alias, original in aliases.items():
                with alias.open("xb") as mirror:
                    mirror.write(sources[original].read_bytes())
                staged[alias] = original
        outcome = _run_mypy(target, use_daemon=use_mypy_daemon, batch=batch)
        mypy_by_path, mypy_incomplete = _checked_errors("mypy", target, staged, outcome, batch)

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


def _syntax_validation_result(
    source: str, path: Path, *, tier: ValidationTier, imports: set[str] | None = None
) -> ValidationResult:
    result = ValidationResult(path=path, tier=tier)
    try:
        tree = ast.parse(source)
        if imports is not None:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    module = "." * node.level + (node.module or "")
                    imports.add(module)
                    prefix = module + "." if node.module else module
                    imports.update(prefix + alias.name for alias in node.names)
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


def _relative_validation_paths(
    paths: Iterable[Path], output_root: Path | None = None, imported: set[str] | None = None
) -> dict[Path, Path]:
    path_list = list(paths)
    if not path_list:
        return {}
    # Normalize '..' before staging, without following links in user output paths.
    absolute_paths = [Path(os.path.abspath(path)) for path in path_list]
    if len(set(absolute_paths)) != len(absolute_paths):
        raise ValueError("Two validation inputs refer to the same file")
    if output_root is None and all(not p.is_absolute() and ".." not in p.parts for p in path_list):
        output_root = Path.cwd()
    common_parent = (
        Path(os.path.abspath(output_root))
        if output_root is not None
        else Path(os.path.commonpath([str(path.parent) for path in absolute_paths]))
    )
    if output_root is None and imported:
        # Direct callers with absolute paths may omit the output root.
        # Keep a shared package prefix if another staged file imports it.
        for parent in common_parent.parents:
            if any(_module_name(p.relative_to(parent)) in imported for p in absolute_paths):
                common_parent = parent
    return {
        original_path: absolute_path.relative_to(common_parent)
        for original_path, absolute_path in zip(path_list, absolute_paths, strict=True)
    }


def _checked_errors(
    tool: str,
    target: Path,
    temp_to_original: dict[Path, Path],
    outcome: tuple[bool, list[str]],
    batch: _MypyBatch | None = None,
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
        retry_ok, fresh = _run_plain_mypy(batch or target, uncached=True)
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


def _checker_output(
    command: list[str], *, mypy: Path | _MypyBatch | None = None
) -> tuple[int, list[str]]:
    try:
        env = None
        if isinstance(mypy, _MypyBatch):
            # An explicit list includes packages (e.g. node_modules) that mypy
            # silently excludes during recursive discovery. Use a response file
            # to avoid the platform's command length limit on large migrations.
            sources = sorted(map(str, mypy.sources))
            if any(len(name.splitlines()) != 1 for name in sources):
                return 2, []
            with tempfile.NamedTemporaryFile(
                dir=mypy.root, mode="w", encoding="utf-8", delete=False
            ) as manifest:
                manifest.write("\n".join(sources))
            env = _mypy_environment()
            env = {**env, "MYPYPATH": os.pathsep.join((str(mypy.root), env["MYPYPATH"]))}
            command = [*command, "--explicit-package-bases", "@" + manifest.name]
        elif mypy is not None:
            env = _mypy_environment()
            command = [*command, str(mypy)]
        proc = subprocess.run(command, env=env, capture_output=True, text=True)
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
            "--config",
            "exclude = []",
            "--output-format=concise",
            str(path),
        ]
    )
    errors = []
    malformed = False
    for line in output:
        if re.search(r":\d+:\d+: ", line):
            errors.append(line)
        elif re.search(r"\.pyi?:|^error:|^ruff failed", line):
            malformed = True
    if status not in (0, 1) or malformed:
        errors.append("ruff did not complete")
    return status == 0 and not malformed, errors


def _run_mypy(
    path: Path, *, use_daemon: bool | None = None, batch: _MypyBatch | None = None
) -> tuple[bool, list[str]]:
    if use_daemon is None:
        use_daemon = os.environ.get("J2PY_VALIDATE_DAEMON") == "1"
    if use_daemon and _dmypy_available():
        ok, errors = _run_dmypy(batch or path)
        if ok or errors:
            return ok, errors
        # Daemon failed without normal mypy diagnostics; fall back to plain mypy.
    return _run_plain_mypy(batch or path)


def _dmypy_available() -> bool:
    return shutil.which("dmypy") is not None


def _mypy_environment() -> dict[str, str]:
    """Make generated runtime imports resolvable before the CLI writes the module."""
    runtime = Path(__file__).resolve().parents[1] / "translate" / "runtime"
    paths = [str(runtime)]
    if existing := os.environ.get("MYPYPATH"):
        paths.append(existing)
    return {**os.environ, "MYPYPATH": os.pathsep.join(paths)}


def _run_plain_mypy(path: Path | _MypyBatch, *, uncached: bool = False) -> tuple[bool, list[str]]:
    command = [sys.executable, "-m", "mypy", "--ignore-missing-imports", "--no-error-summary"]
    if uncached:
        command.extend(["--no-incremental", "--cache-dir", os.devnull])
    status, output = _checker_output(command, mypy=path)
    return _mypy_result(status, output, daemon=False)


def _run_dmypy(path: Path | _MypyBatch) -> tuple[bool, list[str]]:
    status, output = _checker_output(
        ["dmypy", "run", "--", "--ignore-missing-imports", "--no-error-summary"], mypy=path
    )
    return _mypy_result(status, output, daemon=True)


def _mypy_result(status: int, output: list[str], *, daemon: bool) -> tuple[bool, list[str]]:
    errors = []
    malformed = False
    for line in output:
        if ": error:" in line and not line.startswith("dmypy:"):
            errors.append(line)
        elif re.search(r"(?:^|:)\s*error:", line):
            malformed = True
    if daemon and not errors and (status or malformed):
        return False, []  # Retry a failed daemon invocation with plain mypy.
    if status not in (0, 1) or malformed:
        errors.append("mypy did not complete")
    return status == 0 and not malformed, errors
