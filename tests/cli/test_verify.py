"""Tests for ``j2py verify`` and the method verification report."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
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
    return CliRunner().invoke(app, ["verify", *map(str, args)], env={"COLUMNS": "600"})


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
    assert first == {
        "inputs": [["int", "-2147483648"], ["int", "-2147483648"]],
        "expected": ["unknown"],
        "observed": ["value", ["integer", "-4294967296"]],
        "reason": "result-not-int",
        "origin": "generated",
    }
    output = " ".join(result.output.split())
    assert "divergent Calc.grow(int,int) with (-2147483648, -2147483648)" in output
    assert "Java: unknown" in output and "Python: -4294967296 result-not-int" in output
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
    assert "<code>-2147483648, -2147483648</code>" in html and "result-not-int" in html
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
    assert grow["divergences"][0]["expected"] == ["return", "int", "0"]
    output = " ".join(result.output.split())
    assert "Java: 0 Python: -4294967296 result-not-int" in output


def test_method_state_and_display() -> None:
    state = methods.method_state
    assert state([]) == ("untested", {})
    assert state([{"state": "untested"}, {"state": "match"}]) == (
        "verified",
        {"untested": 1, "match": 1},
    )
    assert state([{"state": "match"}, {"state": "blocked"}])[0] == "blocked"
    mixed = [{"state": "divergent", "states": {"match": 40, "divergent": 2}}, {"state": "blocked"}]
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
