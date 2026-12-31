"""Skeleton translator tests — miscellaneous skeleton behaviour."""

import ast
import subprocess
import sys
import warnings
from types import ModuleType

import pytest

from tests.translate.skeleton.helpers import (
    FIXTURES,
    assert_module_executes,
    assert_valid_python,
    translate_source,
    translate_source_with_diagnostics,
)


def test_importing_enum_tests_preserves_import_state() -> None:
    # Collection may have already loaded the corpus presets in the pytest process.
    probe = """
import sys
path = sys.path.copy()
import tests.translate.skeleton.test_fields_enums
assert sys.path == path, sys.path
assert "j2py_runtime" not in sys.modules
"""
    subprocess.run([sys.executable, "-B", "-c", probe], cwd=FIXTURES.parents[1], check=True)


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_module_execution_restores_runtime_alias(
    monkeypatch: pytest.MonkeyPatch, existing: bool, fails: bool
) -> None:
    previous = ModuleType("previous_runtime")
    monkeypatch.setitem(sys.modules, "j2py_runtime", previous)
    if not existing:
        del sys.modules["j2py_runtime"]
    original_path = sys.path.copy()

    source = "from j2py_runtime import _j2py_idiv\n"
    if fails:
        with pytest.raises(ZeroDivisionError):
            assert_module_executes(source + "_j2py_idiv(5, 0)")
    else:
        namespace = assert_module_executes(source + "result = _j2py_idiv(-5, 2)")
        assert namespace["result"] == -2

    if existing:
        assert sys.modules["j2py_runtime"] is previous
    else:
        assert "j2py_runtime" not in sys.modules
    assert sys.path == original_path


def test_receiverless_method_call_escapes_python_builtin_name() -> None:
    python_source, coverage = translate_source(
        """
        public class BuiltinHelper {
            public String list() {
                return "external";
            }
        }

        public class BuiltinName {
            public String list() {
                return "value";
            }

            public String assertThat(String value) {
                return value;
            }

            public String call() {
                return list();
            }

            public String callHelper(String value) {
                return assertThat(value);
            }

            public String callGlobal(String value) {
                return when(value);
            }

            public String callExternal(BuiltinHelper helper) {
                return helper.list();
            }

            public String callUndeclared(ExternalHelper helper) {
                return helper.list();
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def list_(self) -> str:" in python_source
    assert "return self.list_()" in python_source
    assert "return list()" not in python_source
    assert "return self.assert_that(value)" in python_source
    assert "return when(value)" in python_source
    assert "return self.when(value)" not in python_source
    assert "return helper.list_()" in python_source
    assert "def call_undeclared(self, helper: ExternalHelper) -> str:" in python_source
    assert "return helper.list()" in python_source
    assert_valid_python(python_source)


def test_non_empty_collection_constructor_translates_to_copy() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.ArrayList;
        import java.util.HashMap;
        import java.util.HashSet;
        import java.util.List;
        import java.util.Map;
        import java.util.Set;

        public class Copy {
            public List<String> copy(List<String> people) {
                List<String> copied = new ArrayList<>(people);
                return copied;
            }

            public Map<String, String> copyMap(Map<String, String> source) {
                return new HashMap<>(source);
            }

            public Set<String> copySet(Set<String> source) {
                return new HashSet<>(source);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "copied = list(people)" in python_source
    assert "return dict(source)" in python_source
    assert "return set(source)" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_collection_allocation_hint_constructors_lower_to_empty_collections() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.ArrayList;
        import java.util.HashMap;
        import java.util.HashSet;
        import java.util.LinkedHashMap;
        import java.util.List;
        import java.util.Map;
        import java.util.Set;

        public class AllocationHints {
            private boolean accessOrder;

            public List<String> listWithCapacity(int expectedSize) {
                return new ArrayList<>(expectedSize);
            }

            public Map<String, String> mapWithCapacity(int expectedSize) {
                return new HashMap<>(expectedSize);
            }

            public Set<String> setWithCapacity(int expectedSize) {
                return new HashSet<>(expectedSize, 0.75f);
            }

            public Map<String, String> linkedWithAccessOrder(int tableSize) {
                return new LinkedHashMap<>(tableSize, 1.0f, accessOrder);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return []" in result.source
    assert "return {}" in result.source
    assert "return set()" in result.source
    assert "__j2py_todo__" not in result.source
    assert {warning.category for warning in result.diagnostics.warnings} >= {
        "collection_constructor_allocation_hint",
        "collection_constructor_order_hint",
    }
    assert "LinkedHashMap access-order constructor lowered to dict; verify iteration order" in {
        warning.reason for warning in result.diagnostics.warnings
    }
    assert_valid_python(result.source)


def test_collection_allocation_hint_expressions_are_not_copy_constructors() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.ArrayList;
        import java.util.HashMap;
        import java.util.HashSet;
        import java.util.LinkedHashMap;
        import java.util.List;
        import java.util.Map;
        import java.util.Set;

        public class AllocationHintExpressions {
            public List<String> listWithCapacityExpression(int expectedSize) {
                return new ArrayList<>(expectedSize + 1);
            }

            public List<String> listWithMultipliedCapacityExpression(int expectedSize) {
                return new ArrayList<>(expectedSize * 2);
            }

            public Map<String, String> mapWithParenthesizedCapacityExpression(int tableSize) {
                return new HashMap<>((tableSize + 1));
            }

            public Set<String> setWithCapacityExpression(int expectedSize) {
                return new HashSet<>(expectedSize + 1, 0.75f);
            }

            public Map<String, String> linkedWithFalseAccessOrder(int tableSize) {
                return new LinkedHashMap<>(tableSize, 0.75f, (false));
            }

            public Map<String, String> linkedWithTrueAccessOrder(int tableSize) {
                return new LinkedHashMap<>(tableSize, 0.75f, true);
            }

            public List<String> copyList(List<String> source) {
                return new ArrayList<>(source);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return []" in result.source
    assert "return {}" in result.source
    assert "return set()" in result.source
    assert "return list(expected_size + 1)" not in result.source
    assert "return list(expected_size * 2)" not in result.source
    assert "return dict(table_size + 1)" not in result.source
    assert "return set(expected_size + 1)" not in result.source
    assert "return list(source)" in result.source
    assert "__j2py_todo__" not in result.source

    order_warnings = [
        warning
        for warning in result.diagnostics.warnings
        if warning.category == "collection_constructor_order_hint"
    ]
    assert len(order_warnings) == 1
    assert order_warnings[0].text == "true"
    assert_valid_python(result.source)


@pytest.mark.parametrize(
    "comment",
    [
        r"The whitespace pattern [ \t\n\x0B\f\r]+ or \s+ is one match.",
        r"Reads C:\new\table\u0041 and \N{BULLET}.",
        'Accepts """ and """" as text.',
        r"Ends with a backslash \\"[:-1],
        'Returns the word "none"',
        '"Quoted" first word',
        r'A backslash before quotes \"""',
    ],
)
@pytest.mark.parametrize("lines", [1, 2])
def test_docstring_keeps_the_text_of_the_javadoc(comment: str, lines: int) -> None:
    text = "\n * ".join([comment] * lines)
    source = translate_source_with_diagnostics(
        f"/** {text} */\nclass Probe {{\n/** {text} */\nvoid run() {{ }}\n}}"
    ).source
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        module = ast.parse(source)
    probe = module.body[-1]
    assert isinstance(probe, ast.ClassDef)
    run = next(node for node in probe.body if isinstance(node, ast.FunctionDef))
    assert ast.get_docstring(probe) == "\n".join([comment] * lines)
    assert ast.get_docstring(run) == "\n".join([comment] * lines)
