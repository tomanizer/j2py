"""Skeleton translator tests — miscellaneous skeleton behaviour."""

from tests.translate.skeleton.helpers import (
    assert_valid_python,
    translate_source,
    translate_source_with_diagnostics,
)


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
