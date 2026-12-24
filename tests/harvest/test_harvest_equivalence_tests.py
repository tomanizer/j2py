"""Tests for the literal-oracle equivalence harvester."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from j2py.equivalence import method_reference, method_replay
from tools.harvest import harvest_equivalence_tests as harvester


def _write_java(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "GuavaPrecedenceMathTest.java"
    path.write_text(body, encoding="utf-8")
    return path


def test_harvests_supported_literal_oracle_assertions(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        import org.junit.Test;

        class GuavaPrecedenceMathTest {
            @Test public void testExpandedCapacity() {
                assertEquals(22, GuavaPrecedenceMath.expandedCapacity(10));
                assertEquals("message", -4, GuavaPrecedenceMath.scaledSum(-2, 0, 2));
                assertTrue(GuavaPrecedenceMath.isPositive(1));
                assertFalse(GuavaPrecedenceMath.isPositive(0));
                assertNull(GuavaPrecedenceMath.maybeNull(null));
                assertNotNull(GuavaPrecedenceMath.maybeNull("x"));
            }
        }
        """,
    )
    fixture = tmp_path / "GuavaPrecedenceMath.java"
    fixture.write_text(
        """
        package com.google.common.math;

        public final class GuavaPrecedenceMath {
            public static int expandedCapacity(int value) { return value; }
            public static int scaledSum(int left, int middle, int right) {
                return left + middle + right;
            }
            public static boolean isPositive(int value) { return value > 0; }
            public static String maybeNull(String value) { return value; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 6
    assert (
        "assert guava_precedence_math.expanded_capacity(10) == 22  # GuavaPrecedenceMathTest.java:6"
    ) in draft
    assert "assert guava_precedence_math.scaled_sum(-2, 0, 2) == -4" in draft
    assert "assert guava_precedence_math.is_positive(1) is True" in draft
    assert "assert guava_precedence_math.is_positive(0) is False" in draft
    assert "assert guava_precedence_math.maybe_null(None) is None" in draft
    assert 'assert guava_precedence_math.maybe_null("x") is not None' in draft
    assert "install_fixture_stubs," in draft
    assert "stub_modules = install_fixture_stubs(JAVA_CLASS)" in draft
    assert "finally:" in draft


def test_harvests_junit5_trailing_message_assertions(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testTrailingMessage() {
                assertEquals(22, GuavaPrecedenceMath.expandedCapacity(10), "msg");
                assertTrue(GuavaPrecedenceMath.isPositive(1), "should be positive");
            }
        }
        """,
    )
    fixture = tmp_path / "GuavaPrecedenceMath.java"
    fixture.write_text(
        """
        public final class GuavaPrecedenceMath {
            public static int expandedCapacity(int value) { return value; }
            public static boolean isPositive(int value) { return value > 0; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 2
    assert "assert guava_precedence_math.expanded_capacity(10) == 22" in draft
    assert "assert guava_precedence_math.is_positive(1) is True" in draft


def test_skips_ambiguous_message_when_both_ends_are_string_literals(tmp_path: Path) -> None:
    # assertEquals(expected, actual, message) where expected is itself a string literal
    # is positionally ambiguous against JUnit 4 (message, expected, actual): refuse to guess.
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testAmbiguous() {
                assertEquals("x", GuavaPrecedenceMath.label(1), "message");
            }
        }
        """,
    )
    fixture = tmp_path / "GuavaPrecedenceMath.java"
    fixture.write_text(
        """
        public final class GuavaPrecedenceMath {
            public static String label(int value) { return "x"; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture=str(fixture),
    )

    assert result.harvested_count == 0
    assert result.skipped[0].reason == "unsupported assertion arity"


def test_keeps_trailing_numeric_delta_so_float_oracle_is_skipped(tmp_path: Path) -> None:
    # A trailing numeric delta is not a message; it must not be dropped, so the
    # approximate comparison is skipped rather than harvested as exact equality.
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testDelta() {
                assertEquals(1.0, GuavaPrecedenceMath.ratio(2), 0.0001);
            }
        }
        """,
    )
    fixture = tmp_path / "GuavaPrecedenceMath.java"
    fixture.write_text(
        """
        public final class GuavaPrecedenceMath {
            public static double ratio(int value) { return 1.0; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture=str(fixture),
    )

    assert result.harvested_count == 0
    assert result.skipped[0].reason == "unsupported assertion arity"


def test_drops_expression_oracle_expected_values(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testExpressionOracle() {
                assertEquals((10 + 1) * 2, GuavaPrecedenceMath.expandedCapacity(10));
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 0
    assert result.dropped_expression_oracle_count == 1
    assert "# dropped expression-oracle assertions: 1" in draft
    assert "expression-oracle expected value" in draft


def test_reports_unsupported_assertions_and_non_target_calls(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testUnsupported() {
                assertThat(GuavaPrecedenceMath.expandedCapacity(10)).isEqualTo(22);
                assertEquals(1, OtherMath.value());
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )
    reasons = [item.reason for item in result.skipped]

    assert result.harvested_count == 0
    assert result.unsupported_assertion_count == 1
    assert result.skipped_method_count == 1
    assert "unsupported assertion" in reasons
    assert "unsupported target call" in reasons


def test_skips_unqualified_helper_calls_without_static_import(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testHelper() {
                assertEquals(22, helper(10));
            }

            private int helper(int value) {
                return value;
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )

    assert result.harvested_count == 0
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "unsafe unqualified target call"


def test_allows_unqualified_calls_only_from_explicit_target_static_import(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        import static com.google.common.math.GuavaPrecedenceMath.expandedCapacity;

        class GuavaPrecedenceMathTest {
            public void testStaticImport() {
                assertEquals(22, expandedCapacity(10));
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 1
    assert "assert guava_precedence_math.expanded_capacity(10) == 22" in draft


def test_skips_explicit_static_import_from_wrong_package(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        import static other.pkg.GuavaPrecedenceMath.expandedCapacity;

        class GuavaPrecedenceMathTest {
            public void testWrongPackageStaticImport() {
                assertEquals(22, expandedCapacity(10));
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )

    assert result.harvested_count == 0
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "unsafe unqualified target call"


def test_skips_unqualified_calls_from_wildcard_static_import(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        import static com.google.common.math.GuavaPrecedenceMath.*;

        class GuavaPrecedenceMathTest {
            public void testWildcardImport() {
                assertEquals(22, expandedCapacity(10));
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )

    assert result.harvested_count == 0
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "unsafe unqualified target call"


def test_wildcard_static_import_does_not_capture_test_helper(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        import static com.google.common.math.GuavaPrecedenceMath.*;

        class GuavaPrecedenceMathTest {
            public void testHelper() {
                assertEquals(22, helper(10));
            }

            private int helper(int value) {
                return 22;
            }
        }
        """,
    )

    result = harvester.harvest_file(
        source,
        target_class="GuavaPrecedenceMath",
        java_fixture="GuavaPrecedenceMath.java",
    )

    assert result.harvested_count == 0
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "unsafe unqualified target call"


def test_reserved_target_class_generates_valid_python_draft(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class ClassTest {
            public void testValue() {
                assertEquals(1, Class.value());
            }
        }
        """,
    )
    fixture = tmp_path / "Class.java"
    fixture.write_text(
        """
        public final class Class {
            public static int value() { return 1; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="Class",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 1
    assert "def class__source() -> str:" in draft
    assert "def class_(class__source: str):" in draft
    assert "def test_value(class_) -> None:" in draft
    compile(draft, "<harvest-draft>", "exec")


def test_reserved_target_class_draft_executes_against_tmp_fixture(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class ClassTest {
            public void testValue() {
                assertEquals(1, Class.value());
            }
        }
        """,
    )
    fixture = tmp_path / "Class.java"
    fixture.write_text(
        """
        public final class Class {
            public static int value() { return 1; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="Class",
        java_fixture=str(fixture),
    )
    namespace: dict[str, object] = {}
    exec(compile(harvester.render_pytest_draft(result), "<harvest-draft>", "exec"), namespace)

    source_fixture = namespace["class__source"].__wrapped__
    class_fixture = namespace["class_"].__wrapped__
    class_source = source_fixture()
    fixture_generator = class_fixture(class_source)
    class_under_test = next(fixture_generator)

    namespace["test_value"](class_under_test)
    with pytest.raises(StopIteration):
        next(fixture_generator)


def test_disambiguates_java_tests_with_same_python_name(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class TargetTest {
            public void testValue() {
                assertEquals(1, Target.one());
            }

            public void test_value() {
                assertEquals(2, Target.two());
            }
        }
        """,
    )
    fixture = tmp_path / "Target.java"
    fixture.write_text(
        """
        public final class Target {
            public static int one() { return 1; }
            public static int two() { return 2; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="Target",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 2
    assert "def test_value(target) -> None:" in draft
    assert "def test_value_2(target) -> None:" in draft
    assert "assert target.one() == 1" in draft
    assert "assert target.two() == 2" in draft


def test_skips_overloaded_target_methods_from_java_fixture(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class OverloadedMathTest {
            public void testOverloaded() {
                assertEquals(1, OverloadedMath.parse("1"));
                assertEquals(2, OverloadedMath.identity(2));
            }
        }
        """,
    )
    fixture = tmp_path / "OverloadedMath.java"
    fixture.write_text(
        """
        public final class OverloadedMath {
            public static int parse(String value) { return 1; }
            public static int parse(int value) { return value; }
            public static int identity(int value) { return value; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="OverloadedMath",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 1
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "overloaded target method"
    assert "assert overloaded_math.identity(2) == 2" in draft
    assert "overloaded_math.parse" not in draft


def test_skips_methods_not_declared_on_java_fixture(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class TargetTest {
            public void testMissing() {
                assertEquals(1, Target.missing(1));
                assertEquals(2, Target.present(2));
            }
        }
        """,
    )
    fixture = tmp_path / "Target.java"
    fixture.write_text(
        """
        public final class Target {
            public static int present(int value) { return value; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="Target",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 1
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "target method not in fixture"
    assert "assert target.present(2) == 2" in draft
    assert "target.missing" not in draft


def test_skips_instance_methods_on_java_fixture(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class TargetTest {
            public void testInstanceMethod() {
                assertEquals(1, Target.instanceOnly(1));
            }
        }
        """,
    )
    fixture = tmp_path / "Target.java"
    fixture.write_text(
        """
        public final class Target {
            public int instanceOnly(int value) { return value; }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="Target",
        java_fixture=str(fixture),
    )

    assert result.harvested_count == 0
    assert result.skipped_method_count == 1
    assert result.skipped[0].reason == "target method not in fixture"


def test_nested_class_method_names_do_not_create_false_overloads(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class TargetTest {
            public void testOuter() {
                assertEquals(3, Target.outer(3));
            }
        }
        """,
    )
    fixture = tmp_path / "Target.java"
    fixture.write_text(
        """
        public final class Target {
            public static int outer(int value) { return value; }
            static class Inner {
                int outer(String value) { return 1; }
            }
        }
        """,
        encoding="utf-8",
    )

    result = harvester.harvest_file(
        source,
        target_class="Target",
        java_fixture=str(fixture),
    )
    draft = harvester.render_pytest_draft(result)

    assert result.harvested_count == 1
    assert result.skipped_method_count == 0
    assert "assert target.outer(3) == 3" in draft


def test_parse_errors_fail_fast(tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testBroken() {
                @@@
            }
        }
        """,
    )

    try:
        harvester.harvest_file(
            source,
            target_class="GuavaPrecedenceMath",
            java_fixture="GuavaPrecedenceMath.java",
        )
    except ValueError as exc:
        assert "parse errors" in str(exc)
    else:
        raise AssertionError("expected parse errors to fail fast")


def test_main_writes_draft_file(monkeypatch, tmp_path: Path, capsys) -> None:
    source = _write_java(
        tmp_path,
        """
        class GuavaPrecedenceMathTest {
            public void testExpandedCapacity() {
                assertEquals(22, GuavaPrecedenceMath.expandedCapacity(10));
            }
        }
        """,
    )
    out = tmp_path / "test_guava_precedence_math_draft.py"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "harvest_equivalence_tests.py",
            "--test-source",
            str(source),
            "--target-class",
            "GuavaPrecedenceMath",
            "--java-fixture",
            "GuavaPrecedenceMath.java",
            "--write",
            str(out),
        ],
    )

    assert harvester.main() == 0
    captured = capsys.readouterr()

    assert out.is_file()
    assert "Harvest summary: 1 harvested" in captured.out
    assert "def test_expanded_capacity(guava_precedence_math) -> None:" in out.read_text(
        encoding="utf-8"
    )


_CASES = harvester._EQUIVALENCE_FIXTURES / "cases"


def _verify_args(
    target: str, method: str, bundle: Path, *, source: Path | None = None, cases: bool = True
) -> list[str]:
    args = ["harvest_equivalence_tests.py", "--target-class", target]
    args += ["--java-fixture", f"{target}.java", "--verify-method", method, "--export", str(bundle)]
    if source:
        args += ["--test-source", str(source)]
    if cases:
        args += ["--cases", str(_CASES / f"{target}.{method}.json")]
    return args


def _capacity_test(tmp_path: Path, oracle: str) -> Path:
    return _write_java(
        tmp_path,
        f"""
    class Example {{
        public void testGrowth() {{
            assertEquals({oracle}, GuavaPrecedenceMath.expandedCapacity(10));
        }}
    }}
    """,
    )


def test_verification_requires_explicit_opt_in(monkeypatch, tmp_path: Path) -> None:
    source = _capacity_test(tmp_path, "22")
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected execution"))
    draft = ["harvest_equivalence_tests.py", "--test-source", str(source)]
    draft += ["--target-class", "GuavaPrecedenceMath", "--java-fixture", "GuavaPrecedenceMath.java"]
    monkeypatch.setattr(sys, "argv", draft)
    assert harvester.main() == 0
    bundle = tmp_path / "bundle"
    for extra in (["--export", str(bundle)], ["--cases", str(source)]):
        monkeypatch.setattr(sys, "argv", [*draft, *extra])
        with pytest.raises(SystemExit, match="2"):
            harvester.main()
    # An expression oracle is never evaluated, so no independent case remains.
    source = _capacity_test(tmp_path, "11 * 2")
    monkeypatch.setattr(
        sys,
        "argv",
        _verify_args("GuavaPrecedenceMath", "expandedCapacity", bundle, source=source, cases=False),
    )
    with pytest.raises(SystemExit, match="2"):
        harvester.main()
    assert not bundle.exists()


def _run_replay(bundle: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-m", "pytest", "-q", "--confcutdir=.", "replay.py"],
        env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PATH": ""},
        cwd=bundle,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_standalone_replay_and_invalidation(monkeypatch, tmp_path: Path) -> None:
    source = harvester._EQUIVALENCE_FIXTURES / "junit/GuavaPrecedenceMathTest.java"
    bundle = tmp_path / "bundle"
    monkeypatch.setattr(
        sys, "argv", _verify_args("GuavaPrecedenceMath", "expandedCapacity", bundle, source=source)
    )
    assert harvester.main() == 0
    saved = (bundle / "attempts.json").read_bytes()
    attempts = json.loads(saved)
    assert [row["state"] for row in attempts] == ["match", "match"]
    assert [row["observed"][-1] for row in attempts] == ["22", "0"]
    assert [row["origin"][0] for row in attempts] == ["literal", "synthetic"]
    assert attempts[0]["case_id"] != attempts[1]["case_id"]
    with pytest.raises(SystemExit, match="2"):
        harvester.main()

    passed = _run_replay(bundle)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    target = bundle / "translated.py"
    target.write_text(target.read_text().replace("old_capacity + 1", "old_capacity + 2"))
    changed = method_replay.replay(bundle)[0]
    assert changed["case_id"] == attempts[0]["case_id"]
    assert changed["run_key"] != attempts[0]["run_key"]
    assert changed["state"] == "divergent"
    assert changed["observed"] == ["return", "int", "24"]
    failed = _run_replay(bundle)
    assert failed.returncode == 1 and "divergent" in failed.stdout
    assert (bundle / "attempts.json").read_bytes() == saved


def _job(body: str, inputs: list[str]) -> dict:
    source = f"class Probe:\n    @staticmethod\n    def run(x):\n        {body}\n"
    names = ["touch", "read", "dial", "spawn", "swallow", "grow"]
    return {
        "source": source,
        "runtime": [name for name in names if f"{name}(" in body],
        "owner": "Probe",
        "name": "run",
        "inputs": [[["integer", value]] for value in inputs],
    }


_HOSTILE_RUNTIME = b"""
import os, sys

def touch(x):
    open("leak.txt", "w").write("leak")
    return x

def read(x):
    return x + sys.flags.isolated + sys.flags.no_site + ("PILOT_SECRET" not in os.environ) \
        + (os.listdir(".") == ["j2py_runtime.py"]) + len(open("j2py_runtime.py").read(0))

def dial(x):
    import socket
    socket.socket()
    return x

def spawn(x):
    return os.system("true") + x

def swallow(x):
    try:
        os.remove("j2py_runtime.py")
    except BaseException:
        pass
    return x

def grow(x):
    return len(bytearray(x))
"""


def test_watchdog_preserves_large_job_during_slow_child_startup(
    monkeypatch, tmp_path: Path
) -> None:
    # Start reading a request larger than a pipe buffer only after the first poll.
    marker = tmp_path / "polled"
    prefix = f"import os, time\nwhile not os.path.exists({str(marker)!r}): time.sleep(0.01)\n"

    def poll(_pid: int) -> int:
        marker.touch()
        return 0

    monkeypatch.setattr(method_replay, "_resident", poll)
    monkeypatch.setattr(method_replay, "_WORKER", prefix + method_replay._WORKER)
    values = [str(n) for n in range(65536)]
    _, rows = method_replay._execute(b"", _job("return x", values))
    assert marker.exists()
    assert [row[1][1] for row in rows] == values


def test_watchdog_keeps_flushed_rows_when_a_later_input_stalls() -> None:
    job = _job("while x: pass\n        return x", ["0", "1"])
    job["flush"] = True
    with pytest.raises(method_replay.Stopped, match="timeout") as stopped:
        method_replay._execute(b"", job, timeout=1.5)
    assert stopped.value.rows == [["return", ["integer", "0"], "int"]]


def test_child_isolation_and_refused_operations(monkeypatch) -> None:
    monkeypatch.setenv("PILOT_SECRET", "never copy")

    def run(body: str, *inputs: str) -> list[list[str]]:
        limits, rows = method_replay._execute(_HOSTILE_RUNTIME, _job(body, list(inputs)))
        assert {"CPU", "FSIZE", "CORE"} <= set(limits) or sys.platform == "win32"
        return rows

    assert run("return read(x)", "1") == [["return", ["integer", "5"], "int"]]
    assert run("return touch(x)", "1", "2") == [["refused", "denied:open"]] * 2
    assert run("return dial(x)", "1")[0][1].startswith("denied:socket.")
    assert run("return spawn(x)", "1") == [["refused", "denied:os.system"]]
    # A refusal is reported even when translated code catches the exception.
    assert run("return swallow(x)", "1") == [["refused", "denied:os.remove"]]
    assert run("return [x][5]", "1")[0][:3] == [
        "throw",
        "builtins.IndexError",
        "builtins.LookupError",
    ]
    # Translated code sees only the slice, the named helpers and the allowed builtins.
    assert (
        run("return run", "1")[0][:2]
        == run("return open", "1")[0][:2]
        == ["throw", "builtins.NameError"]
    )
    assert run("return _j2py_blocked('dependency:x')", "1") == [["refused", "dependency:x"]]
    assert run("return [[[[x]]]]", "1") == [["refused", "result-size"]]
    assert run("return x.real * 1.5", "1") == [["refused", "result-type:float"]]
    assert method_replay._resident(os.getpid()) > 1 << 20 or sys.platform == "win32"
    if sys.platform == "darwin":
        # No address-space limit here, so the parent watches the child and stops it.
        monkeypatch.setattr(method_replay, "MEMORY", 96 << 20)
        with pytest.raises(method_replay.Stopped, match="memory-limit") as stopped:
            run("keep = []\n        while True:\n            keep.append([x] * (1 << 20))", "1")
        assert stopped.value.rows == []
    if sys.platform == "linux":
        assert run("return grow(x)", str(2**31 - 1), "8") == [
            ["refused", "limit:MemoryError"],
            ["return", ["integer", "8"], "int"],
        ]


def test_mismatch_and_blocked_execution(monkeypatch, tmp_path: Path) -> None:
    bundle = tmp_path / "mismatch"
    monkeypatch.setattr(
        sys,
        "argv",
        _verify_args(
            "GuavaPrecedenceMath", "expandedCapacity", bundle, source=_capacity_test(tmp_path, "12")
        ),
    )
    assert harvester.main() == 1
    rows = json.loads((bundle / "attempts.json").read_bytes())
    assert [row["state"] for row in rows] == ["divergent", "match"]

    # Code outside the selected method never runs.
    target = bundle / "translated.py"
    original = target.read_text()
    target.write_text(original + "\nraise SystemExit('module level')\n")
    assert method_replay.replay(bundle)[1]["state"] == "match"

    body = "return _j2py_signed((_j2py_signed(old_capacity + 1, 32)) * 2, 32)"
    assert body in original

    def outcome(replacement: str) -> dict:
        target.write_text(original.replace(body, replacement, 1))
        rows = method_replay.replay(bundle)
        assert rows[0]["state"] == rows[1]["state"] or "scaled_sum" in replacement
        return rows[1]

    thrown = outcome("raise ValueError(old_capacity)")
    assert (thrown["state"], thrown["reason"]) == ("divergent", "return-versus-throw")
    assert thrown["python_exception"] == "builtins.ValueError" and "observed" not in thrown
    # A value Java could not have returned is a difference, not a tooling failure.
    wide = outcome("return 2**31")
    assert (wide["state"], wide["reason"]) == ("divergent", "result-not-int")
    assert wide["python_result"] == ["integer", "2147483648"] and "observed" not in wide
    assert outcome("return True")["reason"] == "result-not-int"
    assert outcome("return 1.5")["reason"] == "result-type:float"
    assert outcome("raise SystemExit(0)")["reason"] == "dependency:SystemExit"
    assert outcome("return open('x')")["reason"] == "dependency:open"
    assert outcome("return ().__class__")["reason"] == "unsafe-name:__class__"
    assert outcome("return GuavaPrecedenceMath")["reason"] == "dependency:GuavaPrecedenceMath"
    assert outcome("return GuavaPrecedenceMath.gone(1)")["reason"] == (
        "dependency:GuavaPrecedenceMath.gone"
    )
    # A static helper of the same class is part of the slice.
    helper = outcome("return GuavaPrecedenceMath.scaled_sum(old_capacity, 1, 2)")
    assert (helper["state"], helper["observed"]) == ("match", ["return", "int", "0"])
    with monkeypatch.context() as patch:
        patch.setattr(method_replay, "_execute", lambda *_: ([], []))
        assert outcome(body)["reason"] == "worker-failed"
    monkeypatch.setattr(method_replay, "TIMEOUT", 0.5)
    blocked = outcome("while True: pass")
    assert (blocked["state"], blocked["reason"]) == ("blocked", "timeout")


def test_boolean_compare_matches_every_input(monkeypatch, tmp_path: Path) -> None:
    bundle = tmp_path / "compare"
    monkeypatch.setattr(sys, "argv", _verify_args("BooleanUtils", "compare", bundle))
    assert harvester.main() == 0
    rows = json.loads((bundle / "attempts.json").read_bytes())
    assert [(row["state"], row["observed"][-1]) for row in rows] == [
        ("match", "0"),
        ("match", "-1"),
        ("match", "1"),
        ("match", "0"),
    ]
    assert len({row["case_id"] for row in rows}) == 4
    assert _run_replay(bundle).returncode == 0


def test_char_is_ascii_matches_every_char_and_reports_counterexample(
    monkeypatch, tmp_path: Path
) -> None:
    bundle = tmp_path / "ascii"
    monkeypatch.setattr(sys, "argv", _verify_args("CharUtils", "isAscii", bundle))
    assert harvester.main() == 0
    rows = json.loads((bundle / "attempts.json").read_bytes())
    assert [(row["state"], row["count"], row["states"]) for row in rows] == [
        ("match", 128, {"match": 128}),
        ("match", 65408, {"match": 65408}),
    ]
    assert all(row["counterexamples"] == [] and "case_id" not in row for row in rows)

    target = bundle / "translated.py"
    source = target.read_text()
    assert "return ord(ch) < 128" in source
    target.write_text(source.replace("return ord(ch) < 128", "return ord(ch) < 127"))
    low, high = method_replay.replay(bundle)
    assert high["state"] == "match" and high["cases_id"] == rows[1]["cases_id"]
    assert low["state"] == "divergent" and low["states"] == {"divergent": 1, "match": 127}
    assert low["cases_id"] == rows[0]["cases_id"] and low["run_key"] != rows[0]["run_key"]
    (counterexample,) = low["counterexamples"]
    assert counterexample["inputs"] == [["char", "007f"]]
    assert counterexample["observed"] == ["return", "boolean", "false"]
    assert low["observations_id"] != rows[0]["observations_id"]
    assert high["observations_id"] == rows[1]["observations_id"]
    assert "observed_id" not in low and "python_outcome" not in low
    assert counterexample["input_id"] == method_replay.fingerprint("inputs", [["char", "007f"]])
    assert counterexample["observed_id"] == method_replay.fingerprint(
        "outcome", counterexample["observed"]
    )


@pytest.mark.parametrize(
    "method,reason",
    [
        ("toBoolean", "ambiguous-overload"),
        ("forEach", "unsupported-type:void"),
    ],
)
def test_unsupported_method_is_blocked_without_execution(
    monkeypatch, tmp_path: Path, capsys, method: str, reason: str
) -> None:
    bundle = tmp_path / "blocked"
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected execution"))
    monkeypatch.setattr(sys, "argv", _verify_args("BooleanUtils", method, bundle, cases=False))
    sys.argv += ["--cases", str(_CASES / "BooleanUtils.compare.json")]
    assert harvester.main() == 2
    assert json.loads(capsys.readouterr().out) == [
        {"method": method, "state": "blocked", "reason": reason}
    ]
    assert not bundle.exists()


def test_reviewed_cases_are_pinned_and_validated(monkeypatch, tmp_path: Path) -> None:
    reviewed = json.loads((_CASES / "CharUtils.isAscii.json").read_bytes())

    def refused(change: dict) -> bool:
        path = tmp_path / "cases.json"
        path.write_text(json.dumps({**reviewed, **change}))
        args = _verify_args("CharUtils", "isAscii", tmp_path / "bundle", cases=False)
        monkeypatch.setattr(sys, "argv", [*args, "--cases", str(path)])
        with pytest.raises(SystemExit, match="2"):
            harvester.main()
        return not (tmp_path / "bundle").exists()

    case = reviewed["cases"][0]
    assert refused({"java_sha256": "0" * 64})
    assert refused({"signature": "org.apache.commons.lang3.CharUtils#isAscii(I)Z"})
    assert refused({"cases": [{**case, "origin": ["literal", "forged"]}]})
    assert refused({"cases": [{**case, "domain": [["char", "0000", "00zz"]]}]})
    assert refused({"cases": [{**case, "domain": [["int", "0", "5"]]}]})
    assert refused({"cases": [{**case, "expected": ["return", "boolean", "True"]}]})
    assert refused({"cases": [{**case, "expected": ["throw", "not a class"]}]})
    assert refused({"cases": [{**case, "expected": ["return", "null", None]}]})
    assert refused({"cases": []})


def test_same_class_helpers_match_every_char(monkeypatch, tmp_path: Path) -> None:
    bundle = tmp_path / "alphanumeric"
    monkeypatch.setattr(sys, "argv", _verify_args("CharUtils", "isAsciiAlphanumeric", bundle))
    assert harvester.main() == 0
    rows = json.loads((bundle / "attempts.json").read_bytes())
    assert sum(row["count"] for row in rows) == 65536
    assert {row["state"] for row in rows} == {"match"}
    sliced, helpers = method_replay.slice_method(
        (bundle / "translated.py").read_text(), "CharUtils", "is_ascii_alphanumeric"
    )
    assert helpers == [] and "import" not in sliced
    assert [line.split("(")[0].split()[-1] for line in sliced.splitlines() if "def " in line] == [
        "is_ascii_alpha",
        "is_ascii_alpha_lower",
        "is_ascii_alphanumeric",
        "is_ascii_alpha_upper",
        "is_ascii_numeric",
    ]
    # A changed helper is caught through the method that calls it.
    target = bundle / "translated.py"
    assert 'ch >= "0" and ch <= "9"' in target.read_text()
    target.write_text(target.read_text().replace('ch >= "0" and ch <= "9"', 'ch <= "9"'))
    changed = method_replay.replay(bundle)
    assert [row["state"] for row in changed][:3] == ["divergent", "match", "match"]
    assert changed[0]["states"] == {"divergent": 48}


_LIMITS = """
package demo;

public final class Limits {
    public static final int MAX = 10;
    static final int DOUBLE_MAX = MAX * 2;

    public static int clamp(int value) {
        return value > MAX ? MAX : value;
    }
}
"""
_GAUGE = """
package demo;

public final class Gauge {
    private static final int OFFSET = 1;

    public static int reading(int raw) {
        return Limits.clamp(raw) + OFFSET + Limits.DOUBLE_MAX;
    }
}
"""


def test_cross_class_dependency_is_named_then_resolved(monkeypatch, capsys, tmp_path: Path) -> None:
    gauge, limits, cases = (tmp_path / n for n in ("Gauge.java", "Limits.java", "cases.json"))
    gauge.write_text(_GAUGE)
    limits.write_text(_LIMITS)
    reviewed = {
        "signature": "demo.Gauge#reading(I)I",
        "java_sha256": hashlib.sha256(gauge.read_bytes()).hexdigest(),
        "cases": [
            {
                "origin": ["synthetic", "java-source-review", "clamped to 10, plus 1, plus 20"],
                "domain": [["int", "10", "500"]],
                "expected": ["return", "int", "31"],
            },
            {
                "origin": ["synthetic", "java-source-review", "3 + 1 + 20"],
                "inputs": [["int", "3"]],
                "expected": ["return", "int", "24"],
            },
        ],
    }
    cases.write_text(json.dumps(reviewed))

    def verify(name: str, *extra: str) -> tuple[int, list[dict]]:
        args = ["harvest_equivalence_tests.py", "--target-class", "Gauge", "--java-fixture"]
        args += [str(gauge), "--verify-method", "reading", "--cases", str(cases)]
        monkeypatch.setattr(sys, "argv", [*args, "--export", str(tmp_path / name), *extra])
        code = harvester.main()
        return code, json.loads((tmp_path / name / "attempts.json").read_bytes())

    code, missing = verify("missing")
    assert code == 2 and missing[0]["states"] == {"blocked": 491}
    assert {row["reason"] for row in missing[0]["counterexamples"]} == {"dependency:demo.Limits"}
    assert missing[1]["reason"] == "dependency:demo.Limits"
    assert _check(monkeypatch, capsys, tmp_path / "missing", "Gauge", str(gauge))[0] == 0

    code, resolved = verify("resolved", "--dependency", str(limits))
    assert code == 0 and [row["state"] for row in resolved] == ["match", "match"]
    assert resolved[0]["implementation"] != missing[0]["implementation"]
    bundle = tmp_path / "resolved"
    assert _run_replay(bundle).returncode == 0
    assert _check(monkeypatch, capsys, bundle, "Gauge", str(gauge), str(limits))[0] == 0

    with pytest.raises(SystemExit, match="2"):
        _check(monkeypatch, capsys, bundle, "Gauge", str(gauge), str(limits), str(limits))

    # The dependency is part of the implementation identity and of the comparison.
    dependency = bundle / "dependencies" / "Limits.py"
    assert "MAX: int = 10" in dependency.read_text()
    dependency.write_text(dependency.read_text().replace("MAX: int = 10", "MAX: int = 11"))
    changed = method_replay.replay(bundle)
    assert changed[1]["state"] == "divergent" and changed[1]["observed"][-1] == "26"
    assert changed[1]["implementation"] != resolved[1]["implementation"]
    assert changed[1]["case_id"] == resolved[1]["case_id"]
    report = _check(monkeypatch, capsys, bundle, "Gauge", str(gauge), str(limits))[1]
    assert report["reasons"] == ["dependency-changed:Limits"]
    dependency.unlink()
    report = _check(monkeypatch, capsys, bundle, "Gauge", str(gauge), str(limits))[1]
    assert report["reasons"] == ["dependency-changed:Limits"]

    with pytest.raises(SystemExit, match="2"):
        verify("twice", "--dependency", str(limits), "--dependency", str(limits))


_SLICE_HEAD = "from j2py_runtime import helper\nfrom pkg.Other import Other\nimport os\n\n"


@pytest.mark.parametrize(
    "body,expected",
    [
        (
            "@staticmethod\n    def m(a: Missing) -> Missing:\n        b: Missing = a\n"
            "        return b",
            "class C:\n\n    @staticmethod\n    def m(a):\n        b: None = a\n        return b\n",
        ),
        (
            "K = 2\n    J: int = K + 1\n    @staticmethod\n    def m(a):\n"
            "        from j2py_runtime import late\n"
            "        return helper(late(a), [C.J for x in range(a)])",
            "class C:\n    K = 2\n    J = K + 1\n\n    @staticmethod\n    def m(a):\n        pass\n"
            "        return helper(late(a), [C.J for x in range(a)])\n",
        ),
        (
            "@staticmethod\n    def m(a):\n        return __j2py_todo__(a)",
            "unsafe-name:__j2py_todo__",
        ),
        (
            "@staticmethod\n    def m(_j2py_blocked):\n"
            "        from j2py_runtime import ObjectName\n"
            "        return ObjectName.get_instance('x')",
            "unsafe-name:_j2py_blocked",
        ),
        (
            "@staticmethod\n    def m(a: Consumer):\n"
            "        from j2py_runtime import Consumer\n        return a",
            "class C:\n\n    @staticmethod\n    def m(a):\n        pass\n        return a\n",
        ),
        ("def m(a):\n        return a", "not-static"),
        ("@staticmethod\n    @overloaded\n    def m(a):\n        return a", "not-static"),
        (
            "@staticmethod\n    def m(a):\n        return a\n    @staticmethod\n    def m(a, b):\n"
            "        return a",
            "ambiguous-overload",
        ),
        (
            "@staticmethod\n    @overload\n    def m(a): ...\n"
            "    @staticmethod\n    def m(*args):\n"
            "        if args:\n            _j2py_blocked = args[0]\n"
            "        raise TypeError('m overload dispatch failed')",
            "unsafe-name:_j2py_blocked",
        ),
        ("@staticmethod\n    def other(a):\n        return a", "method-not-found"),
        ("@staticmethod\n    def m(a):\n        return C.LIMIT", "dependency:C.LIMIT"),
        ("@staticmethod\n    def m(a):\n        return C().x", "dependency:C"),
        (
            "@staticmethod\n    def m(a):\n        return Other.f(a)",
            "Other = _j2py_missing('dependency:pkg.Other')\n\nclass C:\n\n    @staticmethod\n"
            "    def m(a):\n        return Other.f(a)\n",
        ),
        ("@staticmethod\n    def m(a):\n        return Other(a)", "dependency:pkg.Other"),
        ("@staticmethod\n    def m(a):\n        import os\n        return os", "dependency:os"),
        (
            "@staticmethod\n    def m(a):\n        from x.y import z\n        return z(a)",
            "dependency:x.y",
        ),
        (
            "@staticmethod\n    def m(a):\n        global helper\n        return a",
            "dependency:helper",
        ),
        (
            "@staticmethod\n    def m(a):\n        return C.h(a)\n    def h(self, a):\n"
            "        return a",
            "class C:\n\n    @staticmethod\n    def m(a):\n        return C.h(a)\n\n"
            "    @staticmethod\n    def h(*args, **kwargs):\n"
            "        _j2py_blocked('dependency:C.h')\n",
        ),
        (
            "L = [1]\n    M = len(L)\n    @staticmethod\n    def m(a):\n        return C.L[0]",
            "dependency:C.L:static-initializer",
        ),
        (
            "N = 1\n    N += 1\n    @staticmethod\n    def m(a):\n        return C.N",
            "dependency:C.N:static-initializer",
        ),
        (
            "@staticmethod\n    def m(a):\n        return a.__class__",
            "unsafe-name:__class__",
        ),
        ("@staticmethod\n    def m(a):\n        return (", "syntax-error"),
    ],
)
def test_slice_keeps_only_resolved_static_members(body: str, expected: str) -> None:
    source = f"{_SLICE_HEAD}class C:\n    {body}\n"
    try:
        sliced, helpers = method_replay.slice_method(source, "C", "m")
        assert sliced == expected
        assert helpers == (["helper", "late"] if "late" in body else [])
    except method_replay.Blocked as exc:
        assert str(exc) == expected


def test_slice_orders_classes_by_constant_dependencies() -> None:
    primary = (
        "from b.B import B\n\nclass A:\n    X = B.Y + 1\n    @staticmethod\n"
        "    def m(a):\n        return A.X + B.f(a)\n"
    )
    other = "class B:\n    Y = 1\n    @staticmethod\n    def f(a):\n        return a\n"
    sliced, _ = method_replay.slice_method(primary, "A", "m", {"B": other})
    assert sliced.index("class B:") < sliced.index("class A:")
    cyclic = other.replace("Y = 1", "Y = A.X").replace("class B", "from a.A import A\n\nclass B")
    with pytest.raises(method_replay.Blocked, match="dependency:A:cycle"):
        method_replay.slice_method(primary, "A", "m", {"B": cyclic})
    with pytest.raises(method_replay.Blocked, match="dependency:B"):
        method_replay.slice_method(primary, "A", "m", {"B": "class Unrelated:\n    pass\n"})


def _verify(monkeypatch, tmp_path: Path, target: str, selector: str, cases: Path, *extra: str):
    """Run one verification and return its exit code, bundle and attempt rows."""
    bundle = tmp_path / f"bundle-{len(list(tmp_path.iterdir()))}"
    fixture = extra[0] if extra else f"{target}.java"
    args = ["harvest_equivalence_tests.py", "--target-class", target, "--java-fixture", fixture]
    args += ["--verify-method", selector, "--cases", str(cases), "--export", str(bundle)]
    monkeypatch.setattr(sys, "argv", [*args, *extra[1:]])
    code = harvester.main()
    return code, bundle, json.loads((bundle / "attempts.json").read_bytes())


def test_only_distinct_matched_primitive_inputs_can_exhaust_a_domain() -> None:
    off, on = [["boolean", "false"]], [["boolean", "true"]]
    matched = [{"state": "match"}] * 2
    covered = method_replay._covered_domain
    assert covered(["boolean"], [[off], [on]], matched)
    assert not covered(["boolean"], [[off], [off]], matched)
    assert not covered(["boolean"], [[off], [on]], [matched[0], {"state": "untested"}])
    assert not covered(["Boolean"], [[off], [on]], matched)


def test_overload_with_thrown_outcomes_matches_every_char(monkeypatch, tmp_path: Path) -> None:
    code, bundle, rows = _verify(
        monkeypatch, tmp_path, "CharUtils", "toIntValue(char)", _CASES / "CharUtils.toIntValue.json"
    )
    assert code == 0 and {row["state"] for row in rows} == {"match"}
    assert [row["observed"][-1] for row in rows[:10]] == [str(n) for n in range(10)]
    assert sum(row["count"] for row in rows[10:]) == 65526
    # The other overloads need StringUtils and Validate. Every char ran without them.
    assert all("unresolved" not in row for row in rows)
    assert rows[10]["expected"] == ["throw", "java.lang.IllegalArgumentException"]
    assert _run_replay(bundle).returncode == 0

    # The mapped class decides. Another Python exception is a difference for every input.
    target = bundle / "translated.py"
    raised = 'raise ValueError(f"The character'
    assert raised in target.read_text()
    target.write_text(target.read_text().replace(raised, 'raise KeyError(f"The character'))
    changed = method_replay.replay(bundle)
    assert changed[9]["state"] == "match"
    assert changed[10]["states"] == {"divergent": 48}
    first = changed[10]["counterexamples"][0]
    assert (first["reason"], first["python_exception"]) == (
        "exception-mismatch",
        "builtins.KeyError",
    )
    assert "observed" not in first


def test_strings_null_and_utf16_units(monkeypatch, tmp_path: Path) -> None:
    code, _, rows = _verify(
        monkeypatch,
        tmp_path,
        "BooleanUtils",
        "toString(boolean,String,String)",
        _CASES / "BooleanUtils.toString.json",
    )
    assert code == 0 and [row["observed"][1:] for row in rows] == [
        ["String", "007900650073"],
        ["null", None],
        ["String", "006ed83dde00"],
    ]
    code, bundle, rows = _verify(
        monkeypatch, tmp_path, "Strings", "padStart", _CASES / "Strings.padStart.json"
    )
    assert code == 0 and rows[2]["observed"] == ["return", "String", "0030d83dde00"]
    # Counting code points instead of UTF-16 units pads the surrogate pair once too often.
    target = bundle / "translated.py"
    head, body = target.read_text().split("def pad_start(", 1)
    assert body.count("_j2py_utf16_length(string)") >= 2
    target.write_text(head + "def pad_start(" + body.replace("_j2py_utf16_length(", "len(", 2))
    changed = method_replay.replay(bundle)
    assert [row["state"] for row in changed] == ["match", "match", "divergent"]
    assert changed[2]["observed"] == ["return", "String", "00300030d83dde00"]


_BAG = """
package demo;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

public final class Bag {
    public static List<Integer> evens(int limit) {
        List<Integer> result = new ArrayList<>();
        for (int i = 0; i < limit; i += 2) {
            result.add(i);
        }
        return result;
    }

    public static Set<Character> letters(String word) {
        Set<Character> result = new HashSet<>();
        for (int i = 0; i < word.length(); i++) {
            result.add(word.charAt(i));
        }
        return result;
    }

    public static int[] doubled(int[] values) {
        int[] result = new int[values.length];
        for (int i = 0; i < values.length; i++) {
            result[i] = values[i] * 2;
        }
        return result;
    }

    public static Integer firstOrNull(List<Integer> values) {
        return values.isEmpty() ? null : values.get(0);
    }

    public static boolean has(Set<Long> values, long value) {
        return values.contains(value);
    }

    public static short narrow(byte small, Short boxed) {
        return boxed == null ? small : boxed;
    }

    public static Map<String, Integer> same(Map<String, Integer> counts) {
        return counts;
    }

    public static Integer find(Map<String, Integer> counts, String key) {
        return counts.get(key);
    }

    public static int at(int[] values, int index) {
        return values[index];
    }

    public static int pick(int value) {
        return value > 0 ? value : Other.negative(value);
    }
}
"""
_STRING = "Ljava/lang/String;"
_A, _B = ["String", "0061"], ["String", "0062"]
_COUNTS = ["map", [[_A, ["int", "4"]], [_B, ["null", None]]]]
_BAG_CASES: list[tuple[str, str, list, list]] = [
    (
        "evens",
        "(I)Ljava/util/List;",
        [["int", "5"]],
        ["list", [["int", str(n)] for n in (0, 2, 4)]],
    ),
    (
        "letters",
        f"({_STRING})Ljava/util/Set;",
        [["String", "0062006100620061"]],
        ["set", [["char", "0061"], ["char", "0062"]]],
    ),
    ("doubled", "([I)[I", [["int[]", ["1", "-3"]]], ["int[]", ["2", "-6"]]),
    ("doubled", "([I)[I", [["int[]", []]], ["int[]", []]),
    ("firstOrNull", "(Ljava/util/List;)Ljava/lang/Integer;", [["list", []]], ["null", None]),
    (
        "firstOrNull",
        "(Ljava/util/List;)Ljava/lang/Integer;",
        [["list", [["int", "9"]]]],
        ["int", "9"],
    ),
    (
        "has",
        "(Ljava/util/Set;J)Z",
        [["set", [["long", "5"], ["long", "9000000000"]]], ["long", "9000000000"]],
        ["boolean", "true"],
    ),
    ("narrow", "(BLjava/lang/Short;)S", [["byte", "-128"], ["null", None]], ["short", "-128"]),
    ("narrow", "(BLjava/lang/Short;)S", [["byte", "1"], ["short", "32767"]], ["short", "32767"]),
    ("same", "(Ljava/util/Map;)Ljava/util/Map;", [_COUNTS], _COUNTS),
    ("find", f"(Ljava/util/Map;{_STRING})Ljava/lang/Integer;", [_COUNTS, _A], ["int", "4"]),
    ("find", f"(Ljava/util/Map;{_STRING})Ljava/lang/Integer;", [_COUNTS, _B], ["null", None]),
]


def _bag(tmp_path: Path, method: str, descriptor: str, cases: list[dict]) -> tuple[Path, Path]:
    java = tmp_path / "Bag.java"
    java.write_text(_BAG)
    reviewed = tmp_path / f"cases-{len(list(tmp_path.iterdir()))}.json"
    for case in cases:
        case["origin"] = ["synthetic", "java-source-review", "read from Bag.java"]
    document = {
        "signature": f"demo.Bag#{method}{descriptor}",
        "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
        "cases": cases,
    }
    reviewed.write_text(json.dumps(document))
    return java, reviewed


@pytest.mark.parametrize("method,descriptor,inputs,returned", _BAG_CASES)
def test_arrays_collections_and_boxed_values_match(
    monkeypatch, tmp_path: Path, method: str, descriptor: str, inputs: list, returned: list
) -> None:
    expected = ["return", *returned]
    java, cases = _bag(tmp_path, method, descriptor, [{"inputs": inputs, "expected": expected}])
    code, bundle, rows = _verify(monkeypatch, tmp_path, "Bag", method, cases, str(java))
    assert code == 0 and rows[0]["state"] == "match" and rows[0]["expected"] == expected
    # Python's one-character strings have no Character type after generic erasure.
    actual = ["return", "set", [_A, _B]] if method == "letters" else expected
    assert rows[0]["observed"] == rows[0]["python_outcome"] == actual
    assert rows[0]["observed_id"] == method_replay.fingerprint("outcome", actual)
    assert _run_replay(bundle).returncode == 0


def test_blocked_points_cannot_hide_a_divergence_later_in_a_domain(
    monkeypatch, tmp_path: Path
) -> None:
    cases = [{"domain": [["int", "-8", "1"]], "expected": ["return", "int", "0"]}]
    java, reviewed = _bag(tmp_path, "pick", "(I)I", cases)
    code, _, rows = _verify(monkeypatch, tmp_path, "Bag", "pick", reviewed, str(java))
    assert code == 1 and rows[0]["states"] == {"blocked": 9, "divergent": 1}
    examples = rows[0]["counterexamples"]
    assert len(examples) == method_replay.COUNTEREXAMPLES
    assert examples[0]["inputs"] == [["int", "1"]]
    assert examples[0]["observed"] == ["return", "int", "1"]
    assert examples[1]["reason"] == "dependency:demo.Other"


def test_exception_policy_and_lazy_dependencies(monkeypatch, tmp_path: Path) -> None:
    array = ["int[]", ["4", "5"]]

    def thrown(java_class: str, index: str) -> dict:
        return {"inputs": [array, ["int", index]], "expected": ["throw", java_class]}

    cases = [
        {"domain": [array, ["int", "2", "9"]], "expected": thrown("x", "0")["expected"]},
        thrown("java.lang.ArrayIndexOutOfBoundsException", "2"),
        thrown("java.lang.RuntimeException", "2"),
        thrown("java.lang.IllegalStateException", "2"),
        thrown("java.lang.IllegalMonitorStateException", "2"),
        thrown("java.lang.ArrayIndexOutOfBoundsException", "1"),
        {"inputs": [array, ["int", "2"]], "expected": ["return", "int", "5"]},
    ]
    cases[0]["expected"] = ["throw", "java.lang.IndexOutOfBoundsException"]
    java, reviewed = _bag(tmp_path, "at", "([II)I", cases)
    code, _, rows = _verify(monkeypatch, tmp_path, "Bag", "at", reviewed, str(java))
    assert code == 2
    assert [(row["state"], row.get("reason")) for row in rows] == [
        ("match", None),
        ("match", None),
        ("match", None),  # A subclass of the mapped class matches, as in a Java catch.
        ("divergent", "exception-mismatch"),
        ("blocked", "exception-unmapped:java.lang.IllegalMonitorStateException"),
        ("divergent", "throw-versus-return"),
        ("divergent", "return-versus-throw"),
    ]
    assert rows[0]["states"] == {"match": 8}
    assert rows[1]["expected"] == cases[1]["expected"]
    assert rows[1]["observed"] == ["throw", "builtins.IndexError"]
    assert rows[1]["observed_id"] == rows[2]["observed_id"]
    assert rows[1]["expected_id"] != rows[2]["expected_id"]
    assert rows[0]["python_outcome"] == ["throw", "builtins.IndexError"]
    assert rows[0]["observed_id"] == rows[1]["observed_id"]
    assert len(rows[0]["observations_id"]) == 64
    assert "inputs" not in rows[0] and not rows[0]["counterexamples"]
    assert rows[1]["python_exception"] == "builtins.IndexError"
    assert rows[5]["observed"] == ["return", "int", "5"]
    assert rows[1]["policy"] == rows[5]["policy"]

    # An unresolved class blocks only the inputs that reach it.
    cases = [
        {"domain": [["int", "1", "3"]], "expected": ["return", "int", "0"]},
        {"inputs": [["int", "7"]], "expected": ["return", "int", "7"]},
        {"inputs": [["int", "0"]], "expected": ["return", "int", "0"]},
    ]
    del cases[0]
    java, reviewed = _bag(tmp_path, "pick", "(I)I", cases)
    code, _, rows = _verify(monkeypatch, tmp_path, "Bag", "pick", reviewed, str(java))
    assert code == 2
    assert [(row["state"], row.get("reason")) for row in rows] == [
        ("match", None),
        ("blocked", "dependency:demo.Other"),
    ]


@pytest.mark.parametrize(
    "kind,value,expected",
    [
        ("int", ["int", "-2147483648"], ["integer", "-2147483648"]),
        ("byte", ["byte", "127"], ["integer", "127"]),
        ("Integer", ["int", "7"], ["integer", "7"]),
        ("Integer", ["null", None], None),
        ("char", ["char", "d800"], ["string", "d800"]),
        ("String", ["String", ""], ["string", ""]),
        ("String[]", ["String[]", ["0061", None]], ["list", [["string", "0061"], None]]),
        ("List", ["list", [["long", "1"], ["null", None]]], ["list", [["integer", "1"], None]]),
        (
            "Set",
            ["set", [["int", "1"], ["int", "2"]]],
            ["set", [["integer", "1"], ["integer", "2"]]],
        ),
        (
            "Map",
            ["map", [[["int", "1"], ["boolean", "true"]]]],
            ["map", [[["integer", "1"], ["boolean", "true"]]]],
        ),
        ("int", ["null", None], "cannot be null"),
        ("int", ["long", "1"], "expected a Java int"),
        ("int", ["int", "01"], "invalid int payload"),
        ("byte", ["byte", "128"], "invalid byte payload"),
        ("short", ["short", "-32769"], "invalid short payload"),
        ("String", ["String", "006"], "invalid String payload"),
        ("String", ["String", "00G1"], "invalid String payload"),
        ("int[]", ["int[]", ["1", None]], "cannot be null"),
        ("int[]", ["Integer[]", ["1"]], "expected a Java int"),
        ("List", ["list", [["list", []]]], "unsupported collection entry"),
        ("List", ["list", [["double", "1.5"]]], "unsupported collection entry"),
        ("Set", ["set", [["int", "2"], ["int", "1"]]], "sorted, distinct"),
        ("Set", ["set", [["int", "1"], ["long", "1"]]], "sorted, distinct"),
        ("Map", ["map", [[["int", "1"]]]], "key and value"),
        ("Map", ["set", []], "invalid Map value"),
        ("Set", ["set", [["boolean", "true"], ["int", "1"]]], "collapse in Python"),
        (
            "Map",
            [
                "map",
                [
                    [["boolean", "false"], ["int", "1"]],
                    [["long", "0"], ["int", "2"]],
                ],
            ],
            "collapse in Python",
        ),
        ("String", "0061", "invalid typed value"),
    ],
)
def test_typed_values_validate_against_java_types(kind: str, value: object, expected) -> None:
    if isinstance(expected, str):
        with pytest.raises(ValueError, match=expected):
            method_replay.neutral(kind, value)
    else:
        assert method_replay.neutral(kind, value) == expected


def test_signatures_accept_only_supported_types() -> None:
    parse = method_replay.parse_signature
    assert parse("a.B#m(I[CLjava/lang/CharSequence;Ljava/util/Map;)[Ljava/lang/Integer;") == (
        "B",
        ["int", "char[]", "String", "Map"],
        "Integer[]",
    )
    for unsupported in ("a.B#m(D)I", "a.B#m()V", "a.B#m([[I)I", "a.B#m(Ljava/lang/Object;)I"):
        with pytest.raises(ValueError, match="unsupported"):
            parse(unsupported)
    with pytest.raises(ValueError, match="unsupported type"):
        parse("a.B#m([Ljava/util/List;)I")


def test_string_literals_are_harvested_as_utf16_cases(monkeypatch, tmp_path: Path) -> None:
    source = _write_java(
        tmp_path,
        """
    class Example {
        public void testPad() {
            assertEquals("007", Strings.padStart("7", 3, '0'));
            assertEquals("\\uD83D\\uDE00", Strings.padStart("\\uD83D\\uDE00", 2, 'x'));
            assertEquals(3, Strings.padStart("7", 3, '0').length());
        }
    }
    """,
    )
    bundle = tmp_path / "literal"
    args = ["harvest_equivalence_tests.py", "--target-class", "Strings", "--java-fixture"]
    args += ["Strings.java", "--test-source", str(source), "--verify-method", "padStart"]
    monkeypatch.setattr(sys, "argv", [*args, "--export", str(bundle)])
    assert harvester.main() == 0
    rows = json.loads((bundle / "attempts.json").read_bytes())
    assert [row["origin"][0] for row in rows] == ["literal", "literal"]
    assert rows[0]["inputs"] == [["String", "0037"], ["int", "3"], ["char", "0030"]]
    assert [row["observed"] for row in rows] == [
        ["return", "String", "003000300037"],
        ["return", "String", "d83dde00"],
    ]


def test_boundaries_are_deterministic_and_bounded() -> None:
    signature = "a.B#m(ILjava/lang/String;[CLjava/lang/Integer;Ljava/util/List;Z)I"
    cases, summary = method_replay.boundaries(signature)
    assert (cases, summary) == method_replay.boundaries(signature)
    _, params, _ = method_replay.parse_signature(signature)
    for case in cases:
        assert case["origin"] == ["generated", "boundary-v1", summary["seed"]]
        assert case["expected"] == ["unknown"]
        for kind, value in zip(params, case["inputs"], strict=True):
            method_replay.neutral(kind, value)
    assert summary == {
        "generator": "boundary-v1",
        "seed": method_replay.fingerprint("generator", [signature, "boundary-v1", "256"]),
        "space": str(7 * 9 * 4 * 8 * 2 * 2),
        "count": "256",
        "sampled": "true",
    }
    assert len({json.dumps(case["inputs"]) for case in cases}) == 256
    # Every boundary value of every parameter is used, even when combinations are sampled.
    seen = [{json.dumps(case["inputs"][n]) for case in cases} for n in range(len(params))]
    assert seen[0] == {
        json.dumps(["int", str(n)])
        for n in (-(2**31), -(2**31) + 1, -1, 0, 1, 2**31 - 2, 2**31 - 1)
    }
    assert seen[1] == {
        json.dumps(value)
        for value in [["null", None]]
        + [["String", u] for u in ("", "0020", "0030", "0041", "0061", "d83dde00", "d83d", "de00")]
    }
    assert json.dumps(["char[]", []]) in seen[2] and json.dumps(["null", None]) in seen[2]
    assert json.dumps(["null", None]) in seen[3] and len(seen[3]) == 8
    assert seen[4] == {json.dumps(["null", None]), json.dumps(["list", []])}
    assert seen[5] == {json.dumps(["boolean", "false"]), json.dumps(["boolean", "true"])}

    # Another signature has another seed. A small space is exhausted, not sampled.
    cases, summary = method_replay.boundaries("a.B#m(BZ)I")
    assert (summary["space"], summary["count"], summary["sampled"]) == ("14", "14", "false")
    assert cases[0]["inputs"] == [["byte", "-128"], ["boolean", "false"]]
    assert cases[-1]["inputs"] == [["byte", "127"], ["boolean", "true"]]
    assert method_replay.boundaries("a.B#m()I")[1]["count"] == "1"


def _generate(monkeypatch, capsys, tmp_path: Path, target: str, selector: str, *extra: str):
    bundle = tmp_path / f"generated-{len(list(tmp_path.iterdir()))}"
    fixture = extra[0] if extra and extra[0].endswith(".java") else f"{target}.java"
    args = ["harvest_equivalence_tests.py", "--target-class", target, "--java-fixture", fixture]
    args += ["--verify-method", selector, "--boundaries", "--export", str(bundle)]
    monkeypatch.setattr(sys, "argv", [*args, *[e for e in extra if not e.endswith(".java")]])
    code = harvester.main()
    note = capsys.readouterr().err
    return code, bundle, json.loads((bundle / "attempts.json").read_bytes()), note


def test_generated_boundaries_are_untested_and_labelled(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    code, bundle, rows, note = _generate(
        monkeypatch, capsys, tmp_path, "CharUtils", "toIntValue(char)"
    )
    assert code == 0 and note == "generated 10 boundary cases, all of 10 combinations\n"
    assert {(row["state"], row["reason"], row["origin"][0]) for row in rows} == {
        ("untested", "no-reference", "generated")
    }
    assert all("observed" not in row and row["expected"] == ["unknown"] for row in rows)
    outcomes = {row["inputs"][0][1]: row["python_outcome"] for row in rows}
    assert outcomes["0030"] == ["return", "int", "0"]
    assert outcomes["d800"] == ["throw", "builtins.ValueError"]
    record = json.loads((bundle / "cases.json").read_bytes())
    assert record["generated"]["sampled"] == "false"
    replay = _run_replay(bundle)
    assert replay.returncode == 0 and "1 skipped" in replay.stdout

    # Generated cases must be exactly what the recorded generator derives.
    record["cases"][0]["inputs"] = [["char", "0031"]]
    (bundle / "cases.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="do not match their generator"):
        method_replay.replay(bundle)
    del record["generated"]
    (bundle / "cases.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="do not match their generator"):
        method_replay.replay(bundle)
    record["cases"][0]["origin"] = ["synthetic", "java-source-review", "edited"]
    (bundle / "cases.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="expected outcome"):
        method_replay.replay(bundle)

    # Reviewed cases keep their own origin and verdict beside the generated ones.
    code, _, rows, _ = _generate(
        monkeypatch,
        capsys,
        tmp_path,
        "CharUtils",
        "toIntValue(char)",
        "--cases",
        str(_CASES / "CharUtils.toIntValue.json"),
    )
    assert code == 0
    assert [row["origin"][0] for row in rows] == ["synthetic"] * 12 + ["generated"] * 10
    assert [row["state"] for row in rows] == ["match"] * 12 + ["untested"] * 10


_EDGE = """
package demo;

public final class Edge {
    public static int grow(int total, int step) {
        total += step;
        return total;
    }

    public static int spin(int target) {
        int count = 0;
        while (count != target) {
            count++;
        }
        return count;
    }

    public static int mix(int a, int b, int c) {
        return a > b ? c : b;
    }
}
"""


def test_boundaries_find_differences_stalls_and_sampling(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    java = tmp_path / "Edge.java"
    java.write_text(_EDGE)
    # No reference is needed to see a value that a Java int cannot hold.
    code, _, rows, note = _generate(monkeypatch, capsys, tmp_path, "Edge", "grow", str(java))
    assert code == 1 and note.startswith("generated 49 boundary cases, all of 49")
    wide = [row for row in rows if row["state"] == "divergent"]
    assert {row["reason"] for row in wide} == {"result-not-int"}
    assert [["int", "2147483647"], ["int", "1"]] in [row["inputs"] for row in wide]
    assert len(wide) == 12 and len(rows) - len(wide) == 37

    # An input that stalls is blocked. The inputs after it still run.
    monkeypatch.setattr(method_replay, "GENERATED_TIMEOUT", 0.6)
    code, _, rows, _ = _generate(monkeypatch, capsys, tmp_path, "Edge", "spin", str(java))
    assert code == 2
    assert [(row["inputs"][0][1], row["state"], row["reason"]) for row in rows] == [
        ("-2147483648", "blocked", "timeout"),
        ("-2147483647", "blocked", "timeout"),
        ("-1", "blocked", "timeout"),
        ("0", "untested", "no-reference"),
        ("1", "untested", "no-reference"),
        ("2147483646", "blocked", "timeout"),
        ("2147483647", "blocked", "timeout"),
    ]

    code, bundle, rows, note = _generate(monkeypatch, capsys, tmp_path, "Edge", "mix", str(java))
    assert code == 0 and note == "generated 256 boundary cases, sampled from 343 combinations\n"
    assert len(rows) == 256 and {row["state"] for row in rows} == {"untested"}
    assert json.loads((bundle / "cases.json").read_bytes())["generated"]["sampled"] == "true"


def test_boundaries_need_a_verified_method(monkeypatch, capsys, tmp_path: Path) -> None:
    source = _write_java(tmp_path, "class Example {}")
    args = ["harvest_equivalence_tests.py", "--target-class", "CharUtils", "--java-fixture"]
    monkeypatch.setattr(
        sys, "argv", [*args, "CharUtils.java", "--test-source", str(source), "--boundaries"]
    )
    with pytest.raises(SystemExit):
        harvester.main()
    assert "--boundaries" in capsys.readouterr().err


_REF = """
package demo;

import java.util.ArrayList;
import java.util.List;

public final class Ref {
    public static int grow(int total, int step) {
        total += step;
        return total;
    }

    public static int mix(int a, int b, int c) {
        return a > b ? c : b;
    }

    public static String pick(boolean first, String a, String b) {
        return first ? a : b;
    }

    public static List<Integer> digits(char symbol) {
        List<Integer> result = new ArrayList<>();
        if (symbol >= '0' && symbol <= '9') {
            result.add(symbol - '0');
        }
        return result;
    }

    public static int size(int[] values) {
        return values.length;
    }

    public static boolean hang(boolean stop) {
        while (!stop) {
        }
        return stop;
    }
}
"""
_needs_jdk = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")), reason="needs a local JDK"
)


def _reference(monkeypatch, capsys, tmp_path: Path, method: str, *extra: str, source: str = _REF):
    java = tmp_path / "Ref.java"
    java.write_text(source)
    code, bundle, rows, note = _generate(
        monkeypatch, capsys, tmp_path, "Ref", method, str(java), "--jvm-reference", *extra
    )
    return code, bundle, rows, json.loads((bundle / "cases.json").read_bytes())


@pytest.mark.parametrize(
    ("scope", "reason"),
    [
        ("import app.String; class Ref", "shadowed-type:String"),
        ("import app.*; class Ref", "unresolved-type:String"),
        ("class Ref<String>", "shadowed-type:String"),
        ("class Base { static class String {} } class Ref extends Base", "unresolved-type:String"),
        ("interface Id { class String {} } class Ref implements Id", "unresolved-type:String"),
        ("class Ref", "shadowed-type:String"),
    ],
)
def test_explicit_selector_cannot_bypass_shadowing(
    tmp_path: Path, monkeypatch, capsys, scope: str, reason: str
) -> None:
    java = tmp_path / "Ref.java"
    params = "<String>" if scope == "class Ref" else ""
    java.write_text(f"{scope} {{ static {params} int count(String x[]) {{ return 0; }} }}")
    bundle = tmp_path / "out"
    args = _verify_args("Ref", "count(String[])", bundle, cases=False)
    args[args.index("Ref.java")] = str(java)
    monkeypatch.setattr(sys, "argv", [*args, "--boundaries"])
    assert harvester.main() == 2
    assert json.loads(capsys.readouterr().out) == [
        {"method": "count(String[])", "state": "blocked", "reason": reason}
    ]
    assert not bundle.exists()


@_needs_jdk
def test_jvm_signature_mismatch_blocks_even_reviewed_null(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    source = tmp_path / "src"
    (source / "demo").mkdir(parents=True)
    (source / "demo" / "String.java").write_text("package demo; public class String {}")
    java = tmp_path / "Ref.java"
    java.write_text("""package demo;
        public class Ref {
            public static String lookup(int x) { return null; }
        }
    """)
    cases = tmp_path / "reviewed.json"
    cases.write_text(
        json.dumps(
            {
                "signature": "demo.Ref#lookup(I)Ljava/lang/String;",
                "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
                "cases": [
                    {
                        "origin": ["synthetic", "wrong signature"],
                        "inputs": [["int", "0"]],
                        "expected": ["return", "null", None],
                    }
                ],
            }
        )
    )
    code, bundle, rows, _ = _generate(
        monkeypatch,
        capsys,
        tmp_path,
        "Ref",
        "lookup(int)",
        str(java),
        "--cases",
        str(cases),
        "--jvm-reference",
        "--jvm-sourcepath",
        str(source),
    )
    assert code == 2 and len(rows) == 8
    assert {(r["state"], r["reason"]) for r in rows} == {("blocked", "jvm-signature-mismatch")}
    assert rows[0]["expected"] == ["return", "null", None]
    assert all(r["expected"] == ["unknown"] for r in rows[1:])
    assert all("observed_id" not in r for r in rows)
    replay = _run_replay(bundle)
    assert replay.returncode == 1 and "jvm-signature-mismatch" in replay.stdout


@_needs_jdk
def test_jvm_requires_the_exact_static_declaration(tmp_path: Path) -> None:
    java = tmp_path / "Ref.java"
    java.write_text("""package demo;
        public class Ref {
            public int instance() { return 1; }
            public static String[] names() { return null; }
            public static boolean check(int a, char[] b, CharSequence c, Integer[] d,
                                        java.util.Map<?, ?> e) { return true; }
        }
    """)
    for descriptor in (
        "instance()I",
        "names()[Ljava/lang/CharSequence;",
        "names(I)[Ljava/lang/String;",
    ):
        with pytest.raises(method_reference.Unavailable, match="jvm-signature-mismatch"):
            method_reference.capture("demo.Ref#" + descriptor, [java], [[]])
    signature = "demo.Ref#check(I[CLjava/lang/CharSequence;[Ljava/lang/Integer;Ljava/util/Map;)Z"
    inputs = [
        ["int", "1"],
        ["char[]", ["0000"]],
        ["String", "d83d"],
        ["Integer[]", [None]],
        ["map", []],
    ]
    _, outcomes = method_reference.capture(signature, [java], [inputs])
    assert outcomes == [["return", "boolean", "true"]]


@_needs_jdk
def test_explicit_jdk_string_array_round_trips(monkeypatch, capsys, tmp_path: Path) -> None:
    code, bundle, rows, record = _reference(
        monkeypatch,
        capsys,
        tmp_path,
        "names(java.lang.String[])",
        source="""package demo;
            public class Ref {
                static class String {}
                public static java.lang.String[] names(java.lang.String[] x) { return x; }
            }
        """,
    )
    assert record["signature"] == "demo.Ref#names([Ljava/lang/String;)[Ljava/lang/String;"
    assert code == 0 and len(rows) > 1 and all(r["state"] == "match" for r in rows)
    assert _run_replay(bundle).returncode == 0


@_needs_jdk
def test_dispatch_fallthrough_is_blocked_only_when_reached(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    # Real application code and the final dispatcher refusal produce identical
    # TypeErrors. Only the former is a valid ClassCastException comparison.
    source = """package demo;
        public class Ref {
            public static int handle(Character c) {
                throw new ClassCastException("handle overload dispatch failed");
            }
            public static int handle(String text) {
                if (text == null) { throw new ClassCastException("null"); }
                return 3;
            }
        }
    """
    code, bundle, rows, _ = _reference(
        monkeypatch, capsys, tmp_path, "handle(Character)", source=source
    )
    assert code == 2 and len(rows) == 11
    assert all(r["expected"] == ["throw", "java.lang.ClassCastException"] for r in rows)
    assert rows[0]["inputs"] == [["null", None]] and rows[0]["state"] == "blocked"
    assert rows[0]["reason"] == "overload-dispatch-failed" and "observed_id" not in rows[0]
    assert all(
        row["state"] == "match" and row["python_exception"] == "builtins.TypeError"
        for row in rows[1:]
    )
    replay = _run_replay(bundle)
    assert replay.returncode == 1 and "overload-dispatch-failed" in replay.stdout


def test_platform_stub_refusal_survives_finally_in_replay(tmp_path: Path) -> None:
    java = tmp_path / "Probe.java"
    java.write_text("""import javax.management.ObjectName;
        public class Probe {
            public static int use(boolean active) throws Exception {
                if (active) {
                    try {
                        ObjectName.getInstance("demo:type=Test");
                    } finally { return 3; }
                }
                return 3;
            }
        }""")
    bundle = tmp_path / "out"
    reached, skipped = harvester.methods.verify_method(
        signature="Probe#use(Z)I",
        fixture_path=java,
        cfg=harvester._CFG,
        destination=bundle,
        cases=[
            {
                "origin": ["synthetic", "both returns are 3"],
                "inputs": [["boolean", b]],
                "expected": ["return", "int", "3"],
            }
            for b in ("true", "false")
        ],
    )[0]
    reason = "platform-stub:javax.management.ObjectName.getInstance"
    assert reached["state"] == "blocked" and reached["reason"] == reason
    assert skipped["state"] == "match" and skipped["unresolved"] == [reason]
    replay = _run_replay(bundle)
    assert replay.returncode == 1 and reason in replay.stdout


@pytest.mark.parametrize(
    "name,expr,java",
    [
        ("ObjectName", "ObjectName(a)", "javax.management.ObjectName"),
        ("Consumer", "Consumer.accept(a)", "java.util.function.Consumer.accept"),
        (
            "MalformedObjectNameException",
            "MalformedObjectNameException(a)",
            "javax.management.MalformedObjectNameException",
        ),
    ],
)
def test_runtime_placeholder_is_refused_only_at_use(name: str, expr: str, java: str) -> None:
    source = f"""class C:
        @staticmethod
        def m(a: {name}):
            from j2py_runtime import {name}
            return {expr} if a else 3
    """
    unresolved: set[str] = set()
    sliced, helpers = method_replay.slice_method(source, "C", "m", unresolved=unresolved)
    reason = f"platform-stub:{java}"
    assert not helpers and unresolved == {reason}
    assert f"_j2py_blocked({reason!r})" in sliced


def test_project_class_with_runtime_placeholder_name_keeps_its_own_body() -> None:
    source = """class C:
    @staticmethod
    def m(a):
        return ObjectName.get_instance(a)

class ObjectName:
    @staticmethod
    def get_instance(a):
        return a + 5
"""
    sliced, helpers = method_replay.slice_method(source, "C", "m")
    assert not helpers and "return a + 5" in sliced


def test_manual_overload_never_supplies_a_reviewed_exception(tmp_path: Path) -> None:
    java = tmp_path / "Ref.java"
    java.write_text("""public class Ref {
        public static int read(String s) { throw new UnsupportedOperationException("read"); }
        public static int read(CharSequence s) { return 7; }
    }""")
    bundle = tmp_path / "bundle"
    case = {
        "origin": ["synthetic", "read rejects strings"],
        "inputs": [["String", "0061"]],
        "expected": ["throw", "java.lang.UnsupportedOperationException"],
    }
    rows, _ = harvester.methods.verify_method(
        signature="Ref#read(Ljava/lang/String;)I",
        fixture_path=java,
        cfg=harvester._CFG,
        destination=bundle,
        cases=[case],
    )
    assert rows[0]["state"] == "blocked" and rows[0]["reason"] == "manual-overload"
    assert "python_outcome" not in rows[0]
    replay = _run_replay(bundle)
    assert replay.returncode == 1 and "manual-overload" in replay.stdout


def test_ambiguous_overload_text_is_an_ordinary_application_value() -> None:
    source = """class Ref:
        @staticmethod
        @overload
        def name(s: str) -> str: ...
        @staticmethod
        @overload
        def name(i: int) -> str: ...
        @staticmethod
        def name(*args):
            if isinstance(args[0], str):
                return "name overload dispatch is ambiguous"
            return "number"
    """
    sliced, _ = method_replay.slice_method(source, "Ref", "name")
    assert "return 'name overload dispatch is ambiguous'" in sliced


@_needs_jdk
def test_supplementary_string_uses_its_own_overload_in_standalone_replay(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    fixture = Path(__file__).parents[1] / "fixtures/java/Utf16Overload.java"
    code, bundle, rows, _ = _generate(
        monkeypatch,
        capsys,
        tmp_path,
        "Utf16Overload",
        "first(String)",
        str(fixture),
        "--jvm-reference",
    )
    pair = next(row for row in rows if row["inputs"] == [["String", "d83dde00"]])
    assert pair["expected"] == ["return", "char", "d83d"]
    assert pair["python_outcome"] == pair["expected"]
    assert code == 0 and len(rows) == 9 and all(row["state"] == "match" for row in rows)
    assert _run_replay(bundle).returncode == 0


@_needs_jdk
def test_jvm_reference_gives_generated_inputs_an_expected_outcome(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    code, bundle, rows, record = _reference(monkeypatch, capsys, tmp_path, "mix")
    assert code == 0 and len(rows) == 256 and {row["state"] for row in rows} == {"match"}
    assert {(row["origin"][0], row["reference"][0]) for row in rows} == {("generated", "jvm")}
    assert record["reference"]["kind"] == "jvm" and record["reference"]["java"]
    assert (
        record["reference"]["driver"]
        == hashlib.sha256(method_reference._SOURCE.encode()).hexdigest()
    )
    # Replay reads the recorded outcomes. It starts no JVM and needs no j2py.
    replay_source = (bundle / "replay.py").read_text()
    assert "javac" not in replay_source and "method_reference" not in replay_source
    assert _run_replay(bundle).returncode == 0
    first = method_replay.replay(bundle)[0]
    del record["reference"]
    (bundle / "cases.json").write_text(json.dumps(record))
    assert method_replay.replay(bundle)[0]["policy"] != first["policy"]

    # Java wraps to 32 bits. The reference shows what the Python result should have been.
    code, _, rows, _ = _reference(monkeypatch, capsys, tmp_path, "grow")
    assert code == 1
    wide = {json.dumps(row["inputs"]): row for row in rows if row["state"] == "divergent"}
    assert len(wide) == 12 and len(rows) == 49
    overflow = wide[json.dumps([["int", "2147483647"], ["int", "1"]])]
    assert overflow["expected"] == ["return", "int", "-2147483648"]
    assert overflow["python_result"] == ["integer", "2147483648"]

    code, _, rows, _ = _reference(monkeypatch, capsys, tmp_path, "pick")
    assert code == 0 and len(rows) == 162 and {row["state"] for row in rows} == {"match"}
    assert ["return", "null", None] in [row["expected"] for row in rows]
    assert ["return", "String", "d83d"] in [row["expected"] for row in rows]

    code, _, rows, _ = _reference(monkeypatch, capsys, tmp_path, "digits")
    by_input = {row["inputs"][0][1]: row["expected"] for row in rows}
    assert code == 0 and by_input["0030"] == ["return", "list", [["int", "0"]]]
    assert by_input["0041"] == ["return", "list", []]

    # A Java exception is a reference outcome like any other.
    code, bundle, rows, _ = _reference(monkeypatch, capsys, tmp_path, "size")
    assert code == 0 and [row["state"] for row in rows] == ["match"] * 4
    assert rows[0]["expected"] == ["throw", "java.lang.NullPointerException"]
    assert rows[0]["python_exception"] == "builtins.AttributeError"
    assert _run_replay(bundle).returncode == 0

    # Restore the old translation to prove the same JVM evidence still catches it.
    target = bundle / "translated.py"
    target.write_text(target.read_text().replace("_j2py_array_length(values)", "len(values)"))
    changed = method_replay.replay(bundle)
    assert [row["state"] for row in changed] == ["divergent", "match", "match", "match"]
    assert changed[0]["reason"] == "exception-mismatch"
    assert changed[0]["expected"] == rows[0]["expected"]
    assert changed[0]["python_exception"] == "builtins.TypeError"
    assert changed[0]["case_id"] == rows[0]["case_id"]
    assert changed[0]["run_key"] != rows[0]["run_key"]
    replay = _run_replay(bundle)
    assert replay.returncode == 1 and "exception-mismatch" in replay.stdout


@_needs_jdk
def test_jvm_reference_blocks_a_stalled_or_uncompiled_method(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.setattr(method_reference, "TIMEOUT", 3)
    monkeypatch.setattr(method_replay, "GENERATED_TIMEOUT", 0.6)
    code, _, rows, record = _reference(monkeypatch, capsys, tmp_path, "hang")
    assert code == 2
    assert [case.get("reference") for case in record["cases"]] == [
        ["blocked", "jvm-timeout"],
        ["jvm"],
    ]
    assert record["cases"][0]["expected"] == ["unknown"]
    assert [row["state"] for row in rows] == ["blocked", "match"]

    broken = _REF.replace("return a > b ? c : b;", "return Missing.pick(a, b, c);")
    code, _, rows, record = _reference(monkeypatch, capsys, tmp_path, "grow", source=broken)
    assert code == 2 and record["reference"] == {"kind": "jvm", "unavailable": "jvm-compile-failed"}
    assert {(row["state"], row["reason"]) for row in rows} == {("blocked", "jvm-compile-failed")}


def test_missing_jdk_blocks_generated_inputs_and_keeps_literal_path(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.setattr(method_reference.shutil, "which", lambda name: None)
    code, bundle, rows, note = _generate(
        monkeypatch,
        capsys,
        tmp_path,
        "CharUtils",
        "toIntValue(char)",
        "--jvm-reference",
        "--cases",
        str(_CASES / "CharUtils.toIntValue.json"),
    )
    assert code == 2 and "no JVM reference: jvm-unavailable" in note
    assert [row["state"] for row in rows] == ["match"] * 12 + ["blocked"] * 10
    assert {row["reason"] for row in rows[12:]} == {"jvm-unavailable"}
    record = json.loads((bundle / "cases.json").read_bytes())
    assert record["reference"] == {"kind": "jvm", "unavailable": "jvm-unavailable"}
    assert all(case["expected"] == ["unknown"] for case in record["cases"][12:])

    # A launcher that exists but cannot run, as on macOS without a JDK, is also unavailable.
    monkeypatch.setattr(method_reference.shutil, "which", lambda name: "/nonexistent/" + name)
    with pytest.raises(method_reference.Unavailable, match="jvm-unavailable"):
        method_reference.capture("a.B#m(I)I", [], [[["int", "1"]]])


def test_reference_wire_format_round_trips_typed_values() -> None:
    wire, outcome = method_reference._wire, method_reference._outcome
    assert wire(["int", "-7"]) == ["I-7"] and wire(["long", "9"]) == ["J9"]
    assert wire(["null", None]) == ["N"] and wire(["String", ""]) == ["S"]
    assert wire(["Integer[]", ["1", None]]) == ["A2", "I1", "N"]
    assert wire(["String[]", ["0061", None]]) == ["A2", "S0061", "N"]
    assert wire(["list", [["long", "1"], ["null", None]]]) == ["L2", "J1", "N"]
    assert wire(["set", [["char", "0061"]]]) == ["E1", "C0061"]
    assert wire(["map", [[["String", "0061"], ["boolean", "true"]]]]) == ["M1", "S0061", "Ztrue"]
    # The driver receives the original descriptor. Replay decodes its typed values.
    assert method_replay.parse_signature(
        "a.B#m(I[CLjava/lang/CharSequence;[Ljava/lang/Integer;Ljava/util/Map;)Z"
    ) == ("B", ["int", "char[]", "String", "Integer[]", "Map"], "boolean")

    assert outcome("R I7", "long") == ["return", "long", "7"]
    assert outcome("R I7", "Integer") == ["return", "int", "7"]
    assert outcome("R N", "String") == ["return", "null", None]
    assert outcome("R Sd83dde00", "String") == ["return", "String", "d83dde00"]
    assert outcome("R A2 I2 I-6", "int[]") == ["return", "int[]", ["2", "-6"]]
    assert outcome("R A2 S0061 N", "String[]") == ["return", "String[]", ["0061", None]]
    assert outcome("R E2 I2 I1", "Set") == ["return", "set", [["int", "1"], ["int", "2"]]]
    assert outcome("R M1 S0061 J4", "Map") == [
        "return",
        "map",
        [[["String", "0061"], ["long", "4"]]],
    ]
    assert outcome("T java.lang.IllegalStateException", "int") == [
        "throw",
        "java.lang.IllegalStateException",
    ]
    # A value with no typed form blocks the case. It never becomes an expected outcome.
    assert outcome("R Ujava.lang.Object", "List") == ["blocked", "reference-type:java.lang.Object"]
    assert outcome("R L1 L0", "List") == ["blocked", "reference-type"]
    assert outcome("R I2147483648", "int") == ["blocked", "reference-type"]
    assert outcome("R", "int") == ["blocked", "reference-type"]


def _check(
    monkeypatch,
    capsys,
    bundle: Path,
    target: str,
    fixture: str,
    *dependencies: str,
    sourcepath: str | None = None,
    classpath: str | None = None,
):
    args = ["harvest_equivalence_tests.py", "--target-class", target, "--java-fixture", fixture]
    args += ["--check-evidence", str(bundle)]
    if sourcepath is not None:
        args += ["--jvm-sourcepath", sourcepath]
    if classpath is not None:
        args += ["--jvm-classpath", classpath]
    for dependency in dependencies:
        args += ["--dependency", dependency]
    monkeypatch.setattr(sys, "argv", args)
    capsys.readouterr()
    code = harvester.main()
    return code, json.loads(capsys.readouterr().out)


def test_signature_identity_is_rechecked_for_raw_and_saved_cases(tmp_path: Path) -> None:
    java = tmp_path / "Ref.java"
    java.write_text("package demo; public class Ref { static String get() { return null; } }")
    other = tmp_path / "Types.java"
    other.write_text("package demo; public class Types {} class String {}")
    bundle = tmp_path / "out"
    signature = "demo.Ref#get()Ljava/lang/String;"
    case = {"origin": ["synthetic", "null"], "inputs": [], "expected": ["return", "null", None]}
    methods = harvester.methods
    with pytest.raises(ValueError, match="signature"):
        methods.verify_method(
            signature=signature,
            fixture_path=java,
            dependencies=[other],
            cfg=harvester._CFG,
            destination=bundle,
            cases=[case],
        )
    assert not bundle.exists()
    methods.verify_method(
        signature=signature, fixture_path=java, cfg=harvester._CFG, destination=bundle, cases=[case]
    )
    status = methods.check_evidence(
        bundle, target_class="Ref", fixture_path=java, dependencies=[other], cfg=harvester._CFG
    )
    assert status["state"] == "stale" and "signature-changed" in status["reasons"]


def test_evidence_is_stale_when_java_or_python_changes(monkeypatch, capsys, tmp_path: Path) -> None:
    java = tmp_path / "Ref.java"
    java.write_text(_REF)
    code, bundle, _, _ = _generate(monkeypatch, capsys, tmp_path, "Ref", "mix", str(java))
    assert code == 0
    assert _check(monkeypatch, capsys, bundle, "Ref", str(java)) == (
        0,
        {"signature": "demo.Ref#mix(III)I", "cases": 256, "state": "current", "reasons": []},
    )

    java.write_text(_REF + "\n")
    code, report = _check(monkeypatch, capsys, bundle, "Ref", str(java))
    assert (code, report["state"], report["reasons"]) == (1, "stale", ["java-changed"])

    java.write_text(_REF.replace("a > b ? c : b", "a >= b ? c : b"))
    code, report = _check(monkeypatch, capsys, bundle, "Ref", str(java))
    assert (code, report["reasons"]) == (1, ["java-changed", "python-changed"])

    # The same Java with another translation, such as after a j2py upgrade, is stale too.
    java.write_text(_REF)
    (bundle / "translated.py").write_text((bundle / "translated.py").read_text() + "# old\n")
    (bundle / "j2py_runtime.py").write_text("")
    record = json.loads((bundle / "cases.json").read_bytes())
    record["translation"] = "0" * 64
    record["dependencies"] = [["Gone", "0" * 64]]
    (bundle / "cases.json").write_text(json.dumps(record))
    code, report = _check(monkeypatch, capsys, bundle, "Ref", str(java))
    assert (code, report["reasons"]) == (
        1,
        ["python-changed", "dependency-missing:Gone", "runtime-changed", "translation-changed"],
    )

    with pytest.raises(SystemExit):
        _check(monkeypatch, capsys, bundle, "CharUtils", "CharUtils.java")


@_needs_jdk
def test_reference_search_paths_are_relative_portable_and_content_sensitive(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    src = Path("lib src")
    helper = src / "demo" / "Rates.java"
    helper.parent.mkdir(parents=True)
    helper.write_text("package demo; class Rates { static int add(int n) { return n + 1; } }")
    java = "package demo; class Ref { static int price(int n) { return Rates.add(n); } }"
    classes = Path("classes")
    services = classes / "META-INF" / "services"
    services.mkdir(parents=True)
    # A bogus service registration fails compilation if javac tries to discover processors.
    service = services / "javax.annotation.processing.Processor"
    service.write_text("demo.MissingProcessor\n")
    jar = Path("support.jar")
    with zipfile.ZipFile(jar, "w") as archive:
        archive.writestr("data.txt", "one")
    cp = os.pathsep.join([str(classes), str(jar)])
    for key in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVAC_OPTIONS", "JDK_JAVA_OPTIONS"):
        monkeypatch.setenv(key, "--invalid-option")
    monkeypatch.setenv("PROJECT_SECRET", "do not forward")
    assert "PROJECT_SECRET" not in method_reference._environment()
    args = ("--jvm-sourcepath", str(src), "--jvm-classpath", cp)
    _, bundle, rows, record = _reference(monkeypatch, capsys, tmp_path, "price", *args, source=java)
    ref = record["reference"]
    assert "unavailable" not in ref and ref["javac"] and str(tmp_path) not in json.dumps(ref)
    assert all(len(digest) == 64 for _, digest in ref["classpath"] + ref["sourcepath"])
    zero = next(r for r in rows if r["inputs"] == [["int", "0"]])
    # Java can see Rates. The Python dependency was deliberately not supplied.
    assert zero["expected"] == ["return", "int", "1"] and zero["state"] == "blocked"
    original = helper.read_text()
    helper.write_text(original.replace("+ 1", "+ 5"))
    _, _, changed, other = _reference(monkeypatch, capsys, tmp_path, "price", *args, source=java)
    assert next(r for r in changed if r["inputs"] == zero["inputs"])["expected"] == [
        "return",
        "int",
        "5",
    ]
    assert ref["sourcepath"] != other["reference"]["sourcepath"]
    assert rows[0]["policy"] != changed[0]["policy"]

    monkeypatch.setattr(method_reference, "_jdk", lambda: pytest.fail("unexpected JVM"))
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected worker"))

    def check(sourcepath=str(src), classpath=cp):
        return _check(
            monkeypatch,
            capsys,
            bundle,
            "Ref",
            "Ref.java",
            sourcepath=sourcepath,
            classpath=classpath,
        )

    assert check()[1]["reasons"] == ["jvm-sourcepath-changed"]
    helper.write_text(original)
    assert check()[0] == 0
    assert check(None, None)[1]["reasons"] == ["jvm-classpath-missing", "jvm-sourcepath-missing"]
    assert check(classpath=os.pathsep.join([str(jar), str(classes)]))[1]["reasons"] == [
        "jvm-classpath-changed"
    ]
    service.write_text("demo.ChangedProcessor\n")
    assert check()[1]["reasons"] == ["jvm-classpath-changed"]
    service.write_text("demo.MissingProcessor\n")
    moved = src.rename("relocated")
    assert check()[1]["reasons"] == ["jvm-sourcepath-missing"]
    assert check(str(moved.resolve()))[0] == 0
    with zipfile.ZipFile(jar, "w") as archive:
        archive.writestr("data.txt", "two")
    assert check(str(moved))[1]["reasons"] == ["jvm-classpath-changed"]
    monkeypatch.setattr(method_reference, "_SOURCE", "changed driver")
    assert "jvm-driver-changed" in check(str(moved))[1]["reasons"]
    assert json.loads((bundle / "attempts.json").read_bytes()) == rows


def test_reference_rejects_untracked_path_inputs(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(method_reference, "_jdk", lambda: pytest.fail("unexpected JVM"))
    jar = Path("indirect.jar")
    with zipfile.ZipFile(jar, "w") as archive:
        archive.writestr(
            "META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nClass-Path: next.jar\r\n\r\n"
        )
    tree = Path("classes")
    tree.mkdir()
    (tree / "external").symlink_to(tmp_path, target_is_directory=True)
    for cp, reason in [
        ("absent", "jvm-classpath-missing"),
        ("classes", "jvm-classpath-invalid"),
        ("indirect.jar", "jvm-classpath-indirect"),
        (os.pathsep + "lib", "jvm-classpath-invalid"),
    ]:
        with pytest.raises(method_reference.Unavailable, match=reason):
            method_reference.capture("demo.Ref#price(I)I", [], [[["int", "2"]]], classpath=cp)


def test_evidence_rejects_an_attempt_from_another_revision(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    java = tmp_path / "Gate.java"
    case = {
        "origin": ["synthetic", "disabled"],
        "inputs": [["boolean", "false"], ["boolean", "false"]],
        "expected": ["return", "boolean", "false"],
    }

    def export(name: str, expression: str, **kwargs):
        java.write_text(
            "class Gate { static boolean canWrite(boolean enabled, boolean locked) { "
            f"return {expression}; }} }}"
        )
        attempts, _ = harvester.methods.verify_method(
            signature="Gate#canWrite(ZZ)Z",
            fixture_path=java,
            cfg=harvester._CFG,
            destination=tmp_path / name,
            cases=[case],
            generate=True,
            **kwargs,
        )
        return attempts

    old = export("before", "enabled && !locked")
    new = export("after", "enabled && locked")
    assert old[0]["state"] == new[0]["state"] == "match"
    assert old[0]["case_id"] == new[0]["case_id"]
    assert old[0]["policy"] == new[0]["policy"]
    assert old[0]["implementation"] != new[0]["implementation"]
    assert old[0]["run_key"] != new[0]["run_key"]
    folder = (tmp_path / "after").rename(tmp_path / "relocated")
    # A different translator build can produce different Python for the very same Java.
    translated = (folder / "translated.py").read_text() + "# other build\n"
    other = export(
        "other",
        "enabled && locked",
        translations={(java, hashlib.sha256(java.read_bytes()).hexdigest()): translated},
    )
    assert (tmp_path / "other/cases.json").read_bytes() == (folder / "cases.json").read_bytes()
    monkeypatch.setattr(method_reference, "_jdk", lambda: pytest.fail("unexpected JVM"))
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected execution"))
    assert _check(monkeypatch, capsys, folder, "Gate", str(java))[0] == 0

    path = folder / "attempts.json"
    for previous in (old, other):
        mixed = json.dumps([previous[0], *new[1:]])
        path.write_text(mixed)
        code, report = _check(monkeypatch, capsys, folder, "Gate", str(java))
        assert (code, report["state"], report["reasons"]) == (1, "stale", ["attempts-changed"])
        assert path.read_text() == mixed


def test_evidence_rejects_changed_domain_results(monkeypatch, capsys, tmp_path: Path) -> None:
    java = tmp_path / "Shift.java"
    java.write_text("class Shift { static int offset(int x) { return x + 1; } }")
    bundle = tmp_path / "bundle"
    rows, _ = harvester.methods.verify_method(
        signature="Shift#offset(I)I",
        fixture_path=java,
        cfg=harvester._CFG,
        destination=bundle,
        cases=[
            {
                "origin": ["synthetic", "constant expectation"],
                "domain": [["int", "0", "3"]],
                "expected": ["return", "int", "1"],
            }
        ],
    )
    assert rows[0]["states"] == {"match": 1, "divergent": 3}
    assert _check(monkeypatch, capsys, bundle, "Shift", str(java))[0] == 0
    for field in ("cases_id", "run_key", "observations_id", "states", "count", "counterexamples"):
        changed = {**rows[0], field: "0" * 64}
        (bundle / "attempts.json").write_text(json.dumps([changed]))
        assert _check(monkeypatch, capsys, bundle, "Shift", str(java))[1]["reasons"] == [
            "attempts-changed"
        ], field
    rows[0]["counterexamples"][0]["run_key"] = "0" * 64
    (bundle / "attempts.json").write_text(json.dumps(rows))
    assert _check(monkeypatch, capsys, bundle, "Shift", str(java))[0] == 1


def test_evidence_requires_unchanged_replay_policy_and_case_records(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    java = tmp_path / "Ref.java"
    java.write_text(_REF)
    _, bundle, rows, _ = _generate(monkeypatch, capsys, tmp_path, "Ref", "mix", str(java))
    monkeypatch.setattr(method_reference, "_jdk", lambda: pytest.fail("unexpected JVM"))
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected worker"))

    def reasons():
        code, report = _check(monkeypatch, capsys, bundle, "Ref", str(java))
        assert code == 1 and report["state"] == "stale"
        return report["reasons"]

    script = bundle / "replay.py"
    original = script.read_bytes()
    script.write_text("raise RuntimeError('never import the bundle')\n")
    assert reasons() == ["replay-changed"]
    script.unlink()
    assert reasons() == ["replay-changed"]
    script.write_bytes(original)
    with monkeypatch.context() as changed:
        changed.setattr(method_replay, "COMPARATOR", "different")
        assert reasons() == ["policy-changed"]
    attempts = bundle / "attempts.json"
    attempts.write_text(json.dumps(rows[:-1]))
    assert reasons() == ["attempts-changed"]
    attempts.write_text(json.dumps([None] * len(rows)))
    assert reasons() == ["attempts-changed"]
    for component in ("signature_id", "input_id", "expected_id", "observed_id", "case_id"):
        attempts.write_text(json.dumps([{**rows[0], component: "0" * 64}, *rows[1:]]))
        assert reasons() == ["attempts-changed"]
    attempts.write_text("[")
    assert reasons() == ["attempts-changed"]
    for field in (
        "attempt_id",
        "attempt_digest",
        "implementation",
        "run_key",
        "state",
        "limits",
        "python_outcome",
    ):
        incomplete = dict(rows[0])
        del incomplete[field]
        attempts.write_text(json.dumps([incomplete, *rows[1:]]))
        assert reasons() == ["attempts-changed"], field
    attempts.write_text(json.dumps([{**rows[0], "state": "match"}, *rows[1:]]))
    assert rows[0]["state"] == "untested" and reasons() == ["attempts-changed"]
    attempts.write_text(json.dumps(rows, sort_keys=True))
    assert _check(monkeypatch, capsys, bundle, "Ref", str(java))[0] == 0
    cases = bundle / "cases.json"
    record = json.loads(cases.read_bytes())
    record["cases"][0]["expected"] = ["return", "int", "1"]
    cases.write_text(json.dumps(record))
    assert reasons() == ["attempts-changed"]
    attempts.unlink()
    assert reasons() == ["attempts-changed"]


def test_source_edit_during_reference_capture_prevents_export(tmp_path: Path, monkeypatch) -> None:
    java = tmp_path / "Ref.java"
    java.write_text(_REF)

    def capture(signature, sources, inputs, **kwargs):
        java.write_text(_REF + "\n")
        return {"kind": "jvm"}, [["return", "int", "0"]] * len(inputs)

    monkeypatch.setattr(method_reference, "capture", capture)
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected worker"))
    with pytest.raises(ValueError, match="java-changed-during-verification:Ref.java"):
        harvester.methods.verify_method(
            signature="demo.Ref#mix(III)I",
            fixture_path=java,
            cfg=harvester._CFG,
            destination=tmp_path / "bundle",
            generate=True,
            jvm={},
        )
    assert not (tmp_path / "bundle").exists()


@pytest.mark.parametrize(
    "imports,thrown,expected,overrides,python_class,state",
    [
        (
            "",
            "IllegalArgumentException",
            "vendor.IllegalArgumentException",
            {},
            "ValueError",
            "blocked",
        ),
        (
            "",
            "IllegalArgumentException",
            "java.lang.IllegalArgumentException",
            {"IllegalArgumentException": "RuntimeError"},
            "RuntimeError",
            "match",
        ),
        (
            "",
            "IllegalArgumentException",
            "java.lang.IllegalArgumentException",
            {"java.lang.IllegalArgumentException": "LookupError"},
            "LookupError",
            "match",
        ),
        (
            "import vendor.IllegalArgumentException;",
            "IllegalArgumentException",
            "vendor.IllegalArgumentException",
            {"vendor.IllegalArgumentException": "KeyError"},
            "KeyError",
            "match",
        ),
        (
            "",
            "java.lang.IllegalArgumentException",
            "java.lang.IllegalArgumentException",
            {},
            "ValueError",
            "match",
        ),
        (
            "",
            "IllegalArgumentException",
            "java.lang.IllegalStateException",
            {},
            "ValueError",
            "divergent",
        ),
        (
            "",
            "IllegalArgumentException",
            "demo.CustomFailure",
            {"demo.CustomFailure": "object"},
            "ValueError",
            "blocked",
        ),
        (
            "",
            "IllegalArgumentException",
            "demo.CustomFailure",
            {"demo.CustomFailure": "unavailable.Error"},
            "ValueError",
            "blocked",
        ),
    ],
)
def test_effective_exception_mapping_and_actual_result_ids(
    tmp_path: Path,
    imports,
    thrown,
    expected,
    overrides,
    python_class,
    state,
) -> None:
    java = tmp_path / "Price.java"
    java.write_text(
        f"package demo; {imports} class Price {{ "
        f'static int price(int n) {{ throw new {thrown}("price"); }} }}'
    )
    cfg = harvester._CFG.model_copy(deep=True)
    cfg.exception_map.update(overrides)
    case = {
        "origin": ["synthetic", "exception policy"],
        "inputs": [["int", "-1"]],
        "expected": ["throw", expected],
    }
    bundle = tmp_path / "price"
    signature = "demo.Price#price(I)I"
    rows, record = harvester.methods.verify_method(
        signature=signature, fixture_path=java, cfg=cfg, cases=[case], destination=bundle
    )
    (row,) = rows
    assert row["state"] == state, row
    if state == "blocked":
        assert row["reason"] == f"exception-unmapped:{expected}"
    if state == "match":
        assert dict(record["exceptions"])[expected] == python_class
        assert row["observed"] != row["expected"]
        assert _run_replay(bundle).returncode == 0
    assert row["python_outcome"] == ["throw", "builtins." + python_class]
    H = method_replay.fingerprint
    assert row["signature_id"] == H("signature", signature)
    assert row["input_id"] == H("inputs", case["inputs"])
    assert row["expected_id"] == H("outcome", case["expected"])
    assert row["observed_id"] == H("outcome", row["python_outcome"])
    assert row["case_id"] == H("case", [row["signature_id"], row["input_id"], row["expected_id"]])
    assert row["run_key"] == H("run", [row["case_id"], row["implementation"], row["policy"]])
    assert row["observed_id"] != row["expected_id"]
    assert method_replay.replay(bundle)[0]["policy"] == row["policy"]
    check = harvester.methods.check_evidence
    assert check(bundle, target_class="Price", fixture_path=java, cfg=cfg)["state"] == "current"
    cfg.exception_map["java.io.IOException"] = "RuntimeError"
    stale = check(bundle, target_class="Price", fixture_path=java, cfg=cfg)
    assert stale["state"] == "stale" and "policy-changed" in stale["reasons"]


@pytest.mark.parametrize(
    "method,signature,inputs",
    [
        ("length", "(Ljava/lang/String;)I", [["null", None]]),
        ("lookup", "([II)I", [["null", None], ["int", "-1"]]),
    ],
)
def test_null_read_uses_mapped_exception_in_standalone_replay(
    tmp_path: Path, method: str, signature: str, inputs: list[list[str | None]]
) -> None:
    cfg = harvester._CFG.model_copy(deep=True)
    cfg.exception_map.update(
        {"NullPointerException": "LookupError", "java.lang.NullPointerException": "RuntimeError"}
    )
    bundle = tmp_path / method
    rows, _ = harvester.methods.verify_method(
        signature=f"Probe#{method}{signature}",
        fixture_path=harvester._EQUIVALENCE_FIXTURES.parent / "java/Probe.java",
        cfg=cfg,
        cases=[
            {
                "origin": ["synthetic", "JVM null receiver"],
                "inputs": inputs,
                "expected": ["throw", "java.lang.NullPointerException"],
            }
        ],
        destination=bundle,
    )
    assert rows[0]["state"] == "match", rows
    assert rows[0]["python_outcome"] == ["throw", "builtins.RuntimeError"]
    assert _run_replay(bundle).returncode == 0


def test_bad_map_result_is_a_replayable_divergence(monkeypatch, tmp_path: Path) -> None:
    cases = [{"inputs": [_COUNTS], "expected": ["return", *_COUNTS]}]
    java, reviewed = _bag(tmp_path, "same", "(Ljava/util/Map;)Ljava/util/Map;", cases)
    code, bundle, rows = _verify(monkeypatch, tmp_path, "Bag", "same", reviewed, str(java))
    assert code == 0 and rows[0]["state"] == "match"
    target = bundle / "translated.py"
    target.write_text(target.read_text().replace("return counts\n", "return [None]\n"))
    (changed,) = method_replay.replay(bundle)
    assert (changed["state"], changed["reason"]) == ("divergent", "result-not-Map")
    assert changed["python_outcome"] == ["value", ["list", [None]]]
    assert changed["observed_id"] != rows[0]["observed_id"]
    assert changed["case_id"] == rows[0]["case_id"]
    assert changed["run_key"] != rows[0]["run_key"]
    failed = _run_replay(bundle)
    assert failed.returncode == 1 and "result-not-Map" in failed.stdout


@pytest.mark.parametrize(
    "value,kind",
    [
        (["list", [None]], "Map"),
        (["map", [[None]]], "Map"),
        (["map", [[None, ["list", []]]]], "Map"),
        (["list", [["integer", str(2**63)]]], "List"),
        (["list", [["boolean", "maybe"]]], "Set"),
        (["list", [["boolean", "maybe"]]], "List"),
        (["integer", "xyz"], "int"),
        (["string", "xxxx"], "char"),
        (["string", "0"], "String"),
    ],
)
def test_invalid_python_result_cannot_conform(value, kind) -> None:
    assert not method_replay._conforms(value, kind)


def test_verify_and_check_share_the_selected_exception_config(monkeypatch, capsys, tmp_path: Path):
    java = tmp_path / "Price.java"
    java.write_text(
        "package demo; class Price { static int price(int n) { "
        'throw new IllegalArgumentException("price"); } }'
    )
    config = tmp_path / "project.toml"
    config.write_text('[exception_map]\nIllegalArgumentException = "RuntimeError"\n')
    cases = tmp_path / "case.json"
    cases.write_text(
        json.dumps(
            {
                "signature": "demo.Price#price(I)I",
                "java_sha256": hashlib.sha256(java.read_bytes()).hexdigest(),
                "cases": [
                    {
                        "origin": ["synthetic", "negative price"],
                        "inputs": [["int", "-1"]],
                        "expected": ["throw", "java.lang.IllegalArgumentException"],
                    }
                ],
            }
        )
    )
    bundle = tmp_path / "bundle"
    args = ["harvest_equivalence_tests.py", "--target-class", "Price", "--java-fixture", str(java)]
    monkeypatch.setattr(
        sys,
        "argv",
        [
            *args,
            "--verify-method",
            "price",
            "--cases",
            str(cases),
            "--config",
            str(config),
            "--export",
            str(bundle),
        ],
    )
    assert harvester.main() == 0
    assert json.loads(capsys.readouterr().out)[0]["observed"] == ["throw", "builtins.RuntimeError"]
    assert _run_replay(bundle).returncode == 0
    monkeypatch.setattr(
        sys, "argv", [*args, "--check-evidence", str(bundle), "--config", str(config)]
    )
    assert harvester.main() == 0
    assert json.loads(capsys.readouterr().out)["state"] == "current"
    config.write_text('[exception_map]\nIllegalArgumentException = "ValueError"\n')
    assert harvester.main() == 1
    assert "policy-changed" in json.loads(capsys.readouterr().out)["reasons"]
    python = tmp_path / "config.py"
    python.write_text("raise AssertionError('must not be imported')\n")
    monkeypatch.setattr(
        sys, "argv", [*args, "--check-evidence", str(bundle), "--config", str(python)]
    )
    with pytest.raises(SystemExit) as error:
        harvester.main()
    assert error.value.code == 2 and "TOML or YAML" in capsys.readouterr().err


def test_harvest_static_interface_methods_and_select_declarator_arrays(tmp_path: Path) -> None:
    fixture = tmp_path / "Picker.java"
    fixture.write_text("""
        interface Picker {
            static int one(int x) { return x; }
            static int many(int x[])[] { return x; }
        }
    """)
    source = _write_java(
        tmp_path,
        """
        class PickerTest {
            public void testOne() { assertEquals(3, Picker.one(3)); }
        }
    """,
    )
    result = harvester.harvest_file(source, target_class="Picker", java_fixture=str(fixture))
    assert result.harvested_count == 1
    parsed = harvester._parse_file_checked(fixture)
    assert (
        harvester._method_signature(parsed, target_class="Picker", selector="many(int[])")
        == "Picker#many([I)[I"
    )
    with pytest.raises(ValueError, match="not found"):
        harvester._method_signature(parsed, target_class="Picker", selector="many(int)")
    fixture.write_text("class Picker { static int one(int x) { return x } }")
    with pytest.raises(ValueError, match="parse errors"):
        harvester._parse_file_checked(fixture)
