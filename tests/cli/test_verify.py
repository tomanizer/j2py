"""Tests for ``j2py verify`` and the method verification report."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from rich.text import Text
from typer.testing import CliRunner

from j2py.cli.main import app
from j2py.equivalence import methods
from j2py.reporting.report import render_verification_report

_JAVA = """
package demo;

public final class Calc {
    public static int grow(int total, int step) {
        total += step;
        return total;
    }

    public static int pick(boolean first, int a, int b) {
        return first ? a : b;
    }

    public static int pick(boolean first, int a) {
        return first ? a : 0;
    }

    public static double half(double value) {
        return value / 2;
    }

    public int instance(int value) {
        return value;
    }
}
"""
_needs_jdk = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")), reason="needs a local JDK"
)


def _run(*args: object):
    # A dumb terminal forces Rich to 80 columns even when COLUMNS is set.
    return CliRunner().invoke(
        app, ["verify", *map(str, args)], env={"COLUMNS": "600", "TERM": "xterm-256color"}
    )


def _java(tmp_path: Path) -> Path:
    path = tmp_path / "src" / "Calc.java"
    path.parent.mkdir()
    path.write_text(_JAVA)
    return path


def test_verify_runs_nothing_without_execute(tmp_path: Path, monkeypatch) -> None:
    java = _java(tmp_path)
    monkeypatch.setattr(
        methods.method_replay, "_execute", lambda *_: pytest.fail("unexpected execution")
    )
    summary_path = tmp_path / "summary.json"
    result = _run(java.parent, "--json", summary_path)
    assert result.exit_code == 0, result.output
    assert "Nothing was run" in result.output
    summary = json.loads(summary_path.read_text())
    assert summary["schema"] == "j2py.verification.v1" and summary["executed"] is False
    assert summary["totals"] == {"verified": 0, "divergent": 0, "blocked": 1, "untested": 3}
    assert [(m["method"], m["state"], m["reason"]) for m in summary["methods"]] == [
        ("Calc.grow(int,int)", "untested", "not-executed"),
        ("Calc.pick(boolean,int,int)", "untested", "not-executed"),
        ("Calc.pick(boolean,int)", "untested", "not-executed"),
        ("Calc.half(double)", "blocked", "unsupported-type:double"),
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["src", "summary.json"]


@pytest.mark.parametrize(
    "arguments,message",
    [
        (["--execute"], "--execute and --export-tests must be given together"),
        (["--export-tests", "out"], "--execute and --export-tests must be given together"),
        (["--jvm-reference"], "need --execute"),
        (["--execute", "--export-tests", "out", "--jvm-classpath", "x"], "need --jvm-reference"),
        (["--execute", "--export-tests", "src"], "must be new or an empty directory"),
        (
            ["--execute", "--export-tests", "out", "--dependency", "Gone.java"],
            "dependency not found",
        ),
    ],
)
def test_verify_rejects_inconsistent_options(
    tmp_path: Path, monkeypatch, arguments: list[str], message: str
) -> None:
    java = _java(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = _run(java, *arguments)
    assert result.exit_code == 2 and message in " ".join(result.output.split())
    assert not (tmp_path / "out").exists()
    assert _run(tmp_path / "missing").exit_code == 2


@pytest.mark.parametrize(
    "alias", ["source", "symlink", "hardlink", "manual", "directory", "parent"]
)
def test_verify_static_report_preserves_existing_files(tmp_path: Path, alias: str) -> None:
    java = _java(tmp_path)
    original = java.read_bytes()
    report = tmp_path / "report.html"
    if alias == "source":
        report = java
    elif alias == "symlink":
        report.symlink_to(java)
    elif alias == "hardlink":
        report.hardlink_to(java)
    elif alias == "manual":
        report.write_text("hand-written report")
    elif alias == "directory":
        report.mkdir()
    else:
        report = java / "nested.html"
    result = _run(java.parent, "--report", report)
    assert result.exit_code == 2 and "Error" in result.output
    assert java.read_bytes() == original
    if alias == "manual":
        assert report.read_text() == "hand-written report"


def test_verify_never_writes_json_over_the_source(tmp_path: Path) -> None:
    java = _java(tmp_path)
    original = java.read_bytes()
    result = _run(java, "--json", java)
    assert result.exit_code == 2 and "Error" in result.output
    assert java.read_bytes() == original


@pytest.mark.parametrize(
    "arguments",
    [
        ["--json", "report", "--report", "report"],
        ["--json", "report", "--report", "report/test.html"],
        ["--report", "out"],
        ["--json", "out/Calc.grow"],
        ["--report", "out/Calc.grow/replay.py"],
        ["--json", "out/Calc.grow/dependencies/Rate.py"],
        ["--report", "out/verification.json"],
        ["--dependency", "Fees.java", "--report", "Fees.java"],
        ["--cases-dir", "cases", "--json", "cases/Calc.grow.json"],
        ["--cases-dir", "absent"],
        ["--json", "link/Calc.grow/cases.json"],
    ],
)
def test_verify_rejects_collisions_before_execution(
    tmp_path: Path, arguments: list[str], monkeypatch
) -> None:
    java = _java(tmp_path)
    (tmp_path / "cases").mkdir()
    (tmp_path / "Fees.java").write_text("public class Fees {}")
    (tmp_path / "link").symlink_to(tmp_path / "out", target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(methods, "verify_method", lambda **kw: pytest.fail("unexpected execution"))
    result = _run(java, "--execute", "--export-tests", "out", *arguments)
    assert result.exit_code == 2 and "Error" in result.output, result.output
    assert not (tmp_path / "out").exists() and not (tmp_path / "report").exists()
    assert (tmp_path / "Fees.java").read_text() == "public class Fees {}"
    assert not list((tmp_path / "cases").iterdir())


@pytest.mark.parametrize("invalid", ["[]", "{", "null", "bad-signature", "bad-input", "empty"])
def test_verify_checks_reviewed_files_before_any_execution(
    tmp_path: Path, invalid: str, monkeypatch
) -> None:
    java = _java(tmp_path)
    reviewed = tmp_path / "Calc.pick.json"
    if invalid.startswith("bad") or invalid == "empty":
        case = {
            "origin": ["synthetic", "test"],
            "inputs": [["boolean", "false"], ["int", "7"]],
            "expected": ["return", "int", "0"],
        }
        if invalid == "bad-input":
            case["inputs"] = [["boolean", "wrong"], ["int", "7"]]
        reviewed.write_text(
            json.dumps(
                {
                    "signature": "demo.Calc#pick(ZI)I"
                    if invalid != "bad-signature"
                    else "demo.B#pick(ZI)I",
                    "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
                    "cases": [] if invalid == "empty" else [case],
                }
            )
        )
    else:
        reviewed.write_text(invalid)
    original = reviewed.read_bytes()
    monkeypatch.setattr(methods, "verify_method", lambda **kw: pytest.fail("unexpected execution"))
    export = tmp_path / "tests"
    result = _run(java, "--execute", "--export-tests", export, "--cases-dir", tmp_path)
    assert result.exit_code == 2 and reviewed.name in result.output, result.output
    assert reviewed.read_bytes() == original and not export.exists()


def test_verify_refreshes_its_own_reports_and_preserves_the_bundle(tmp_path: Path) -> None:
    java = tmp_path / "Demo.java"
    java.write_text("class Demo { static int add(int n) { return n; } }")
    summary, report = tmp_path / "details.json", tmp_path / "index.html"
    for name in ("add", "price"):
        java.write_text(java.read_text().replace("add", name))
        assert _run(java, "--json", summary, "--report", report).exit_code == 0
        assert name in report.read_text() and name in summary.read_text()

    export = tmp_path / "tests"
    args = ["--execute", "--export-tests", export, "--json", export / "verification.json"]
    result = _run(java, *args, "--report", export / "report.html")
    assert result.exit_code == 0 and (export / "report.html").is_file()
    replay = export / "Demo.price" / "replay.py"
    original = replay.read_bytes()
    assert _run(java, "--json", replay).exit_code == 2
    assert replay.read_bytes() == original


def test_verify_stages_refresh_and_preserves_permissions(tmp_path: Path, monkeypatch) -> None:
    java = _java(tmp_path)
    report = tmp_path / "report.html"
    assert _run(java, "--report", report).exit_code == 0
    report.chmod(0o600)
    mode = report.stat().st_mode
    assert _run(java, "--report", report).exit_code == 0
    assert report.stat().st_mode == mode
    original = report.read_bytes()

    def interrupted(path: Path, *_args, **_kwargs) -> None:
        path.write_text("incomplete")
        raise OSError("interrupted write")

    monkeypatch.setattr("j2py.reporting.report.write_verification_report", interrupted)
    result = _run(java, "--report", report)
    assert result.exit_code == 2 and "interrupted write" in result.output
    assert report.read_bytes() == original
    assert sorted(tmp_path.iterdir()) == [report, java.parent]


def test_verify_executes_exports_and_reports_each_state(tmp_path: Path) -> None:
    java = _java(tmp_path)
    cases = tmp_path / "cases"
    cases.mkdir()
    reviewed = {
        "signature": "demo.Calc#pick(ZII)I",
        "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
        "cases": [
            {
                "origin": ["synthetic", "java-source-review", "first selects a"],
                "inputs": [["boolean", "true"], ["int", "4"], ["int", "9"]],
                "expected": ["return", "int", "4"],
            }
        ],
    }
    (cases / "Calc.pick.json").write_text(json.dumps(reviewed))
    export, report = tmp_path / "tests", tmp_path / "report.html"
    result = _run(
        java, "--execute", "--export-tests", export, "--cases-dir", cases, "--report", report
    )
    assert result.exit_code == 1, result.output

    summary = json.loads((export / "verification.json").read_text())
    by_method = {m["method"]: m for m in summary["methods"]}
    assert summary["totals"] == {"verified": 1, "divergent": 1, "blocked": 1, "untested": 1}
    assert summary["executed"] is True and summary["reference"] is None

    # A reviewed case verifies the overload it names. Generated inputs stay untested.
    verified = by_method["Calc.pick(boolean,int,int)"]
    assert verified["state"] == "verified" and verified["inputs"] == {"match": 1, "untested": 98}
    untested = by_method["Calc.pick(boolean,int)"]
    assert (untested["state"], untested["reason"]) == ("untested", "no-reference")
    assert untested["inputs"] == {"untested": 14}
    assert verified["bundle"] != untested["bundle"] and untested["bundle"].startswith("Calc.pick.")
    assert by_method["Calc.half(double)"]["bundle"] is None

    # Each divergence carries its input, the expected and observed outcome and a test.
    divergent = by_method["Calc.grow(int,int)"]
    assert divergent["state"] == "divergent" and divergent["inputs"]["divergent"] == 12
    assert len(divergent["divergences"]) == methods.MAX_DIVERGENCES
    first = divergent["divergences"][0]
    assert first["inputs"] == [["int", "1"], ["int", "2147483647"]]
    assert first["expected"] == ["unknown"]
    assert first["observed"] == ["value", ["integer", "2147483648"]]
    assert first["reason"] == "result-not-int" and first["origin"] == "generated"
    # The original first case is still present in full, alongside all selected examples.
    attempts = json.loads((export / divergent["divergence_summary"]["attempts"]).read_bytes())
    assert attempts[0]["inputs"] == [["int", "-2147483648"], ["int", "-2147483648"]]
    assert attempts[0]["python_result"] == ["integer", "-4294967296"]
    retained = {a["case_id"]: a for a in attempts}
    for example in divergent["divergences"]:
        saved = retained[example["case_id"]]
        assert saved["input_id"] == example["input_id"] and saved["inputs"] == example["inputs"]
        assert saved["python_outcome"] == example["observed"]
    output = " ".join(Text.from_ansi(result.output).plain.split())
    assert "divergent Calc.grow(int,int) with (1, 2147483647)" in output
    assert "Java: unknown" in output and "Python: 2147483648 result-not-int" in output
    assert "1 verified, 1 divergent, 1 blocked, 1 untested" in output
    assert "confidence and review decisions are unchanged" in output

    replay = export / divergent["bundle"] / "replay.py"
    assert f"Test: pytest {replay}" in output
    failed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(replay)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert failed.returncode == 1 and "result-not-int" in failed.stdout
    passed = export / verified["bundle"] / "replay.py"
    assert (
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(passed)],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )

    html = report.read_text()
    for state in methods.STATES:
        assert f'<span class="state {state}">{state}</span>' in html
    assert "1 of 4 methods verified" in html
    assert "Expected (Java)" in html and "Observed (Python)" in html
    assert "<code>1, 2147483647</code>" in html and "result-not-int" in html
    assert f"pytest {replay}" in html
    assert "separate from translation confidence" in " ".join(html.split())
    assert "unsupported-type:double" in html


@_needs_jdk
def test_verify_with_jvm_reference_shows_the_java_result(tmp_path: Path) -> None:
    java = _java(tmp_path)
    export = tmp_path / "tests"
    result = _run(java, "--execute", "--export-tests", export, "--jvm-reference")
    assert result.exit_code == 1, result.output
    summary = json.loads((export / "verification.json").read_text())
    assert summary["reference"] == "jvm"
    assert summary["totals"] == {"verified": 2, "divergent": 1, "blocked": 1, "untested": 0}
    grow = summary["methods"][0]
    assert grow["divergences"][0]["expected"] == ["return", "int", "-2147483648"]
    attempts = json.loads((export / grow["divergence_summary"]["attempts"]).read_bytes())
    assert attempts[0]["expected"] == ["return", "int", "0"]
    assert attempts[0]["python_result"] == ["integer", "-4294967296"]
    output = " ".join(Text.from_ansi(result.output).plain.split())
    assert "Java: -2147483648 Python: 2147483648 result-not-int" in output


def test_verify_samples_distinct_jackson_discrepancies(tmp_path: Path, monkeypatch) -> None:
    # Observed mismatches from the Jackson Version qualifier probe (#931), in capture order.
    observations = [
        ("", "d83dde00", -2, -1),
        ("0020", "0030", -16, -1),
        ("0020", "0041", -33, -1),
        ("0020", "0061", -65, -1),
        ("0020", "d83dde00", -55325, -1),
        ("0020", "d83d", -55325, -1),
        ("0020", "de00", -56800, -1),
        ("0030", "0020", 16, 1),
        ("0030", "0041", -17, -1),
        ("0030", "0061", -49, -1),
        ("0030", "d83dde00", -55309, -1),
        ("0030", "d83d", -55309, -1),
        ("0030", "de00", -56784, -1),
        ("0041", "0020", 33, 1),
        ("0041", "0030", 17, 1),
        ("0041", "0061", -32, -1),
        ("0041", "d83dde00", -55292, -1),
        ("0041", "d83d", -55292, -1),
        ("0041", "de00", -56767, -1),
        ("0061", "0020", 65, 1),
        ("0061", "0030", 49, 1),
        ("0061", "0041", 32, 1),
        ("0061", "d83dde00", -55260, -1),
        ("0061", "d83d", -55260, -1),
        ("0061", "de00", -56735, -1),
        ("d83dde00", "", 2, 1),
        ("d83dde00", "0020", 55325, 1),
        ("d83dde00", "0030", 55309, 1),
        ("d83dde00", "0041", 55292, 1),
        ("d83dde00", "0061", 55260, 1),
        ("d83dde00", "de00", -1475, 1),
        ("d83d", "0020", 55325, 1),
        ("d83d", "0030", 55309, 1),
        ("d83d", "0041", 55292, 1),
        ("d83d", "0061", 55260, 1),
        ("d83d", "de00", -1475, -1),
        ("de00", "0020", 56800, 1),
        ("de00", "0030", 56784, 1),
        ("de00", "0041", 56767, 1),
        ("de00", "0061", 56735, 1),
        ("de00", "d83dde00", 1475, -1),
        ("de00", "d83d", 1475, 1),
    ]
    attempts = [
        {
            "input_id": f"input-{index}",
            "case_id": f"case-{index}",
            "inputs": [["String", left], ["String", right]],
            "expected": ["return", "int", str(expected)],
            "observed": ["return", "int", str(observed)],
            "origin": ["generated", "boundary"],
            "state": "divergent",
        }
        for index, (left, right, expected, observed) in enumerate(observations)
    ]
    attempts.append(dict(attempts[30], origin=["synthetic", "review"]))
    original = json.dumps(attempts)

    def captured(*, input_states, **kwargs):
        input_states.update({a["input_id"]: a["state"] for a in attempts})
        return attempts, {}

    monkeypatch.setattr(methods, "verify_method", captured)
    source = tmp_path / "VersionQualifierProbe.java"
    source.write_text(
        "class VersionQualifierProbe { static int compare(String a, String b) {"
        " return a.compareTo(b); } }"
    )
    export, report = tmp_path / "out", tmp_path / "report.html"
    result = _run(source, "--execute", "--export-tests", export, "--report", report)
    assert result.exit_code == 1, result.output
    (row,) = json.loads((export / "verification.json").read_bytes())["methods"]
    examples = row["divergences"]
    assert len(examples) == len({str(d["inputs"]) for d in examples}) == 5
    for reversal in (attempts[30], attempts[40]):
        (found,) = [d for d in examples if d["inputs"] == reversal["inputs"]]
        for key in ("case_id", "expected", "observed"):
            assert found[key] == reversal[key]
    assert json.dumps(attempts) == original
    reordered = [dict(reversed(a.items())) for a in reversed(attempts)]
    assert methods._divergences(reordered) == examples
    assert row["inputs"] == {"divergent": 42}
    assert row["divergence_summary"] == {
        "omitted": 37,
        "compressed_domains": False,
        "attempts": "VersionQualifierProbe.compare/attempts.json",
        "replay": "VersionQualifierProbe.compare/replay.py",
    }
    # Check the full displayed paths even when Rich styles their components.
    for text in (Text.from_ansi(result.output).plain, report.read_text()):
        assert "Showing 5 of 42 divergent inputs (37 omitted)" in text
        assert str(export / row["divergence_summary"]["attempts"]) in text
        assert str(export / row["divergence_summary"]["replay"]) in text
        assert "-1475" in text and "1475" in text.replace("-1475", "")
        assert r"\ud83d\ude00" in text
        assert "Compressed domains" not in text


def test_divergences_show_literal_strings_and_copyable_paths(tmp_path: Path, monkeypatch) -> None:
    # Rich treats :wave: as an emoji by default. Both the value and the
    # path are evidence and must survive even a narrow terminal.
    from rich.console import Console

    monkeypatch.setattr("j2py.cli.verify.console", Console(width=42))
    source = tmp_path / "Text.java"
    source.write_text('class Text { static String name() { return "other"; } }')
    export = tmp_path / "review :wave: [1]" / "tests"

    def captured(*, input_states, **kwargs):
        input_states["sample"] = "divergent"
        return [
            {
                "input_id": "sample",
                "case_id": "one",
                "inputs": [],
                "expected": ["return", "String", "003a0077006100760065003a"],
                "observed": ["return", "String", "006f0074006800650072"],
                "origin": ["synthetic"],
                "state": "divergent",
            }
        ], {}

    monkeypatch.setattr(methods, "verify_method", captured)
    result = _run(source, "--execute", "--export-tests", export)
    assert result.exit_code == 1, result.output
    displayed = Text.from_ansi(result.output).plain
    assert '":wave:"' in displayed
    assert str(export / "Text.name" / "attempts.json") in displayed
    assert str(export / "Text.name" / "replay.py") in displayed


def test_discrepancies_cover_returns_and_exceptions_before_repeat_examples() -> None:
    attempts = [
        {
            "input_id": str(value),
            "case_id": f"case-{value}",
            "inputs": [["int", str(value)]],
            "expected": ["return", "int", "42"],
            "observed": ["return", "int", "1"],
            "origin": ["synthetic"],
            "state": "divergent",
        }
        for value in (500, 400, 300, 200, 100, 1, 2, 3, 4, 5)
    ]
    thrown = ["throw", "java.lang.IllegalArgumentException"]
    attempts[-4].update(expected=thrown, reason="throw-versus-return")
    for example in attempts[-3:]:
        del example["observed"]
        example.update(python_exception="builtins.TypeError", reason="return-versus-throw")
    attempts[-2].update(expected=thrown, reason="exception-mismatch")
    attempts[-1].update(python_exception="builtins.IndexError")
    examples = methods._divergences(attempts)
    assert {e["case_id"] for e in examples} == {f"case-{i}" for i in range(1, 6)}
    assert {e["observed"][1] for e in examples} == {
        "int",
        "builtins.TypeError",
        "builtins.IndexError",
    }
    assert sum(e["expected"] == thrown for e in examples) == 2


def test_discrepancies_include_integer_sign_reversals_outside_java_width() -> None:
    attempts = [
        {
            "input_id": str(n),
            "case_id": f"case-{n}",
            "inputs": [["int", str(n)]],
            "expected": ["return", "int", "1"],
            "python_result": ["integer", "2147483648" if n < 6 else "-2147483649"],
            "origin": ["synthetic"],
            "state": "divergent",
            "reason": "result-not-int",
        }
        for n in range(1, 7)
    ]
    examples = methods._divergences(attempts)
    assert examples[0]["case_id"] == "case-6"
    assert examples[0]["observed"] == ["value", ["integer", "-2147483649"]]
    assert examples[0]["reason"] == "result-not-int"


def test_discrepancies_reserve_the_only_input_for_a_distinct_outcome() -> None:
    attempts = [
        {
            "input_id": str(n),
            "case_id": f"case-{n}",
            "inputs": [["int", str(n)]],
            "expected": ["return", "int", "-1"],
            "observed": ["return", "int", "2"],
            "origin": ["generated"],
            "state": "divergent",
        }
        for n in (0, 1)
    ]
    attempts.append(
        dict(
            attempts[0],
            case_id="exception",
            origin=["synthetic"],
            expected=["throw", "java.lang.IllegalArgumentException"],
            reason="throw-versus-return",
        )
    )
    examples = methods._divergences(attempts)
    assert [example["case_id"] for example in examples] == ["case-1", "exception"]
    assert methods._divergences(list(reversed(attempts))) == examples


def test_discrepancies_keep_the_only_example_of_an_alternative() -> None:
    # Inputs 0 and 1 both have a reversal and a second observation. Only
    # input 0 can show the expected zero. Input 2 can show the positive pair.
    attempts = [
        {
            "input_id": str(n),
            "case_id": f"case-{n}-{expected}",
            "inputs": [["int", str(n)]],
            "expected": ["return", "int", str(expected)],
            "observed": ["return", "int", "1"],
            "origin": ["synthetic"],
            "state": "divergent",
        }
        for n, expected in [(0, -1), (0, 0), (1, -1), (1, 2), (2, 2)]
    ]
    examples = methods._divergences(attempts)
    assert {e["case_id"] for e in examples} == {"case-1--1", "case-0-0", "case-2-2"}
    assert methods._divergences(list(reversed(attempts))) == examples


def test_method_state_and_display() -> None:
    state = methods.method_state
    assert state({}) == ("untested", {})
    assert state({"first": "untested", "second": "match"}) == (
        "verified",
        {"untested": 1, "match": 1},
    )
    assert state({"first": "match", "second": "blocked"})[0] == "blocked"
    assert state({"first": "match"}, unresolved=True) == ("blocked", {"match": 1})
    mixed = {str(n): "match" for n in range(40)}
    mixed.update(first="divergent", second="divergent", third="blocked")
    assert state(mixed) == ("divergent", {"match": 40, "divergent": 2, "blocked": 1})

    show = methods.show
    assert show(["return", "int", "-7"]) == "-7" and show(["unknown"]) == "unknown"
    assert (
        show(["throw", "java.lang.ArithmeticException"]) == "throws java.lang.ArithmeticException"
    )
    assert show(["null", None]) == "null" and show(["boolean", "true"]) == "true"
    assert show(["char", "0041"]) == "'A'" and show(["char", "0000"]) == "'\\u0000'"
    assert show(["String", "00610022d83dde00"]) == '"a\\u0022\\ud83d\\ude00"'
    assert show(["String", ""]) == '""'
    assert show(["int[]", ["1", "-3"]]) == "[1, -3]"
    assert show(["String[]", ["0061", None]]) == '["a", null]'
    assert show(["list", [["long", "1"], ["null", None]]]) == "list[1, null]"
    assert show(["map", [[["String", "0061"], ["int", "1"]]]]) == '{"a"=1}'
    assert show(["value", ["string", "0061"]]) == '"a"'
    assert show(["value", ["list", [["integer", "1"], None]]]) == "list[1, null]"
    assert show(["value", None]) == "null"


def test_report_without_execution_says_so() -> None:
    summary = {
        "schema": "j2py.verification.v1",
        "executed": False,
        "reference": None,
        "totals": {"verified": 0, "divergent": 0, "blocked": 0, "untested": 1},
        "methods": [
            {
                "file": "A.java",
                "method": "A.<b>(int)",
                "signature": "A#b(I)I",
                "state": "untested",
                "reason": "not-executed",
                "inputs": {},
                "bundle": None,
                "sampled": False,
                "divergences": [],
            }
        ],
    }
    html = render_verification_report(summary, title="T & V")
    assert "Nothing was run" in html and "None found." in html
    assert "A.&lt;b&gt;(int)" in html and "<title>T &amp; V</title>" in html


def _reviewed_case(folder: Path, source: Path, signature: str, *, expected: int = 1) -> None:
    folder.mkdir(exist_ok=True)
    name = signature.partition("#")[2].partition("(")[0]
    path = folder / f"{source.stem}.{name}.json"
    path.write_text(
        json.dumps(
            {
                "signature": signature,
                "java_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "cases": [
                    {
                        "origin": ["synthetic", "java-source-review", "identity at one"],
                        "inputs": [["int", "1"]],
                        "expected": ["return", "int", str(expected)],
                    }
                ],
            }
        )
    )


@pytest.mark.parametrize("reviewed", [True, False])
def test_verify_rechecks_source_pin_after_preflight(
    tmp_path: Path, monkeypatch, reviewed: bool
) -> None:
    source = tmp_path / "Cost.java"
    source.write_text("package demo; class Cost { static int fee(int x) { return x; } }")
    if reviewed:
        _reviewed_case(tmp_path, source, "demo.Cost#fee(I)I")
    verify = methods.verify_method

    def source_changed(**kwargs):
        original = source.read_text()
        source.write_text(
            original.replace("return x;", "return x + 1;" if reviewed else "return x")
        )
        return verify(**kwargs)

    monkeypatch.setattr(methods, "verify_method", source_changed)
    monkeypatch.setattr(
        methods.method_replay, "_execute", lambda *_a, **_k: pytest.fail("stale case")
    )
    export = tmp_path / "out"
    result = _run(source, "--execute", "--export-tests", export, "--cases-dir", tmp_path)
    assert result.exit_code == 0 and "review the changed Java source" in result.output
    assert not (export / "Cost.fee").exists()


def test_verify_resolves_the_configured_target_and_qualified_dependency(tmp_path: Path) -> None:
    java = tmp_path / "Revenue.java"
    java.write_text("""package demo;
        import pricing.Fees;
        public class Revenue {
            public static int plusFee(int value) { return Fees.add(value); }
            public static int otherFee(int value) { return other.Fees.add(value); }
        }
    """)
    config = tmp_path / "j2py.toml"
    config.write_text("snake_case_methods = false")
    cases = tmp_path / "cases"
    _reviewed_case(cases, java, "demo.Revenue#plusFee(I)I")
    fees = tmp_path / "Fees.java"
    fees.write_text("""package other;
        public class Fees { public static int add(int value) { return value; } }
    """)
    export = tmp_path / "out"

    def verify(name: str) -> dict:
        result = _run(
            java,
            "--execute",
            "--export-tests",
            export / name,
            "--cases-dir",
            cases,
            "--dependency",
            fees,
        )
        assert result.exit_code == 0, result.output
        return json.loads((export / name / "verification.json").read_bytes())["methods"][0]

    wrong = verify("wrong")
    assert wrong["state"] == "blocked" and wrong["reason"] == "dependency:pricing.Fees"
    fees.write_text(fees.read_text().replace("package other", "package pricing"))
    assert verify("right")["state"] == "verified"
    # A fully qualified call elsewhere in the same Java class has its own binding.
    other = json.loads((export / "right" / "verification.json").read_bytes())["methods"][1]
    assert other["state"] == "blocked" and "other.Fees" in other["reason"]
    bundle = export / "right" / "Revenue.plusFee"
    record = json.loads((bundle / "cases.json").read_bytes())
    assert record["python"] == ["Revenue", "plusFee"]
    assert record["dependencies"][0][0] == "pricing.Fees"
    assert methods.method_replay.replay(bundle)[0]["state"] == "match"


@pytest.mark.parametrize(
    "declaration,call",
    [("import static pricing.Fees.add;", "add(x)"), ("", "pricing.Fees.add(x)")],
)
def test_verify_never_substitutes_a_same_package_class_for_a_qualified_owner(
    tmp_path: Path, declaration: str, call: str, monkeypatch
) -> None:
    java = tmp_path / "Revenue.java"
    java.write_text(
        f"package demo; {declaration} public class Revenue {{"
        f"public static int total(int x) {{ return {call}; }} }}"
    )
    fees = tmp_path / "Fees.java"
    fees.write_text("package demo; public class Fees { public static int add(int x){return x;} }")
    cases = tmp_path / "cases"
    _reviewed_case(cases, java, "demo.Revenue#total(I)I")
    monkeypatch.setattr(
        methods.method_replay, "_execute", lambda *_a, **_k: pytest.fail("wrong owner")
    )
    export = tmp_path / "out"
    result = _run(
        java, "--execute", "--export-tests", export, "--cases-dir", cases, "--dependency", fees
    )
    assert result.exit_code == 0, result.output
    (row,) = json.loads((export / "verification.json").read_bytes())["methods"]
    assert row["state"] == "blocked" and "pricing.Fees" in row["reason"]


@_needs_jdk
def test_verify_blocks_platform_stub_even_when_caught(tmp_path: Path) -> None:
    java = tmp_path / "Probe.java"
    java.write_text("""import javax.management.ObjectName;
        public class Probe {
            public static int refuse() throws Exception {
                ObjectName.getInstance("demo:type=Test");
                throw new UnsupportedOperationException("application");
            }
            public static int read() throws Exception {
                try {
                    ObjectName.getInstance("demo:type=Test");
                } catch (RuntimeException ex) { return 2; }
                return 2;
            }
            public static int sample(int n) throws Exception {
                if (n == 999) ObjectName.getInstance("demo:type=Test");
                return n;
            }
            public static int full(boolean b) throws Exception {
                if (b && !b) ObjectName.getInstance("demo:type=Test");
                return 1;
            }
            public static int app() {
                throw new UnsupportedOperationException(
                    "j2py platform stub: javax.management.ObjectName.getInstance");
            }
        }""")
    export, report = tmp_path / "out", tmp_path / "review.html"
    result = _run(
        java, "--execute", "--jvm-reference", "--export-tests", export, "--report", report
    )
    assert result.exit_code == 0, result.output
    summary = json.loads((export / "verification.json").read_bytes())
    refuse, read, sample, full, app = summary["methods"]
    reason = "platform-stub:javax.management.ObjectName.getInstance"
    assert reason in report.read_text() and reason in result.output
    expected = ["throw", "java.lang.UnsupportedOperationException"]
    for row, outcome in ((refuse, expected), (read, ["return", "int", "2"])):
        assert row["state"] == "blocked" and row["reason"] == reason
        (attempt,) = json.loads((export / row["bundle"] / "attempts.json").read_bytes())
        assert attempt["expected"] == outcome and attempt["reason"] == reason
        assert "python_outcome" not in attempt and "observed_id" not in attempt
    assert sample["state"] == "blocked" and sample["reason"] == reason
    assert sample["inputs"] == {"match": 7}
    assert full["state"] == "verified" and full["inputs"] == {"match": 2}
    assert app["state"] == "verified" and app["inputs"] == {"match": 1}
    (real,) = json.loads((export / app["bundle"] / "attempts.json").read_bytes())
    assert real["expected"] == expected
    assert real["python_outcome"] == ["throw", "builtins.NotImplementedError"]


@_needs_jdk
def test_verify_blocks_manual_dispatch_but_compares_the_forwarded_exception(
    tmp_path: Path,
) -> None:
    java = tmp_path / "Adapters.java"
    java.write_text("""public class Adapters {
        public static int read(String s) {
            throw new UnsupportedOperationException("j2py overload dispatch required");
        }
        public static int read(CharSequence s) { return 7; }
        public static int forwarded(String s) { return read(s); }
    }""")
    export, report = tmp_path / "out", tmp_path / "review.html"
    result = _run(
        java, "--execute", "--jvm-reference", "--export-tests", export, "--report", report
    )
    assert result.exit_code == 0, result.output
    summary = json.loads((export / "verification.json").read_bytes())
    assert summary["totals"] == {"verified": 1, "divergent": 0, "blocked": 2, "untested": 0}
    read, other, forwarded = summary["methods"]
    expected = ["throw", "java.lang.UnsupportedOperationException"]
    for row, reference in ((read, expected), (other, ["return", "int", "7"])):
        assert row["reason"] == "manual-overload" and row["inputs"] == {"blocked": 9}
        attempts = json.loads((export / row["bundle"] / "attempts.json").read_bytes())
        assert all(a["expected"] == reference and "python_outcome" not in a for a in attempts)
    assert "manual-overload" in result.output and "manual-overload" in report.read_text()
    assert forwarded["inputs"] == {"match": 9}
    passed = json.loads((export / forwarded["bundle"] / "attempts.json").read_bytes())
    assert all(
        a["expected"] == expected
        and a["python_outcome"] == ["throw", "builtins.NotImplementedError"]
        for a in passed
    )


@_needs_jdk
def test_manual_overload_dependency_blocks_reached_and_sampled_cases(tmp_path: Path) -> None:
    java, choice = tmp_path / "Check.java", tmp_path / "Choice.java"
    choice.write_text("""package example;
        public class Choice {
            public static int read(String s) { throw new UnsupportedOperationException("read"); }
            public static int read(CharSequence s) { return 7; }
        }
    """)
    java.write_text("""package example;
        public class Check {
            public static int call(int n) { return n == 1 ? Choice.read("x") : n; }
            public static int avoid(int n) { return n == 1000 ? Choice.read("x") : n; }
            public static int full(boolean b) { return b && !b ? Choice.read("x") : 1; }
        }
    """)
    export = tmp_path / "out"
    result = _run(
        java, "--execute", "--jvm-reference", "--dependency", choice, "--export-tests", export
    )
    assert result.exit_code == 0, result.output
    call, avoid, full = json.loads((export / "verification.json").read_bytes())["methods"]
    reason = "dependency:Choice.read:manual-overload"
    assert call["reason"] == reason and call["inputs"] == {"blocked": 1, "match": 6}
    assert (
        avoid["state"] == "blocked"
        and avoid["reason"] == reason
        and avoid["inputs"] == {"match": 7}
    )
    assert full["state"] == "verified" and full["inputs"] == {"match": 2}
    rows = json.loads((export / call["bundle"] / "attempts.json").read_bytes())
    assert all(row["unresolved"] == [reason] for row in rows)
    refused = next(row for row in rows if row["inputs"] == [["int", "1"]])
    assert refused["reason"] == reason and "observed_id" not in refused


def test_verify_ambiguous_numeric_dispatch_is_blocked(tmp_path: Path) -> None:
    java = tmp_path / "Revenue.java"
    java.write_text("""package demo;
        public class Revenue {
            public static int total(int x) { return x; }
            public static long total(long x) { return x + 1L; }
        }
    """)
    export = tmp_path / "out"
    result = _run(java, "--execute", "--export-tests", export)
    assert result.exit_code == 0, result.output
    rows = json.loads((export / "verification.json").read_bytes())["methods"]
    assert [(r["state"], r["reason"]) for r in rows] == [("blocked", "ambiguous-overload")] * 2


def test_verify_reports_missing_transitive_dependency_even_on_unvisited_branch(
    tmp_path: Path,
) -> None:
    java = tmp_path / "Revenue.java"
    java.write_text("""package demo;
        public class Revenue {
            public static int total(int x) { return Rates.fee(x); }
        }
    """)
    rates = tmp_path / "Rates.java"
    rates.write_text("""package demo;
        public class Rates {
            public static int fee(int x) { return x == 4 ? Fees.add(x) : x; }
            public static int other(int x) { return other.Fees.add(x); }
            private static final int UNUSED = other.Fees.DEFAULT;
        }
    """)
    cases = tmp_path / "cases"
    _reviewed_case(cases, java, "demo.Revenue#total(I)I")
    export, report = tmp_path / "out", tmp_path / "report.html"
    args = [java, "--execute", "--cases-dir", cases, "--dependency", rates]
    result = _run(*args, "--export-tests", export, "--report", report)
    assert result.exit_code == 0, result.output
    summary = json.loads((export / "verification.json").read_bytes())
    (row,) = summary["methods"]
    assert row["state"] == "blocked" and row["reason"] == "dependency:demo.Fees"
    assert row["inputs"] == {"match": 1, "untested": 6}
    assert len(json.loads((export / row["bundle"] / "attempts.json").read_bytes())) == 8
    assert row["reason"] in result.output and row["reason"] in report.read_text()
    replay = export / row["bundle"] / "replay.py"
    check = subprocess.run(
        [sys.executable, "-I", "-m", "pytest", "-q", str(replay)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 1 and row["reason"] in check.stdout

    # A real mismatch still outranks an incomplete slice.
    _reviewed_case(cases, java, "demo.Revenue#total(I)I", expected=2)
    assert _run(*args, "--export-tests", tmp_path / "wrong").exit_code == 1

    _reviewed_case(cases, java, "demo.Revenue#total(I)I")
    fees = tmp_path / "Fees.java"
    fees.write_text("""package demo;
        public class Fees { public static int add(int x) { return x + 1; } }
    """)
    resolved = tmp_path / "resolved"
    result = _run(*args, "--dependency", fees, "--export-tests", resolved)
    assert result.exit_code == 0 and "1 verified" in Text.from_ansi(result.output).plain
    record = json.loads((resolved / "Revenue.total" / "cases.json").read_bytes())
    assert record["java_references"] == {
        "Rates.other": ["other.Fees"],
        "Rates.UNUSED": ["other.Fees"],
    }


def test_verify_same_class_name_in_distinct_packages(tmp_path: Path) -> None:
    for package in ("tools", "domain"):
        folder = tmp_path / package
        folder.mkdir()
        (folder / "Calc.java").write_text(
            f"package {package}; "
            "public class Calc { public static int size(int x) { return x; } }"
        )
    export = tmp_path / "out"
    result = _run(tmp_path, "--execute", "--export-tests", export)
    assert result.exit_code == 0, result.output
    rows = json.loads((export / "verification.json").read_bytes())["methods"]
    assert [r["state"] for r in rows] == ["untested", "untested"]
    assert [r["method"] for r in rows] == ["domain.Calc.size(int)", "tools.Calc.size(int)"]
    for row in rows:
        assert (export / row["bundle"] / "replay.py").is_file()


def test_verify_static_config_never_imports_python(tmp_path: Path) -> None:
    java = _java(tmp_path)
    config = tmp_path / "config.py"
    config.write_text("raise AssertionError('must not be imported')\n")
    result = _run(java, "--config", config)
    assert result.exit_code == 2 and "TOML or YAML" in result.output


@pytest.mark.parametrize("execute", [False, True])
def test_verify_blocks_shadowed_jdk_types_before_review_or_execution(
    tmp_path: Path, monkeypatch, execute: bool
) -> None:
    java = tmp_path / "Cost.java"
    java.write_text("""package demo;
        import external.List;
        import static external.Ids.Long;
        class Byte {}
        public class Cost {
            public static class String {}
            public static String lookup(int code) { return null; }
            public static int amount(String account) { return 0; }
            public static <Integer> Integer missing() { return null; }
            public static <Map> int size(Map[] rows) { return 0; }
            public static List<String> all() { return null; }
            public static Long[] ids() { return null; }
            public static Byte key() { return null; }
        }
    """)
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "Cost.lookup.json").write_text(
        json.dumps(
            {
                "signature": "demo.Cost#lookup(I)Ljava/lang/String;",
                "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
                "cases": [
                    {
                        "origin": ["synthetic", "wrong declaration"],
                        "inputs": [["int", "1"]],
                        "expected": ["return", "null", None],
                    }
                ],
            }
        )
    )
    monkeypatch.setattr(methods, "verify_method", lambda **kw: pytest.fail("unexpected execution"))
    summary, report, export = tmp_path / "summary.json", tmp_path / "report.html", tmp_path / "out"
    extra = ["--execute", "--export-tests", export, "--cases-dir", cases] if execute else []
    result = _run(java, "--json", summary, "--report", report, *extra)
    assert result.exit_code == 0, result.output
    rows = json.loads(summary.read_bytes())["methods"]
    assert [row["reason"] for row in rows] == [
        f"shadowed-type:{t}" for t in ["String", "String", "Integer", "Map", "List", "Long", "Byte"]
    ]
    assert all(
        row["state"] == "blocked" and row["signature"] is row["bundle"] is None for row in rows
    )
    assert "shadowed-type:String" in report.read_text()
    assert not execute or list(export.iterdir()) == [export / "verification.json"]


@pytest.mark.parametrize("directory", [True, False])
def test_verify_local_package_type_shadows_only_implicit_imports(
    tmp_path: Path, directory: bool
) -> None:
    java = tmp_path / "View.java"
    java.write_text("""package demo;
        public class View {
            static String get(int x) { return null; }
            static java.lang.String message() { return null; }
        }
    """)
    helper = tmp_path / "Types.java"
    helper.write_text("package demo; class String {} public class Types {}")
    summary = tmp_path / "summary.json"
    source = [tmp_path] if directory else [java, "--dependency", helper]
    result = _run(*source, "--json", summary)
    assert result.exit_code == 0, result.output
    get, message = json.loads(summary.read_bytes())["methods"]
    assert get["reason"] == "shadowed-type:String" and get["signature"] is None
    assert message["signature"] == "demo.View#message()Ljava/lang/String;"
    helper.write_text("package other; public class Types {} class String {}")
    result = _run(*source, "--json", summary)
    assert result.exit_code == 0, result.output
    assert json.loads(summary.read_bytes())["methods"][0]["signature"] == (
        "demo.View#get(I)Ljava/lang/String;"
    )


def test_verify_keeps_explicit_java_types_distinct(tmp_path: Path) -> None:
    java = tmp_path / "Ids.java"
    java.write_text("""package demo;
        import java.util.*;
        import java.lang.Integer;
        public class Ids {
            static class String {}
            static java.lang.String[] names(java.lang.String x[]) { return x; }
            static java.util.List<Integer> list(List<Integer> xs) { return xs; }
            static Integer first(java.lang.CharSequence text) { return 0; }
            static <Integer> java.lang.Integer second() { return 1; }
        }
    """)
    summary = tmp_path / "summary.json"
    result = _run(java, "--json", summary)
    assert result.exit_code == 0, result.output
    assert [r["signature"] for r in json.loads(summary.read_bytes())["methods"]] == [
        "demo.Ids#names([Ljava/lang/String;)[Ljava/lang/String;",
        "demo.Ids#list(Ljava/util/List;)Ljava/util/List;",
        "demo.Ids#first(Ljava/lang/CharSequence;)Ljava/lang/Integer;",
        "demo.Ids#second()Ljava/lang/Integer;",
    ]


def test_verify_discovers_array_and_interface_signatures(tmp_path: Path) -> None:
    java = tmp_path / "Picker.java"
    java.write_text("""package demo;
        interface Picker {
            static int pick(int x) { return x; }
            static int pick(int x[])[] { return x; }
            static int[] echo(final int /* element */ [] a, /** other */ boolean b) { return a; }
            static int grid(int[] x[]) { return 1; }
            static int count(int... xs) { return xs.length; }
            default int other() { return 1; }
            class Nested { static int hidden() { return 1; } }
        }
    """)
    summary = tmp_path / "summary.json"
    result = _run(java, "--json", summary)
    assert result.exit_code == 0, result.output
    rows = json.loads(summary.read_bytes())["methods"]
    assert [(r["method"], r["signature"], r["reason"]) for r in rows] == [
        ("Picker.pick(int)", "demo.Picker#pick(I)I", "not-executed"),
        ("Picker.pick(int[])", "demo.Picker#pick([I)[I", "not-executed"),
        ("Picker.echo(int[],boolean)", "demo.Picker#echo([IZ)[I", "not-executed"),
        ("Picker.grid(int[][])", None, "unsupported-type:int[][]"),
        ("Picker.count(int...)", None, "unsupported-type:int..."),
    ]


@pytest.mark.parametrize("execute", [False, True])
def test_verify_reports_invalid_files_separately_and_never_runs_them(
    tmp_path: Path, monkeypatch, execute: bool
) -> None:
    bad = tmp_path / "Broken.java"
    bad.write_text("class Broken { static int id(int x) { return x } }")
    empty = tmp_path / "NoDeclaration.java"
    empty.write_text("class {")
    binary = tmp_path / "Binary.java"
    binary.write_bytes(b"class Binary { static int id(int x){return x;} } // \xff")
    good = tmp_path / "Ready.java"
    good.write_text("class Ready { static int id(int x) { return x; } }")
    summary, report, export = tmp_path / "s.json", tmp_path / "s.html", tmp_path / "out"
    verify = methods.verify_method

    def only_ready(**kwargs):
        assert kwargs["fixture_path"] == good
        return verify(**kwargs)

    monkeypatch.setattr(methods, "verify_method", only_ready)
    args = ["--execute", "--export-tests", export] if execute else []
    result = _run(tmp_path, "--json", summary, "--report", report, *args)
    assert result.exit_code == 0, result.output
    data = json.loads(summary.read_bytes())
    assert [m["method"] for m in data["methods"]] == ["Ready.id(int)"]
    assert data["totals"] == {"verified": 0, "divergent": 0, "blocked": 0, "untested": 1}
    assert data["file_errors"] == [
        {"file": str(path), "state": "blocked", "reason": reason}
        for path, reason in [
            (binary, "invalid-utf8"),
            (bad, "java-parse-error"),
            (empty, "java-parse-error"),
        ]
    ]
    displayed = Text.from_ansi(result.output).plain
    for error in data["file_errors"]:
        for text in (displayed, report.read_text()):
            assert error["file"] in text and error["reason"] in text
    assert not execute or sorted(p.name for p in export.iterdir()) == [
        "Ready.id",
        "verification.json",
    ]


@pytest.mark.parametrize("conflict", [False, True])
def test_verify_counts_distinct_inputs_across_domains_points_and_boundaries(
    tmp_path: Path, conflict: bool
) -> None:
    java = tmp_path / "Sign.java"
    java.write_text("class Sign { static boolean positive(int x) { return x > 0; } }")
    cases = [
        {
            "origin": ["synthetic", "nonpositive"],
            "domain": [["int", "-3", "0"]],
            "expected": ["return", "boolean", "false"],
        },
        {
            "origin": ["synthetic", "overlap"],
            "domain": [["int", "-2", "1" if conflict else "0"]],
            "expected": ["return", "boolean", "false"],
        },
        {
            "origin": ["synthetic", "positive"],
            "inputs": [["int", "1"]],
            "expected": ["return", "boolean", "true"],
        },
    ]
    (tmp_path / "Sign.positive.json").write_text(
        json.dumps(
            {
                "signature": "Sign#positive(I)Z",
                "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
                "cases": cases,
            }
        )
    )
    export, report = tmp_path / "out", tmp_path / "report.html"
    result = _run(
        java, "--execute", "--export-tests", export, "--cases-dir", tmp_path, "--report", report
    )
    assert result.exit_code == int(conflict), result.output
    (row,) = json.loads((export / "verification.json").read_bytes())["methods"]
    assert row["state"] == ("divergent" if conflict else "verified")
    expected = (
        {"match": 4, "divergent": 1, "untested": 4} if conflict else {"match": 5, "untested": 4}
    )
    assert row["inputs"] == expected
    counts = ", ".join(f"{n} {s}" for s, n in sorted(expected.items()))
    displayed = Text.from_ansi(result.output).plain
    assert counts in displayed and counts in report.read_text()
    if conflict:
        assert [d["inputs"] for d in row["divergences"]] == [[["int", "1"]]]
        assert row["divergence_summary"]["omitted"] == 0
        assert not row["divergence_summary"]["compressed_domains"]
        assert "Showing 1 of 1 divergent input (0 omitted)" in displayed
    attempts = json.loads((export / "Sign.positive" / "attempts.json").read_bytes())
    assert [a["origin"] for a in attempts[:3]] == [c["origin"] for c in cases]
    assert len(attempts) == 10
    assert attempts[0]["states"] == {"match": 4}
    assert attempts[1]["states"] == ({"match": 3, "divergent": 1} if conflict else {"match": 3})
    assert attempts[2]["state"] == "match"


def test_verify_overlapping_failure_and_missing_reference_win_over_matches(
    tmp_path: Path, monkeypatch
) -> None:
    from j2py.equivalence import method_reference

    java = tmp_path / "Cost.java"
    java.write_text("class Cost { static int fee(int x) { return x; } }")
    _reviewed_case(tmp_path, java, "Cost#fee(I)I")
    selected = tmp_path / "Cost.fee.json"
    reviewed = json.loads(selected.read_bytes())
    # Beyond the five saved counterexamples, 0 diverges but 1 still matches.
    wrong = {
        "origin": ["synthetic", "conflict"],
        "domain": [["int", "-8", "1"]],
        "expected": ["return", "int", "1"],
    }
    repeated = {**wrong, "domain": [["int", "-8", "-7"]]}
    reviewed["cases"].extend([repeated, wrong])
    selected.write_text(json.dumps(reviewed))

    def unavailable():
        raise method_reference.Unavailable("jvm-unavailable")

    monkeypatch.setattr(method_reference, "_jdk", unavailable)
    export = tmp_path / "out"
    report = tmp_path / "report.html"
    result = _run(
        java,
        "--execute",
        "--jvm-reference",
        "--export-tests",
        export,
        "--cases-dir",
        tmp_path,
        "--report",
        report,
    )
    assert result.exit_code == 1, result.output
    (row,) = json.loads((export / "verification.json").read_bytes())["methods"]
    assert row["inputs"] == {"divergent": 9, "blocked": 5}
    assert len({d["inputs"][0][1] for d in row["divergences"]}) == methods.MAX_DIVERGENCES
    assert row["divergence_summary"]["omitted"] == 4
    assert row["divergence_summary"]["compressed_domains"]
    for text in (Text.from_ansi(result.output).plain, report.read_text()):
        assert "Showing 5 of 9 divergent inputs (4 omitted)" in text
        assert "Compressed domains" in text and "at most 5 examples" in text
        assert str(export / row["bundle"] / "attempts.json") in text
    retained = json.loads((export / row["bundle"] / "attempts.json").read_bytes())
    assert len(retained) == 10 and retained[0]["state"] == "match"
    saved = {r["case_id"] for a in retained for r in a.get("counterexamples", [])}
    assert all(d["case_id"] in saved for d in row["divergences"])


@_needs_jdk
def test_class_literal_reference_is_blocked_without_invalid_python(tmp_path: Path) -> None:
    java = tmp_path / "ClassRef.java"
    java.write_text(
        """
        import java.util.function.Predicate;
        public class ClassRef {
            public static boolean accepts() {
                Predicate<Class<?>> rule = String.class::isAssignableFrom;
                return rule.test(String.class);
            }
        }
        """
    )
    export = tmp_path / "tests"
    result = _run(java, "--execute", "--jvm-reference", "--export-tests", export)
    assert result.exit_code == 0, result.output
    method = json.loads((export / "verification.json").read_text())["methods"][0]
    assert (method["state"], method["reason"]) == ("blocked", "unsafe-name:__j2py_todo__")
