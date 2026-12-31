"""Tests for translated Python validation checks."""

import os
import subprocess
from pathlib import Path

import pytest

import j2py.validate.checks as checks
from j2py.validate.checks import validate_directory, validate_file, validate_source


def test_validate_source_reports_syntax_error_without_tool_checks(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    result = validate_source("def broken(:\n")

    assert not result.ok
    assert not result.syntax_ok
    assert result.syntax_errors
    assert not result.ruff_ok
    assert not result.mypy_ok


def test_validate_source_skips_missing_tools_without_failing(monkeypatch) -> None:
    # ruff/mypy are optional runtime deps; when absent the checks are skipped, not failed.
    monkeypatch.setattr(checks, "_tool_available", lambda module: False)
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    result = validate_source("value: int = 1\n")

    assert result.ok  # syntax passed; skipped tool checks do not block
    assert not result.ruff_available
    assert not result.mypy_available
    assert result.skipped_checks == ["ruff", "mypy"]
    assert result.ruff_errors == []
    assert result.mypy_errors == []


def test_validate_directory_skips_missing_tools_without_failing(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_tool_available", lambda module: False)
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    results = validate_directory({Path("a.py"): "value: int = 1\n"})
    result = results[Path("a.py")]

    assert result.ok
    assert result.skipped_checks == ["ruff", "mypy"]


def test_validate_source_runs_ruff_and_mypy_for_valid_python(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kwargs: (True, []))

    result = validate_source("value: int = 1\n")

    assert result.ok
    assert result.syntax_ok
    assert result.ruff_ok
    assert result.ruff_available
    assert result.mypy_available
    assert result.skipped_checks == []
    assert result.mypy_ok


def test_validate_file_reads_source(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "sample.py"
    path.write_text("value = 1\n")
    monkeypatch.setattr(checks, "_run_ruff", lambda checked: (checked.exists(), []))
    monkeypatch.setattr(checks, "_run_mypy", lambda checked, **kwargs: (checked.exists(), []))

    result = validate_file(path)

    assert result.ok
    assert result.path == path


def test_validate_directory_runs_tools_once_and_maps_errors(
    tmp_path: Path,
    monkeypatch,
) -> None:
    output = tmp_path / "out"
    good = output / "com" / "example" / "good.py"
    ruff_bad = output / "com" / "example" / "ruff_bad.py"
    mypy_bad = output / "org" / "example" / "mypy_bad.py"
    calls: list[Path] = []

    def fake_ruff(path: Path) -> tuple[bool, list[str]]:
        calls.append(path)
        return False, [
            f"{path / 'com' / 'example' / 'ruff_bad.py'}:1:1: F821 Undefined name `x`",
        ]

    def fake_mypy(path: Path, **kwargs: object) -> tuple[bool, list[str]]:
        calls.append(path)
        return False, [
            f"{path / 'org' / 'example' / 'mypy_bad.py'}:1: error: bad type",
        ]

    monkeypatch.setattr(checks, "_run_ruff", fake_ruff)
    monkeypatch.setattr(checks, "_run_mypy", fake_mypy)

    results = validate_directory(
        {
            good: "value: int = 1\n",
            ruff_bad: "x\n",
            mypy_bad: "value: str = 1\n",
        }
    )

    assert len(calls) == 2
    assert results[good].ok
    assert not results[ruff_bad].ok
    assert results[ruff_bad].ruff_errors == [
        f"{ruff_bad}:1:1: F821 Undefined name `x`",
    ]
    assert results[ruff_bad].mypy_ok
    assert not results[mypy_bad].ok
    assert results[mypy_bad].mypy_errors == [
        f"{mypy_bad}:1: error: bad type",
    ]
    assert results[mypy_bad].ruff_ok


def test_directory_mypy_reports_current_paths_with_a_warm_cache(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MYPY_CACHE_DIR", str(tmp_path / "cache"))
    for output in (tmp_path / "cold", tmp_path / "warm"):
        bad = output / "left" / "Item.py"
        good = output / "right" / "Item.py"
        files = {
            bad.with_name("__init__.py"): "",
            good.with_name("__init__.py"): "",
            bad: 'value: int = "wrong type"\n',
            good: "value: int = 1\n",
        }
        results = validate_directory(files, use_mypy_daemon=False)
        assert not results[bad].ok
        assert not results[bad].mypy_ok
        (error,) = results[bad].mypy_errors
        assert error.startswith(f"{bad}:1: error:")
        assert "Incompatible types" in error
        assert all(results[path].ok for path in files if path != bad)
        assert not output.exists()


@pytest.mark.parametrize("tool", ["ruff", "mypy"])
def test_checker_failure_without_diagnostics_never_passes(tool, monkeypatch) -> None:
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (tool != "ruff", []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kwargs: (tool != "mypy", []))
    path = Path("sample.py")
    for result in (validate_directory({path: "x = 1"})[path], validate_source("x = 1", path)):
        assert not result.ok
        assert result.skipped_checks == []
        assert result.ruff_ok == (tool != "ruff")
        assert result.mypy_ok == (tool != "mypy")
        (error,) = result.ruff_errors + result.mypy_errors
        assert tool in error.lower()


def test_mypy_rechecks_unmatched_diagnostics_without_guessing_by_basename(monkeypatch) -> None:
    first = Path("one/Item.py")
    second = Path("two/Item.py")
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        current = Path(args[-1].removeprefix("@")).parent
        if len(calls) == 1:
            text = f"{current.parent / 'old' / second}:4: error: bad type"
        else:
            assert "--no-incremental" in args
            assert args[args.index("--cache-dir") + 1] == os.devnull
            text = f"{current / second}:4: error: bad type"
        return subprocess.CompletedProcess(args, 1, stdout=text, stderr="")

    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_dmypy_available", lambda: True)
    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    results = validate_directory({first: "x = 1", second: "y = 2"}, use_mypy_daemon=True)
    assert len(calls) == 2
    assert calls[0][0] == "dmypy"
    assert "mypy" in calls[1]
    assert results[first].ok
    assert results[second].mypy_errors == [f"{second}:4: error: bad type"]


@pytest.mark.parametrize("retry", ["clean", "partial", "unmatched"])
def test_partial_or_unattributed_failure_cannot_clear_the_batch(retry, monkeypatch) -> None:
    paths = [Path("one.py"), Path("two.py")]
    calls = 0

    def fake_run(args, **kwargs):
        nonlocal calls
        calls += 1
        known = f"{Path(args[-1].removeprefix('@')).parent / paths[0]}:1: error: known"
        errors = [known, "/unrelated/two.py:2: error: other"]
        if calls == 2:
            errors = {"clean": [], "partial": [known], "unmatched": errors}[retry]
        return subprocess.CompletedProcess(
            args, int(bool(errors)), stdout="\n".join(errors), stderr=""
        )

    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    results = validate_directory(dict.fromkeys(paths, "x = 1"), use_mypy_daemon=False)
    assert calls == 2
    assert "one.py:1: error: known" in results[paths[0]].mypy_errors
    for result in results.values():
        assert not result.ok
        assert not result.mypy_ok
        assert any("mypy" in msg.lower() for msg in result.mypy_errors)
        assert all("/unrelated" not in msg for msg in result.mypy_errors)


@pytest.mark.parametrize("code", [1, 2])
def test_failed_mypy_stderr_and_incomplete_batch(code, monkeypatch) -> None:
    bad, good = Path("error.py"), Path("clean.py")

    def fake_run(args, **kwargs):
        error = f"{Path(args[-1].removeprefix('@')).parent / bad}:4: error: bad type"
        return subprocess.CompletedProcess(args, code, stdout="", stderr=error)

    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    results = validate_directory({bad: "x = 1", good: "y = 2"}, use_mypy_daemon=False)
    assert f"{bad}:4: error: bad type" in results[bad].mypy_errors
    assert results[good].ok == (code == 1)


def test_ruff_unmapped_diagnostic_is_not_a_pass(monkeypatch) -> None:
    monkeypatch.setattr(
        checks, "_run_ruff", lambda path: (False, ["/elsewhere/same.py:1:1: F821 bad"])
    )
    path = Path("same.py")
    result = validate_directory({path: "x = 1"}, tier="lint")[path]
    assert not result.ok
    assert result.skipped_by_tier == ["mypy"]
    assert not result.ruff_ok
    assert "ruff" in result.ruff_errors[0].lower()


def test_uncached_error_in_other_package_cannot_explain_cached_error(monkeypatch):
    def fake_run(args, **kwargs):
        root = Path(args[-1].removeprefix("@")).parent
        stale = root.parent / "old" / "one" / "Item.py"
        current = root / "two" / "Item.py"
        path = current if "--no-incremental" in args else stale
        return subprocess.CompletedProcess(args, 1, stdout=f"{path}:4: error: same", stderr="")

    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    files = {Path("one/Item.py"): "x = 1", Path("two/Item.py"): "y = 2"}
    results = validate_directory(files, use_mypy_daemon=False)
    assert all(not result.ok for result in results.values())
    assert "two/Item.py:4: error: same" in results[Path("two/Item.py")].mypy_errors


def test_recheck_with_different_error_cannot_discard_the_original(monkeypatch):
    calls = 0

    def fake_run(args, **kwargs):
        nonlocal calls
        calls += 1
        root = Path(args[-1].removeprefix("@")).parent
        error = "/old/a.py:1: error: old" if calls == 1 else f"{root}/b.py:1: error: new"
        return subprocess.CompletedProcess(args, 1, stdout=error, stderr="")

    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    files = {Path("a.py"): "x = 1", Path("b.py"): "y = 2"}
    results = validate_directory(files, use_mypy_daemon=False)
    assert all(not result.ok for result in results.values())
    assert "b.py:1: error: new" in results[Path("b.py")].mypy_errors


def test_checker_start_failure_is_distinct_from_unavailable(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("private details")

    monkeypatch.setattr(checks.subprocess, "run", fail)
    result = validate_directory({Path("x.py"): "a = 1"}, use_mypy_daemon=False)[Path("x.py")]
    assert not result.ok
    assert not result.skipped_checks
    assert result.mypy_errors and result.ruff_errors
    assert "private details" not in str(result)


def test_unparseable_ruff_output_with_a_known_error_cannot_clear_other_files(monkeypatch):
    def fake_run(args, **kwargs):
        stdout = f"{args[-1]}/first.py:1:1: F821 bad\n{args[-1]}/other.py:2:3: invalid-syntax: bad"
        return subprocess.CompletedProcess(args, 1, stdout=stdout, stderr="")

    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    files = {Path("first.py"): "x = 1", Path("other.py"): "y = 2"}
    results = validate_directory(files, tier="lint")
    assert all(not result.ok for result in results.values())
    assert "invalid-syntax" in results[Path("other.py")].ruff_errors[0]


@pytest.mark.parametrize("tool", ["ruff", "mypy", "dmypy", "indented", "spaces"])
def test_mixed_checker_failure_never_certifies_a_clean_sibling(tool, monkeypatch):
    def output(command, **kwargs):
        root = Path(command[-1]) if "ruff" in command else kwargs["mypy"].root
        first = root / "first.py"
        if "ruff" in command:
            if tool != "ruff":
                return 0, ["All checks passed!"]
            return 1, [f"{first}:1:1: F821 bad", "other.py:2: F821 private details"]
        stray = "error: private details"
        if tool == "dmypy":
            stray = "dmypy: error: private details"
        elif tool == "indented":
            stray = "  error: private details"
        elif tool == "spaces":
            stray = "other.py:2:  error: private details"
        return 1, [f"{first}:1: error: incompatible", stray]

    monkeypatch.setattr(checks, "_checker_output", output)
    monkeypatch.setattr(checks, "_dmypy_available", lambda: True)
    files = {Path("first.py"): "x = 1", Path("other.py"): "y = 2"}
    results = validate_directory(
        files, tier="lint" if tool == "ruff" else "full", use_mypy_daemon=tool == "dmypy"
    )
    assert all(not result.ok and result.incomplete for result in results.values())
    for result in results.values():
        assert "private details" not in str(result.ruff_errors + result.mypy_errors)


def test_ruff_checks_generated_files_even_in_excluded_package_names() -> None:
    bad = Path("dist/Bad.py")
    good = Path("ok/Good.py")
    results = validate_directory({bad: "x = missing", good: "x = 1"}, tier="lint")
    assert not results[bad].ok
    assert results[bad].ruff_errors[0].startswith("dist/Bad.py:1:5: F821")
    assert results[good].ok


@pytest.mark.parametrize("filename", ["node_modules/Bad.py", "pkg/bad.pyi"])
def test_mypy_checks_every_staged_module_even_in_excluded_directories(
    filename, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    bad = Path(filename)
    good = Path("ok/Good.py")
    files = {bad: 'n: int = "str"', good: "n = 1"}
    results = validate_directory(files, use_mypy_daemon=False)
    assert not results[bad].ok
    assert "Incompatible types" in results[bad].mypy_errors[0]
    assert results[good].ok


@pytest.mark.parametrize("provider", ["local.Provider", "Provider", ".Provider"])
def test_bad_sibling_blocks_implicit_package_imports_and_their_callers(
    provider, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    bad = Path("local/Provider.py")
    caller = Path("local/Caller.py")
    outer = Path("client/Outer.py")
    good = Path("client/Good.py")
    files = {
        bad: "def broken(:",
        caller: f"from {provider} import value\nresult = value()",
        outer: "from local.Caller import result\nn = result",
        good: "n = 1",
    }
    results = validate_directory(files, use_mypy_daemon=False)
    assert not results[bad].syntax_ok
    assert results[good].ok
    for path in (caller, outer):
        assert not results[path].ok
        assert results[path].incomplete
        assert "dependency syntax" in " ".join(results[path].mypy_errors)


@pytest.mark.parametrize("provider", ["local.Provider", "Provider"])
@pytest.mark.parametrize("other_package", [False, True])
def test_package_type_error_survives_other_packages(provider, other_package, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    caller = Path("local/Caller.py")
    files = {
        Path("local/Provider.py"): "def value() -> str:\n    return 'a'",
        caller: f"from {provider} import value\nresult: int = value()",
    }
    if other_package:
        files[Path("other/Other.py")] = "n = 1"
        files[Path("other/Main.py")] = (
            "from other.Other import n\nfrom local.Caller import result\nx = n + result"
        )
    results = validate_directory(files, use_mypy_daemon=False)
    assert not results[caller].ok
    assert "Incompatible types" in results[caller].mypy_errors[0]
    assert all(r.ok for p, r in results.items() if p != caller)


@pytest.mark.parametrize("mode", ["environment", "option", "implicit-root"])
def test_directory_uses_the_current_package_root_for_mypy(mode, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(checks, "_dmypy_available", lambda: True)
    # A daemon that retained the previous MYPYPATH cannot see the new package.
    monkeypatch.setattr(checks, "_run_dmypy", lambda path: (True, []))
    monkeypatch.setenv("J2PY_VALIDATE_DAEMON", "1" if mode == "environment" else "0")
    output = tmp_path / "out"
    caller = output / "local" / "Caller.py"
    files = {
        output / "local" / "Provider.py": "value = 'a'",
        caller: "from local.Provider import value\nx: int = value",
    }
    results = validate_directory(
        files,
        output_root=None if mode == "implicit-root" else output,
        use_mypy_daemon=True if mode == "option" else None,
    )
    assert not results[caller].ok
    assert "Incompatible types" in results[caller].mypy_errors[0]


def test_ambiguous_bare_import_cannot_certify_callers(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    caller, clean = Path("Caller.py"), Path("Other.py")
    files = {
        Path("a/Provider.py"): "value = 'a'",
        Path("b/Provider.py"): "value = 1",
        caller: "from Provider import value\nx: int = value",
        clean: "x = 1",
    }
    results = validate_directory(files, use_mypy_daemon=False)
    assert results[caller].incomplete
    assert "ambiguous import" in " ".join(results[caller].mypy_errors)
    assert results[clean].ok


def test_temporary_validation_paths_normalize_parents_and_detect_aliases(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = [Path("../outside.py"), Path("inside.py")]
    relative = checks._relative_validation_paths(paths)
    assert all(not path.is_absolute() and ".." not in path.parts for path in relative.values())
    with pytest.raises(ValueError, match="same"):
        checks._relative_validation_paths([Path("a/../inside.py"), Path("inside.py")])


def test_validate_directory_never_writes_to_original_absolute_paths(
    tmp_path: Path,
    monkeypatch,
) -> None:
    original = tmp_path / "original" / "absolute.py"

    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kwargs: (True, []))

    results = validate_directory(
        {
            original: "value: int = 1\n",
            Path("relative.py"): "other: int = 2\n",
        }
    )

    assert results[original].ok
    assert not original.exists()


def test_relative_diagnostic_under_cwd_keeps_clean_sibling_clear(tmp_path, monkeypatch):
    import tempfile

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    bad, good = Path("bad.py"), Path("good.py")
    files = {bad: "def get():\n    return missing\n", good: "x = 1\n"}
    results = validate_directory(files, tier="lint")
    assert results[good].ok
    assert not results[bad].ok
    assert results[bad].ruff_errors[0].startswith("bad.py:2:12: F821")


def test_error_mapping_does_not_match_prefix_paths() -> None:
    original = Path("A.py")
    prefixed = Path("A.py.py")
    temp = Path("/tmp/validate/A.py")
    temp_prefixed = Path("/tmp/validate/A.py.py")

    results = checks._errors_by_original_path(
        [f"{temp_prefixed}:1: error: bad type"],
        {
            temp: original,
            temp_prefixed: prefixed,
        },
    )

    assert results[original] == []
    assert results[prefixed] == [f"{prefixed}:1: error: bad type"]


def test_validate_source_replaces_temp_paths_in_tool_errors(monkeypatch) -> None:
    target = Path("com/example/Widget.py")

    def fake_ruff(path: Path) -> tuple[bool, list[str]]:
        return False, [f"{path}:1:1: F821 Undefined name `x`"]

    def fake_mypy(path: Path, **kwargs: object) -> tuple[bool, list[str]]:
        return False, [f"{path}:1: error: bad type"]

    monkeypatch.setattr(checks, "_run_ruff", fake_ruff)
    monkeypatch.setattr(checks, "_run_mypy", fake_mypy)

    result = validate_source("x\n", target)

    assert result.ruff_errors == [f"{target}:1:1: F821 Undefined name `x`"]
    assert result.mypy_errors == [f"{target}:1: error: bad type"]


def test_validate_directory_does_not_run_tools_for_syntax_errors(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    result = validate_directory({Path("broken.py"): "def broken(:\n"})[Path("broken.py")]

    assert not result.ok
    assert not result.syntax_ok
    assert result.syntax_errors


def test_validate_source_syntax_tier_skips_tool_checks(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    result = validate_source("value: int = 1\n", tier="syntax")

    assert result.ok
    assert result.syntax_ok
    assert not result.ruff_ok
    assert not result.mypy_ok
    assert result.skipped_by_tier == ["ruff", "mypy"]


def test_validate_source_lint_tier_runs_ruff_and_skips_mypy(monkeypatch) -> None:
    calls: list[Path] = []
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (calls.append(path) is None, []))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    result = validate_source("value: int = 1\n", tier="lint")

    assert result.ok
    assert result.ruff_ok
    assert not result.mypy_ok
    assert result.skipped_by_tier == ["mypy"]
    assert len(calls) == 1


def test_validate_directory_syntax_tier_marks_each_file_skipped_by_tier(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(
        checks,
        "_run_mypy",
        lambda path, **kwargs: (_ for _ in ()).throw(AssertionError),
    )

    results = validate_directory({Path("a.py"): "value: int = 1\n"}, tier="syntax")
    result = results[Path("a.py")]

    assert result.ok
    assert result.skipped_by_tier == ["ruff", "mypy"]


def test_run_mypy_uses_dmypy_when_opted_in(monkeypatch) -> None:
    monkeypatch.setattr(checks, "_dmypy_available", lambda: True)
    monkeypatch.setattr(
        checks, "_run_plain_mypy", lambda path: (_ for _ in ()).throw(AssertionError)
    )
    monkeypatch.setattr(checks, "_run_dmypy", lambda path: (False, [f"{path}:1: error: bad"]))

    ok, errors = checks._run_mypy(Path("sample.py"), use_daemon=True)

    assert not ok
    assert errors == ["sample.py:1: error: bad"]


def test_run_mypy_falls_back_when_dmypy_has_no_normal_diagnostics(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(checks, "_dmypy_available", lambda: True)
    monkeypatch.setattr(checks, "_run_dmypy", lambda path: (False, []))

    def fake_plain(path: Path) -> tuple[bool, list[str]]:
        calls.append(str(path))
        return True, []

    monkeypatch.setattr(checks, "_run_plain_mypy", fake_plain)

    ok, errors = checks._run_mypy(Path("sample.py"), use_daemon=True)

    assert ok
    assert errors == []
    assert calls == ["sample.py"]


def test_run_dmypy_filters_daemon_errors(monkeypatch) -> None:
    def fake_run(*_args, **_kwargs) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["dmypy"],
            returncode=2,
            stdout="",
            stderr="dmypy: error: failed to connect to daemon\n",
        )

    monkeypatch.setattr(checks.subprocess, "run", fake_run)

    ok, errors = checks._run_dmypy(Path("sample.py"))

    assert not ok
    assert errors == []
