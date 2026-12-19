"""Tests for the literal-oracle equivalence harvester."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.harvest import harvest_equivalence_tests as harvester
from tools.harvest import method_replay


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
        "params": ["int"],
        "returns": "int",
        "inputs": [[value] for value in inputs],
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


def test_child_isolation_and_refused_operations(monkeypatch) -> None:
    monkeypatch.setenv("PILOT_SECRET", "never copy")

    def run(body: str, *inputs: str) -> list[list[str]]:
        limits, rows = method_replay._execute(_HOSTILE_RUNTIME, _job(body, list(inputs)))
        assert {"CPU", "FSIZE", "CORE"} <= set(limits) or sys.platform == "win32"
        return rows

    assert run("return read(x)", "1") == [["return", "int", "5"]]
    assert run("return touch(x)", "1", "2") == [["refused", "denied:open"]] * 2
    assert run("return dial(x)", "1")[0][1].startswith("denied:socket.")
    assert run("return spawn(x)", "1") == [["refused", "denied:os.system"]]
    # A refusal is reported even when translated code catches the exception.
    assert run("return swallow(x)", "1") == [["refused", "denied:os.remove"]]
    assert run("return [x][5]", "1") == [["throw", "builtins.IndexError"]]
    # Translated code sees only the slice, the named helpers and the allowed builtins.
    assert run("return run", "1") == run("return open", "1") == [["throw", "builtins.NameError"]]
    if sys.platform == "linux":
        assert run("return grow(x)", str(2**31 - 1), "8") == [
            ["refused", "limit:MemoryError"],
            ["return", "int", "8"],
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
    assert outcome("return 2**31")["reason"] == "result-type:int"
    assert outcome("return True")["reason"] == "result-type:bool"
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


@pytest.mark.parametrize(
    "method,reason",
    [("toBoolean", "ambiguous-overload"), ("negate", "unsupported-type:Boolean")],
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
    assert refused({"cases": [{**case, "expected": ["throw", "java.lang.Error"]}]})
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


def test_cross_class_dependency_is_named_then_resolved(monkeypatch, tmp_path: Path) -> None:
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

    code, resolved = verify("resolved", "--dependency", str(limits))
    assert code == 0 and [row["state"] for row in resolved] == ["match", "match"]
    assert resolved[0]["implementation"] != missing[0]["implementation"]
    bundle = tmp_path / "resolved"
    assert _run_replay(bundle).returncode == 0

    # The dependency is part of the implementation identity and of the comparison.
    dependency = bundle / "dependencies" / "Limits.py"
    assert "MAX: int = 10" in dependency.read_text()
    dependency.write_text(dependency.read_text().replace("MAX: int = 10", "MAX: int = 11"))
    changed = method_replay.replay(bundle)
    assert changed[1]["state"] == "divergent" and changed[1]["observed"][-1] == "26"
    assert changed[1]["implementation"] != resolved[1]["implementation"]
    assert changed[1]["case_id"] == resolved[1]["case_id"]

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
        ("def m(a):\n        return a", "not-static"),
        ("@staticmethod\n    @overloaded\n    def m(a):\n        return a", "not-static"),
        (
            "@staticmethod\n    def m(a):\n        return a\n    @staticmethod\n    def m(a, b):\n"
            "        return a",
            "ambiguous-overload",
        ),
        ("@staticmethod\n    def other(a):\n        return a", "method-not-found"),
        ("@staticmethod\n    def m(a):\n        return C.LIMIT", "dependency:C.LIMIT"),
        ("@staticmethod\n    def m(a):\n        return C().x", "dependency:C"),
        ("@staticmethod\n    def m(a):\n        return Other.f(a)", "dependency:pkg.Other"),
        ("@staticmethod\n    def m(a):\n        import os\n        return os.sep", "dependency:os"),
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
            "dependency:C.h",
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
