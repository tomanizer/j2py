"""Skeleton translator tests — overload translation."""

import itertools
from pathlib import Path

import pytest

from j2py.validate.checks import validate_source
from tests.translate.skeleton.helpers import (
    assert_module_executes,
    assert_valid_python,
    translate_source,
    translate_source_with_diagnostics,
)


def test_type_dispatch_overloads_emit_value_dispatcher() -> None:
    python_source, coverage = translate_source(
        """
        public class Over {
            public int get(int value) { return value; }
            public int get(String value) { return 1; }
        }
        """,
    )

    assert coverage == 1.0
    assert "from typing import overload" in python_source
    assert "from j2py_runtime import overloaded" not in python_source
    assert python_source.count("    @overload") == 2
    assert "def get(self, value: int) -> int:" in python_source
    assert "def get(self, value: str) -> int:" in python_source
    assert "def get(self, *args: object) -> int:" in python_source
    assert "if len(args) == 1 and isinstance(args[0], str):" in python_source
    assert (
        "if len(args) == 1 and isinstance(args[0], int) and not isinstance(args[0], bool):"
    ) in python_source
    assert "NotImplementedError" not in python_source
    assert_valid_python(python_source)


def test_value_dispatch_widens_int_arguments_to_float_overload() -> None:
    python_source, coverage = translate_source(
        """
        public class NumericDispatch {
            public String pick(double value) { return "float"; }
            public String pick(String value) { return "str"; }
            public String run() { return pick(1); }
        }
        """,
    )

    assert coverage == 1.0
    assert "isinstance(args[0], (int, float)) and not isinstance(args[0], bool)" in python_source
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<translated>", "exec"), namespace)
    assert namespace["NumericDispatch"]().run() == "float"  # type: ignore[index,operator]


def test_value_dispatch_routes_null_to_reference_overload() -> None:
    python_source, coverage = translate_source(
        """
        public class NullableDispatch {
            public String pick(int value) { return "int"; }
            public String pick(String value) { return value; }
        }
        """,
    )

    assert coverage == 1.0
    assert "if len(args) == 1 and args[0] is None:" in python_source
    assert "if len(args) == 1 and isinstance(args[0], str):" in python_source
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<translated>", "exec"), namespace)
    assert namespace["NullableDispatch"]().pick(None) is None  # type: ignore[index,operator]


def test_static_value_dispatch_widens_int_arguments_to_float_overload() -> None:
    python_source, coverage = translate_source(
        """
        public class NumericDispatch {
            public static String pick(double value) { return "float"; }
            public static String pick(String value) { return "str"; }
            public static String run() { return pick(1); }
        }
        """,
    )

    assert coverage == 1.0
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<translated>", "exec"), namespace)
    assert namespace["NumericDispatch"].run() == "float"  # type: ignore[index,union-attr]


def test_value_dispatch_prefers_int_over_float_for_integer_arguments() -> None:
    python_source, coverage = translate_source(
        """
        public class NumericDispatch {
            public String pick(int value) { return "int"; }
            public String pick(double value) { return "float"; }
            public String run() { return pick(1); }
        }
        """,
    )

    assert coverage == 1.0
    assert python_source.index("isinstance(args[0], int)") < python_source.index(
        "isinstance(args[0], (int, float))",
    )
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<translated>", "exec"), namespace)
    assert namespace["NumericDispatch"]().run() == "int"  # type: ignore[index,operator]


def test_static_overloads_emit_value_dispatcher_with_staticmethod_wrapping() -> None:
    python_source, coverage = translate_source(
        """
        public class ObjectNames {
            public static String getInstance(Object name) {
                return getInstance("fallback");
            }

            public static String getInstance(String objectName) {
                return objectName;
            }

            public static String getInstance(String domainName, String key, String value) {
                return domainName + key + value;
            }

            public static String getInstance(
                    String domainName, Hashtable<String, String> properties) {
                return domainName;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "from typing import overload" in python_source
    assert "from j2py_runtime import overloaded" not in python_source
    assert python_source.count("@staticmethod\n    @overload") == 4
    assert "def get_instance(name: object) -> str:" in python_source
    assert "def get_instance(object_name: str) -> str:" in python_source
    assert (
        "def get_instance(domain_name: str, properties: dict[str, str]) -> str:"
    ) in python_source
    assert "def get_instance(*args: object) -> str:" in python_source
    assert "if len(args) == 1 and isinstance(args[0], str):" in python_source
    assert (
        "if len(args) == 2 and isinstance(args[0], str) and isinstance(args[1], dict):"
    ) in python_source
    assert 'return ObjectNames.get_instance("fallback")' in python_source
    assert "NotImplementedError" not in python_source
    assert_module_executes(python_source)


def test_object_name_static_overloads_emit_typing_dispatcher() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Hashtable;
        import javax.management.MalformedObjectNameException;
        import javax.management.ObjectName;

        public class ObjectNameManagerProbe {
            public static ObjectName getInstance(Object name) throws MalformedObjectNameException {
                if (name instanceof ObjectName objectName) {
                    return objectName;
                }
                if (name instanceof String text) {
                    return getInstance(text);
                }
                throw new MalformedObjectNameException();
            }

            public static ObjectName getInstance(String objectName)
                    throws MalformedObjectNameException {
                return ObjectName.getInstance(objectName);
            }

            public static ObjectName getInstance(String domainName, String key, String value)
                    throws MalformedObjectNameException {
                return ObjectName.getInstance(domainName, key, value);
            }

            public static ObjectName getInstance(
                    String domainName, Hashtable<String, String> properties)
                    throws MalformedObjectNameException {
                return ObjectName.getInstance(domainName, properties);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from j2py_runtime import ObjectName" in result.source
    assert "from j2py_runtime import MalformedObjectNameException" in result.source
    assert "from typing import TYPE_CHECKING, overload" in result.source
    assert "from j2py_runtime import overloaded" not in result.source
    assert "from javax." not in result.source
    assert result.source.count("    @staticmethod\n    @overload") == 4
    assert "def get_instance(*args: object) -> ObjectName:" in result.source
    assert "if len(args) == 1 and isinstance(args[0], str):" in result.source
    assert "if len(args) == 1:" in result.source
    assert (
        "if len(args) == 2 and isinstance(args[0], str) and isinstance(args[1], dict):"
    ) in result.source
    assert (
        "if len(args) == 3 and isinstance(args[0], str) "
        "and isinstance(args[1], str) and isinstance(args[2], str):"
    ) in result.source
    assert "return ObjectNameManagerProbe.get_instance(text)" in result.source
    assert "return ObjectName.get_instance(object_name)" in result.source
    assert "NotImplementedError" not in result.source
    assert_valid_python(result.source)


def test_generic_bounded_return_typevars_are_preserved_for_overload_groups() -> None:
    result = translate_source_with_diagnostics(
        """
        public class GenericOverloads {
            public static <A extends Appendable & Closeable, T> A join(A out, Iterable<T> values) {
                return out;
            }

            public static <A extends Appendable & Closeable, T> A join(A out, T value) {
                return out;
            }

            public static <B extends Closeable, T> B collect(B target, Iterable<T> values) {
                return target;
            }

            public static <B extends Closeable, T> B collect(B target, T value) {
                return target;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import Iterable, Protocol, TypeVar, overload" in result.source
    assert "class Appendable(Protocol):" in result.source
    assert "class Closeable(Protocol):" in result.source
    assert 'A = TypeVar("A", bound=Appendable)' in result.source
    assert 'B = TypeVar("B", bound=Closeable)' in result.source
    assert 'T = TypeVar("T")' in result.source
    assert "def join(out: A, values: Iterable[T]) -> A: ..." in result.source
    assert "def join(out: A, value: T) -> A: ..." in result.source
    assert "def join(*args: object) -> object:" in result.source
    assert "def collect(target: B, values: Iterable[T]) -> B: ..." in result.source
    assert "def collect(target: B, value: T) -> B: ..." in result.source
    assert "def collect(*args: object) -> object:" in result.source
    assert "overloaded method join requires manual dispatch" not in {
        item.reason for item in result.diagnostics.unhandled
    }
    assert "overloaded method collect requires manual dispatch" not in {
        item.reason for item in result.diagnostics.unhandled
    }
    validation = validate_source(result.source, Path("GenericOverloads.py"))
    assert validation.ok, validation.ruff_errors + validation.mypy_errors


def test_static_erasure_collisions_keep_ambiguous_public_fallback() -> None:
    result = translate_source_with_diagnostics(
        """
        public class StaticOver {
            public static int width(int value) { return value; }
            public static int width(long value) { return 1; }
        }
        """,
    )

    python_source = result.source
    assert result.coverage == 1.0
    assert "@overload" in python_source
    assert "@overloaded" not in python_source
    assert "def width(*args: object) -> object:" in python_source
    assert "j2py warning: overloaded method width has source-proven body helpers" in python_source
    assert 'raise TypeError("width overload dispatch is ambiguous")' in python_source
    assert not result.diagnostics.unhandled
    reasons = {item.reason for item in result.diagnostics.warnings}
    assert any(
        reason.startswith("overloaded method width requires manual dispatch")
        and "erased=(int)|(int)" in reason
        and "java_shapes=(numeric:int->int)|(numeric:long->int)" in reason
        and "Java numeric widths erase to one Python runtime int" in reason
        for reason in reasons
    )
    assert {item.category for item in result.diagnostics.warnings} == {
        "unsafe_numeric_width_boundary"
    }
    assert all(item.facts["method"] == "width" for item in result.diagnostics.warnings)
    assert_valid_python(python_source)


def test_declared_numeric_width_call_sites_use_body_backed_overload_helpers() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public static int pick(int value) { return value; }
            public static int pick(long value) { return 1; }

            public static int runLong() {
                long value = 1L;
                return pick(value);
            }

            public static int runInt() {
                int value = 1;
                return pick(value);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "def _j2py_overload_pick_1(value: int) -> int:" in result.source
    assert "def _j2py_overload_pick_2(value: int) -> int:" in result.source
    assert "return Widths._j2py_overload_pick_2(value)" in result.source
    assert "return Widths._j2py_overload_pick_1(value)" in result.source
    assert "j2py warning: overloaded method pick has source-proven body helpers" in result.source
    assert 'raise TypeError("pick overload dispatch is ambiguous")' in result.source
    assert {item.category for item in result.diagnostics.warnings} == {
        "unsafe_numeric_width_boundary"
    }
    assert_valid_python(result.source)


def test_contiguous_set_numeric_width_factories_keep_helpers_and_warn() -> None:
    result = translate_source_with_diagnostics(
        """
        class Range {
            static Range closed(int lower, int upper) { return null; }
            static Range closedOpen(int lower, int upper) { return null; }
        }

        class DiscreteDomain {
            static DiscreteDomain integers() { return null; }
            static DiscreteDomain longs() { return null; }
        }

        public class ContiguousSetFactory {
            public static Object create(Range range, DiscreteDomain domain) {
                return range;
            }

            public static Object closed(int lower, int upper) {
                return create(Range.closed(lower, upper), DiscreteDomain.integers());
            }

            public static Object closed(long lower, long upper) {
                return create(Range.closed(lower, upper), DiscreteDomain.longs());
            }

            public static Object closedOpen(int lower, int upper) {
                return create(Range.closedOpen(lower, upper), DiscreteDomain.integers());
            }

            public static Object closedOpen(long lower, long upper) {
                return create(Range.closedOpen(lower, upper), DiscreteDomain.longs());
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "def _j2py_overload_closed_1(lower: int, upper: int) -> object:" in result.source
    assert "def _j2py_overload_closed_2(lower: int, upper: int) -> object:" in result.source
    assert ("def _j2py_overload_closed_open_1(lower: int, upper: int) -> object:") in result.source
    assert ("def _j2py_overload_closed_open_2(lower: int, upper: int) -> object:") in result.source
    assert "j2py warning: overloaded method closed has source-proven body helpers" in result.source
    assert (
        "j2py warning: overloaded method closed_open has source-proven body helpers"
    ) in result.source
    assert 'raise TypeError("closed overload dispatch is ambiguous")' in result.source
    assert 'raise TypeError("closed_open overload dispatch is ambiguous")' in result.source
    width_warnings = [
        item
        for item in result.diagnostics.warnings
        if item.category == "unsafe_numeric_width_boundary"
    ]
    assert [item.facts["method"] for item in width_warnings] == [
        "closed",
        "closed",
        "closed_open",
        "closed_open",
    ]
    assert_valid_python(result.source)


def test_declared_instance_numeric_width_call_site_uses_self_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public int pick(int value) { return value; }
            public int pick(long value) { return 1; }

            public int runLong() {
                long value = 1L;
                return pick(value);
            }
        }
        """,
    )

    assert "return self._j2py_overload_pick_2(value)" in result.source
    assert_valid_python(result.source)


def test_declared_instance_numeric_width_receiver_call_uses_receiver_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public int pick(int value) { return value; }
            public int pick(long value) { return 1; }

            public int runLong() {
                long value = 1L;
                return this.pick(value);
            }
        }
        """,
    )

    assert "return self._j2py_overload_pick_2(value)" in result.source
    assert_valid_python(result.source)


def test_declared_instance_numeric_width_same_class_receiver_uses_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public int pick(int value) { return value; }
            public int pick(long value) { return 1; }

            public int runOn(Widths other) {
                long value = 1L;
                return other.pick(value);
            }
        }
        """,
    )

    assert "return other._j2py_overload_pick_2(value)" in result.source
    assert_valid_python(result.source)


def test_declared_instance_numeric_width_other_receiver_stays_normal_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Other {
            public int pick(long value) { return 2; }
        }

        public class Widths {
            public int pick(int value) { return value; }
            public int pick(long value) { return 1; }

            public int runOn(Other other) {
                long value = 1L;
                return other.pick(value);
            }
        }
        """,
    )

    assert "return other.pick(value)" in result.source
    assert "return other._j2py_overload_pick_2(value)" not in result.source
    assert_valid_python(result.source)


def test_casted_numeric_width_call_site_uses_cast_shape_only_for_expression() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public static int pick(int value) { return value; }
            public static int pick(long value) { return 1; }

            public static int runCast(int value) {
                return pick((long) value);
            }
        }
        """,
    )

    assert "return Widths._j2py_overload_pick_2(int(value))  # cast: (long)" in result.source
    assert_valid_python(result.source)


def test_numeric_width_call_site_with_no_matching_shape_stays_manual() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public static int pick(int value) { return value; }
            public static int pick(long value) { return 1; }

            public static int runString() {
                return pick("x");
            }
        }
        """,
    )

    assert 'return Widths.pick("x")' in result.source
    assert any(
        warning.category == "overload_erasure_collision"
        and warning.facts["method"] == "pick"
        and "string:String->str" in warning.facts["java_shapes"]
        for warning in result.diagnostics.warnings
    )
    assert_valid_python(result.source)


def test_untyped_numeric_width_call_site_stays_manual_with_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public static int pick(int value) { return value; }
            public static int pick(long value) { return 1; }

            public static int runUnknown(int value) {
                return pick(value + 1);
            }
        }
        """,
    )

    assert "return Widths.pick(_j2py_signed(value + 1, 32))" in result.source
    assert any(
        warning.category == "overload_erasure_collision" and warning.facts["method"] == "pick"
        for warning in result.diagnostics.warnings
    )
    assert_valid_python(result.source)


def test_generic_erasure_collision_without_argument_type_facts_stays_manual() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        public class GenericCollision {
            public Object first(List<String> values) { return values.get(0); }
            public Object first(List<Integer> values) { return values.get(0) + 1; }

            Object source() {
                return null;
            }

            Object run() {
                return first(source());
            }
        }
        """,
    )

    assert "return self.first(self.source())" in result.source
    assert "_j2py_overload_first_1" in result.source
    assert "_j2py_overload_first_2" in result.source
    assert any(
        warning.category == "overload_erasure_collision" and warning.facts["method"] == "first"
        for warning in result.diagnostics.warnings
    )
    assert_valid_python(result.source)


def test_static_forwarding_overload_merges_defaults() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Ranges {
            public static Range of(String start, String end) {
                return of(start, end, null);
            }

            public static Range of(String start, String end, Comparator comparator) {
                return new Range(start, end, comparator);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import overload" in result.source
    assert "from j2py_runtime import overloaded" not in result.source
    assert "def of(start: str, end: str, comparator: Comparator = None) -> Range:" in result.source
    assert "return Range(start, end, comparator)" in result.source
    assert_valid_python(result.source)


def test_forwarded_null_varargs_default_preserves_explicit_empty_array() -> None:
    python_source, coverage = translate_source(
        """
        public class Words {
            public static String choose(String value) {
                return choose(value, null);
            }

            public static String choose(String value, String... delimiters) {
                if (delimiters == null) {
                    return "default";
                }
                if (delimiters.length == 0) {
                    return "empty";
                }
                return delimiters[0];
            }

            public static String runDefault() {
                return choose("x");
            }

            public static String runEmpty() {
                return choose("x", new String[] {});
            }

            public static String runOne() {
                return choose("x", "-");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "_j2py_delimiters_omitted = len(delimiters) == 0" in python_source
    assert "if _j2py_delimiters_omitted:" in python_source
    assert_valid_python(python_source)
    namespace = assert_module_executes(python_source)
    words = namespace["Words"]
    assert words.run_default() == "default"  # type: ignore[attr-defined]
    assert words.run_empty() == "empty"  # type: ignore[attr-defined]
    assert words.run_one() == "-"  # type: ignore[attr-defined]


def test_forwarded_varargs_parameter_preserves_null_and_empty_array() -> None:
    python_source, coverage = translate_source(
        """
        public class Words {
            public static String choose(String value) {
                return choose(value, null);
            }

            public static String choose(String value, String... delimiters) {
                if (delimiters == null) {
                    return "default";
                }
                if (delimiters.length == 0) {
                    return "empty";
                }
                return delimiters[0];
            }

            public static String chooseFully(String value) {
                return chooseFully(value, null);
            }

            public static String chooseFully(String value, String... delimiters) {
                return choose(value, delimiters);
            }

            public static String runDefault() {
                return chooseFully("x");
            }

            public static String runEmpty() {
                return chooseFully("x", new String[] {});
            }

            public static String runOne() {
                return chooseFully("x", "-");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "from j2py_runtime import _j2py_array_get, _j2py_null_varargs" in python_source
    assert "delimiters[0] is _j2py_null_varargs" in python_source
    assert_valid_python(python_source)
    namespace = assert_module_executes(python_source)
    words = namespace["Words"]
    assert words.run_default() == "default"  # type: ignore[attr-defined]
    assert words.run_empty() == "empty"  # type: ignore[attr-defined]
    assert words.run_one() == "-"  # type: ignore[attr-defined]
    assert words.choose_fully("x", None) is None  # type: ignore[attr-defined]


def test_parenthesized_forwarded_varargs_parameter_spreads_elements() -> None:
    python_source, coverage = translate_source(
        """
        public class Words {
            public static String join(String value, String... delimiters) {
                if (delimiters == null) {
                    return "default";
                }
                if (delimiters.length == 0) {
                    return "empty";
                }
                return delimiters[0];
            }

            public static String joinFully(String value, String... delimiters) {
                return join(value, (delimiters));
            }

            public static String runDefault() {
                return joinFully("x");
            }

            public static String runEmpty() {
                return joinFully("x", new String[] {});
            }

            public static String runOne() {
                return joinFully("x", "-");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "Words.join(value, delimiters)" in python_source
    assert_valid_python(python_source)
    namespace = assert_module_executes(python_source)
    words = namespace["Words"]
    assert words.run_default() == "empty"  # type: ignore[attr-defined]
    assert words.run_empty() == "empty"  # type: ignore[attr-defined]
    assert words.run_one() == "-"  # type: ignore[attr-defined]


def test_same_arity_boxed_wrapper_forwarding_merges_to_implementation() -> None:
    result = translate_source_with_diagnostics(
        """
        public class DoubleRange {
            public static DoubleRange of(double fromInclusive, double toInclusive) {
                return of(Double.valueOf(fromInclusive), Double.valueOf(toInclusive));
            }

            public static DoubleRange of(Double fromInclusive, Double toInclusive) {
                return new DoubleRange(fromInclusive, toInclusive);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import overload" in result.source
    assert "from j2py_runtime import overloaded" not in result.source
    assert result.source.count("def of(") == 3
    assert "def of(from_inclusive: float, to_inclusive: float) -> DoubleRange:" in result.source
    assert "return DoubleRange(from_inclusive, to_inclusive)" in result.source
    assert "NotImplementedError" not in result.source
    assert_valid_python(result.source)


def test_boxed_primitive_constructor_and_setter_bodies_merge_after_unboxing() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MutableBoolean {
            private boolean value;

            public MutableBoolean(boolean value) {
                this.value = value;
            }

            public MutableBoolean(Boolean value) {
                this.value = value.booleanValue();
            }

            public void setValue(boolean value) {
                this.value = value;
            }

            public void setValue(Boolean value) {
                this.value = value.booleanValue();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import overload" in result.source
    assert result.source.count("def __init__(") == 3
    assert result.source.count("def set_value(") == 3
    assert "def __init__(self, value: bool) -> None:" in result.source
    assert "def set_value(self, value: bool) -> None:" in result.source
    assert "value.boolean_value()" not in result.source
    assert "overloaded method __init__ requires manual dispatch" not in result.source
    assert "overloaded method set_value requires manual dispatch" not in result.source
    assert_valid_python(result.source)


def test_non_equivalent_boxed_primitive_bodies_remain_manual() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MutableBoolean {
            private boolean value;

            public void setValue(boolean value) {
                this.value = value;
            }

            public void setValue(Boolean value) {
                this.value = value == null ? false : value.booleanValue();
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert "TODO(j2py): overloaded method set_value requires manual dispatch" in result.source
    assert_valid_python(result.source)


def test_cast_dependent_overload_bodies_do_not_merge_as_equivalent() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastOverload {
            public Object coerce(Object value) {
                return (String) value;
            }

            public String coerce(String value) {
                return value;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import cast, overload" in result.source
    assert "def coerce(self, *args: object) -> object | str:" in result.source
    assert "return cast(str, value)" in result.source
    assert [warning.reason for warning in result.diagnostics.warnings].count(
        "Java reference cast translated to typing.cast; verify runtime type",
    ) == 1
    assert_valid_python(result.source)


def test_float_double_numeric_family_fixed_and_varargs_collapse() -> None:
    result = translate_source_with_diagnostics(
        """
        public class NumericUtils {
            public static double max(double... values) {
                return values[0];
            }

            public static double max(double a, double b) {
                return Double.isNaN(a) ? b : a;
            }

            public static double max(double a, double b, double c) {
                return max(max(a, b), c);
            }

            public static float max(float... values) {
                return values[0];
            }

            public static float max(float a, float b) {
                return Float.isNaN(a) ? b : a;
            }

            public static float max(float a, float b, float c) {
                return max(max(a, b), c);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert result.source.count("def max_(") == 7
    assert "def max_(*args: object) -> float:" in result.source
    assert "if len(args) == 3" in result.source
    assert "if len(args) >= 0" in result.source
    assert "overloaded method max_ requires manual dispatch" not in result.source
    assert_valid_python(result.source)


def test_super_delegating_constructor_overloads_merge_with_cast_normalization() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Map;
        import java.util.Properties;

        class Base {
            public Base(String name, Map<String, Object> source) {
            }
        }

        public class PropertiesPropertySource extends Base {
            public PropertiesPropertySource(String name, Properties source) {
                super(name, (Map) source);
            }

            protected PropertiesPropertySource(String name, Map<String, Object> source) {
                super(name, source);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert result.source.count("def __init__(") == 4
    assert "super().__init__(name, source)" in result.source
    assert "cast(" not in result.source
    assert "overloaded method __init__ requires manual dispatch" not in result.source
    assert_valid_python(result.source)


def test_super_delegating_constructor_with_side_effect_remains_manual() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Map;
        import java.util.Properties;

        class Base {
            public Base(String name, Map<String, Object> source) {
            }
        }

        public class PropertiesPropertySource extends Base {
            public PropertiesPropertySource(String name, Properties source) {
                super(name, (Map) source);
            }

            protected PropertiesPropertySource(String name, Map<String, Object> source) {
                super(name, source);
                this.touch();
            }

            private void touch() {
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert "TODO(j2py): overloaded method __init__ requires manual dispatch" in result.source
    assert_valid_python(result.source)


def test_static_annotated_varargs_overloads_dispatch_after_parameter_recovery() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Scripts {
            public static Object create(String scriptSource) {
                return create(scriptSource, null, null);
            }

            public static Object create(
                    String scriptSource, Class<?> @Nullable ... scriptInterfaces) {
                return create(scriptSource, scriptInterfaces, ClassUtils.getDefaultClassLoader());
            }

            public static Object create(
                    String scriptSource, Class<?> @Nullable [] scriptInterfaces,
                    @Nullable ClassLoader classLoader) {
                return evaluate(scriptSource, scriptInterfaces, classLoader);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert any(
        line.startswith("from j2py_runtime import ") and "overloaded" in line
        for line in result.source.splitlines()
    )
    assert result.source.count("@staticmethod\n    @overloaded") == 3
    assert "def create(script_source: str) -> object:" in result.source
    assert (
        "def create(script_source: str, *script_interfaces: type[Any]) "
        "-> object:  # type: ignore[no-redef]  # noqa: F811"
    ) in result.source
    assert (
        "def create(script_source: str, script_interfaces: list[type[Any]], "
        "class_loader: ClassLoader) -> object:  # type: ignore[no-redef]  # noqa: F811"
    ) in result.source
    assert "return Scripts.create(script_source, None, None)" in result.source
    assert (
        "return Scripts.create(script_source, script_interfaces, "
        "class_utils.get_default_class_loader())"
    ) in result.source
    assert_valid_python(result.source)


def test_erasure_collided_overloads_keep_ambiguous_public_fallback() -> None:
    """int and long both erase to Python int; runtime dispatch cannot tell them apart."""
    result = translate_source_with_diagnostics(
        """
        public class Over {
            public int width(int value) { return value; }
            public int width(long value) { return 1; }
        }
        """,
    )
    python_source = result.source

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "@overload" in python_source
    assert "@overloaded" not in python_source
    assert (
        "j2py warning: overloaded method width has source-proven body helpers."
    ) in python_source
    assert "def width(self, *args: object) -> object:" in python_source
    assert 'raise TypeError("width overload dispatch is ambiguous")' in python_source
    assert {item.category for item in result.diagnostics.warnings} == {
        "unsafe_numeric_width_boundary"
    }
    assert_valid_python(python_source)


def test_append_char_string_overload_uses_value_dispatcher() -> None:
    result = translate_source_with_diagnostics(
        """
        class StringBuilder {
            public void addChar(char value) {
            }

            public void addString(Object value) {
            }
        }

        public class OverloadDispatchProbe {
            public OverloadDispatchProbe append(StringBuilder builder, char value) {
                builder.addChar(value);
                return this;
            }

            public OverloadDispatchProbe append(StringBuilder builder, String value) {
                builder.addString(value);
                return this;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import Self, overload" in result.source
    assert "from j2py_runtime import overloaded" not in result.source
    assert result.source.count("    @overload") == 2
    assert "def append(self, builder: StringBuilder, value: str) -> Self:" in result.source
    assert "def append(self, *args: object) -> Self:" in result.source
    assert "if len(args) == 2 and _j2py_is_char(args[1]):" in result.source
    assert "if len(args) == 2 and isinstance(args[1], str):" in result.source
    assert "builder.add_char(value)" in result.source
    assert "builder.add_string(value)" in result.source
    assert "overloaded method append requires manual dispatch" not in result.source
    assert "NotImplementedError" not in result.source
    assert_valid_python(result.source)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("\x00", "char"),
        ("A", "char"),
        ("\ud800", "char"),
        ("\udfff", "char"),
        ("\uffff", "char"),
        ("\U00010000", "string"),
        ("\U0010ffff", "string"),
        ("\ud83d\ude00", "string"),
        ("two", "string"),
        ("", "string"),
    ],
)
def test_char_guards_require_one_utf16_unit(value: str, expected: str) -> None:
    source, coverage = translate_source("""
        public class Units {
            public static String kind(char value) { return "char"; }
            public static String kind(String value) { return "string"; }
            public static String boxed(Character value) { return "char"; }
            public static String boxed(String value) { return "string"; }
            public static String array(char[] values) { return "char"; }
            public static String array(String[] values) { return "string"; }
            public static String spread(char... values) { return "char"; }
            public static String spread(String... values) { return "string"; }
        }
    """)
    assert coverage == 1.0
    namespace = assert_module_executes(source)
    units = namespace["Units"]
    assert units.kind(value) == expected
    assert units.boxed(value) == expected
    assert units.array(["a", value]) == expected
    assert units.spread("a", value) == expected
    assert units.spread(["a", value]) == expected


def test_char_erasure_helpers_preserve_null_and_reject_supplementary_chars() -> None:
    source, coverage = translate_source("""
        public class Units {
            public static char first(char value) { return value; }
            public static char first(Character value) {
                return value == null ? 'n' : value.charValue();
            }
            public static char first(String value) { return 's'; }
        }
    """)
    assert coverage == 1.0
    assert "_j2py_overload_first_" in source
    namespace = assert_module_executes(source)
    first = namespace["Units"].first
    assert first(None) == "n"
    assert first("A") == "A"
    assert first("\ud800") == "\ud800"
    assert first("\U0001f600") == "s"


def test_array_and_string_overloads_use_distinct_value_guards() -> None:
    result = translate_source_with_diagnostics(
        """
        public class ArrayDispatch {
            public static String kind(String value) {
                return "string";
            }

            public static String kind(char[] value) {
                return "chars";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "def kind(value: str) -> str: ..." in result.source
    assert "def kind(value: list[str]) -> str: ..." in result.source
    assert (
        "if len(args) == 1 and isinstance(args[0], list) and all("
        "_j2py_is_char(value) for value in args[0]):"
    ) in result.source
    assert "if len(args) == 1 and isinstance(args[0], str):" in result.source
    assert "len(args) == 1 and _j2py_is_char(args[0])" not in result.source
    assert_valid_python(result.source)
    namespace = assert_module_executes(result.source)
    array_dispatch = namespace["ArrayDispatch"]
    assert array_dispatch.kind(["a"]) == "chars"  # type: ignore[attr-defined]
    assert array_dispatch.kind("a") == "string"  # type: ignore[attr-defined]


def test_nullable_char_array_overload_dispatch_accepts_none() -> None:
    python_source, coverage = translate_source(
        """
        public class Delimiters {
            public static boolean isDelimiter(char ch, char[] delimiters) {
                if (delimiters == null) {
                    return Character.isWhitespace(ch);
                }
                return false;
            }

            public static boolean isDelimiter(int codePoint, char[] delimiters) {
                if (delimiters == null) {
                    return Character.isWhitespace(codePoint);
                }
                return false;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "args[1] is None" in python_source
    assert "chr(code_point).isspace()" in python_source
    assert_valid_python(python_source)
    namespace = assert_module_executes(python_source)
    delimiters = namespace["Delimiters"]
    assert delimiters.is_delimiter(" ", None) is True  # type: ignore[attr-defined]
    assert delimiters.is_delimiter(".", None) is False  # type: ignore[attr-defined]
    assert delimiters.is_delimiter(ord(" "), None) is True  # type: ignore[attr-defined]
    assert delimiters.is_delimiter(ord("."), None) is False  # type: ignore[attr-defined]


def test_char_and_byte_array_overloads_use_element_shape_guards() -> None:
    result = translate_source_with_diagnostics(
        """
        public class ArrayDispatch {
            public static String kind(char[] value) {
                return "chars";
            }

            public static String kind(byte[] value) {
                return "bytes";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "overloaded method kind requires manual dispatch" not in result.source
    char_array_guard = "all(_j2py_is_char(value) for value in args[0])"
    assert char_array_guard in result.source
    assert (
        "all(isinstance(value, int) and not isinstance(value, bool) for value in args[0])"
        in result.source
    )
    assert_valid_python(result.source)
    namespace = assert_module_executes(result.source)
    array_dispatch = namespace["ArrayDispatch"]
    assert array_dispatch.kind(["a"]) == "chars"  # type: ignore[attr-defined]
    assert array_dispatch.kind([1]) == "bytes"  # type: ignore[attr-defined]


def test_void_array_overload_branch_returns_after_delegation() -> None:
    result = translate_source_with_diagnostics(
        """
        public class ArrayDispatch {
            private static char[] alphabet(boolean lower) {
                return new char[] { 'a' };
            }

            public static void encode(
                    byte[] data, int offset, int length, boolean lower, char[] out, int outOffset) {
                encode(data, offset, length, alphabet(lower), out, outOffset);
            }

            public static char[] encode(
                    byte[] data, int offset, int length, char[] alphabet,
                    char[] out, int outOffset) {
                out[outOffset] = alphabet[0];
                return out;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "isinstance(args[3], bool) and isinstance(args[4], list)" in result.source
    assert "isinstance(args[3], list)" in result.source
    assert "isinstance(args[4], list)" in result.source
    alphabet_guard = "all(_j2py_is_char(value) for value in args[3])"
    out_guard = "all(_j2py_is_char(value) for value in args[4])"
    assert alphabet_guard in result.source
    assert out_guard in result.source
    expected_call = (
        "ArrayDispatch.encode("
        "data, offset, length, ArrayDispatch.alphabet(lower), out, out_offset)\n"
        "            return None"
    )
    assert expected_call in result.source
    assert "_j2py_is_char(args[4])" not in result.source
    assert_valid_python(result.source)
    namespace = assert_module_executes(result.source)
    array_dispatch = namespace["ArrayDispatch"]
    out = ["?"]
    assert array_dispatch.encode([1], 0, 1, True, out, 0) is None  # type: ignore[attr-defined]
    assert out == ["a"]


def test_collection_shape_overloads_use_value_dispatcher() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.Set;

        public class CollectionDispatch {
            public static String describe(List<String> values) {
                return "list";
            }

            public static String describe(Set<String> values) {
                return "set";
            }

            public static String describe(Map<String, String> values) {
                return "map";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import overload" in result.source
    assert "from j2py_runtime import overloaded" not in result.source
    assert "def describe(*args: object) -> str:" in result.source
    assert "if len(args) == 1 and isinstance(args[0], list):" in result.source
    assert "if len(args) == 1 and isinstance(args[0], set):" in result.source
    assert "if len(args) == 1 and isinstance(args[0], dict):" in result.source
    assert "NotImplementedError" not in result.source
    assert_valid_python(result.source)


def test_generic_collection_erasure_collision_keeps_manual_dispatch_fallback() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        public class GenericCollision {
            public Object first(List<String> values) { return values.get(0); }
            public Object first(List<Integer> values) { return values.get(0) + 1; }
        }
        """,
    )

    python_source = result.source
    assert result.coverage < 1.0
    assert "@overload" in python_source
    assert "@overloaded" not in python_source
    assert "TODO(j2py): overloaded method first requires manual dispatch" in python_source
    reasons = {item.reason for item in result.diagnostics.unhandled}
    shape_details = (
        "java_shapes=(collection:List->list[string:String->str])|"
        "(collection:List->list[numeric:Integer->int])"
    )
    assert any(
        reason.startswith("overloaded method first requires manual dispatch")
        and "erased=(list)|(list)" in reason
        and shape_details in reason
        for reason in reasons
    )
    assert 'raise NotImplementedError("j2py overload dispatch required")' in python_source
    assert_valid_python(python_source)


def test_overload_default_expression_diagnostics_are_preserved() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDefaults {
            private String name;

            public CastDefaults() {
                this((String) "default");
            }

            public CastDefaults(String name) {
                this.name = name;
            }

            public String label() {
                return label((String) "default");
            }

            public String label(String value) {
                return value;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "name: str | None = None" in result.source
    assert 'separator: str = "-"' not in result.source
    assert "from typing import cast" in result.source
    assert [warning.reason for warning in result.diagnostics.warnings].count(
        "Java reference cast translated to typing.cast; verify runtime type",
    ) == 2
    assert_valid_python(result.source)


def test_overload_dispatch_trailing_comment_still_counts_as_terminal() -> None:
    python_source, coverage = translate_source(
        """
        public class Dispatch {
            public String get() {
                return "default";
                // keep this comment with the branch
            }

            public String get(String value) {
                return value;
                // keep this comment with the branch
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "# keep this comment with the branch" in python_source
    assert "return None" not in python_source
    assert_valid_python(python_source)


def test_merged_overload_block_lambda_emits_helper_before_use() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.function.Function;

        public class Overloaded {
            public Function<String, String> mapper(String prefix) {
                return s -> { return prefix + s.trim(); };
            }

            public Function<Integer, String> mapper(Integer prefix) {
                return s -> { return prefix + s.trim(); };
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def _j2py_lambda_1(" in python_source
    assert python_source.index("def _j2py_lambda_1(") < python_source.index("return _j2py_lambda_1")
    assert_valid_python(python_source)


def test_erased_numeric_comparison_overloads_collapse_to_single_method() -> None:
    # The Java compare(byte/int/long) family erases to one Python signature
    # compare(x: int, y: int). The narrow overload returns the difference form
    # (x - y) and the wide ones the explicit sign form; both honour the Comparator
    # sign contract and, once the integral types erase to a single unbounded Python
    # int, the difference form cannot overflow — so the group is provably equivalent
    # and collapses to one method instead of an impossible runtime dispatch (#379).
    python_source, coverage = translate_source(
        """
        public class Cmp {
            public static int compare(byte x, byte y) {
                return x - y;
            }
            public static int compare(int x, int y) {
                if (x == y) {
                    return 0;
                }
                return x < y ? -1 : 1;
            }
            public static int compare(long x, long y) {
                if (x == y) {
                    return 0;
                }
                return x < y ? -1 : 1;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert python_source.count("def compare(") == 1
    assert "TODO(j2py): overloaded method compare" not in python_source
    assert "NotImplementedError" not in python_source
    # The explicit sign form is kept as the representative — value-identical to Java
    # for the wide overloads, sign-correct for the narrow one.
    assert "return -1 if x < y else 1" in python_source
    assert_module_executes(python_source)

    # Runtime behaviour: the collapsed method honours the comparison sign contract,
    # including across the full byte range (the narrow overload's domain).
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<cmp>", "exec"), namespace)
    cmp = namespace["Cmp"]
    assert cmp.compare(5, 2) > 0
    assert cmp.compare(2, 5) < 0
    assert cmp.compare(3, 3) == 0
    assert cmp.compare(-128, 127) < 0


def test_fixed_arity_beats_varargs_in_value_dispatcher() -> None:
    python_source, coverage = translate_source(
        """
        public class Stats {
            public static int max(int a, int b, int c) {
                return a > b ? (a > c ? a : c) : (b > c ? b : c);
            }

            public static int max(int... values) {
                return values[0];
            }

            public static int runThree() {
                return max(1, 2, 3);
            }

            public static int runVarargs() {
                return max(4, 5);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "from typing import overload" in python_source
    assert "from j2py_runtime import overloaded" not in python_source
    assert "def max_(a: int, b: int, c: int) -> int:" in python_source
    assert "def max_(*values: int) -> int:" in python_source
    assert "def max_(*args: object) -> int:" in python_source
    assert (
        "if len(args) == 3 and isinstance(args[0], int) and not isinstance(args[0], bool)"
    ) in python_source
    assert "if len(args) >= 0 and ((" in python_source
    assert "all(isinstance(value, int) and not isinstance(value, bool)" in python_source
    assert python_source.index("len(args) == 3") < python_source.index("len(args) >= 0")
    assert "NotImplementedError" not in python_source
    assert_valid_python(python_source)
    namespace = assert_module_executes(python_source, filename="<stats>")
    stats = namespace["Stats"]
    assert stats.run_three() == 3  # type: ignore[attr-defined]
    assert stats.run_varargs() == 4  # type: ignore[attr-defined]


def test_varargs_value_dispatch_accepts_empty_tail_with_fixed_overload() -> None:
    python_source, coverage = translate_source(
        """
        public class Releases {
            public static int bump(int value) {
                return value;
            }

            public static int bump(String label, String... suffixes) {
                return suffixes.length;
            }

            public static int runEmptyTail() {
                return bump("patch");
            }

            public static int runWithTail() {
                return bump("patch", "build");
            }

            public static int runFixed() {
                return bump(5);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def bump(*args: object) -> int:" in python_source
    assert "if len(args) >= 1 and isinstance(args[0], str)" in python_source
    assert "all(isinstance(value, str) for value in args[1:])" in python_source
    assert 'raise TypeError("bump overload dispatch failed")' in python_source
    assert_valid_python(python_source)
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<releases>", "exec"), namespace)
    releases = namespace["Releases"]
    assert releases.run_empty_tail() == 0  # type: ignore[attr-defined]
    assert releases.run_with_tail() == 1  # type: ignore[attr-defined]
    assert releases.run_fixed() == 5  # type: ignore[attr-defined]


def test_varargs_value_dispatch_accepts_forwarded_varargs_array() -> None:
    python_source, coverage = translate_source(
        """
        public class Releases {
            public int bump(String... labels) {
                return bump(1, labels);
            }

            public int bump(int value, String... labels) {
                return labels.length;
            }

            public int runEmpty() {
                return bump();
            }

            public int runWithLabels() {
                return bump("alpha", "beta");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "if len(args) >= 0" in python_source
    assert "isinstance(args[1], (list, tuple))" in python_source
    assert_valid_python(python_source)
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<releases>", "exec"), namespace)
    releases = namespace["Releases"]()
    assert releases.run_empty() == 0  # type: ignore[attr-defined]
    assert releases.run_with_labels() == 2  # type: ignore[attr-defined]


def test_equivalent_varargs_erasure_collisions_collapse_to_value_dispatcher() -> None:
    python_source, coverage = translate_source(
        """
        public class Stats {
            public static void validateArray(Object values) {
            }

            public static int max(int... values) {
                validateArray(values);
                int max = values[0];
                for (int i = 1; i < values.length; i++) {
                    if (values[i] > max) {
                        max = values[i];
                    }
                }
                return max;
            }

            public static long max(long... values) {
                validateArray(values);
                /* same reduction after primitive erasure */
                long max = values[0];
                for (int j = 1; j < values.length; ++j) {
                    if (values[j] > max) {
                        max = values[j];
                    }
                }
                return max;
            }

            public static int max(int a, int b, int c) {
                if (b > a) {
                    a = b;
                }
                if (c > a) {
                    a = c;
                }
                return a;
            }

            public static long max(long a, long b, long c) {
                if (b > a) {
                    a = b;
                }
                if (c > a) {
                    a = c;
                }
                return a;
            }

            public static int runThree() {
                return max(1, 2, 3);
            }

            public static int runVarargs() {
                return max(4, 7);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "TODO(j2py): overloaded method max_" not in python_source
    assert "NotImplementedError" not in python_source
    assert "def max_(*args: object) -> int:" in python_source
    assert python_source.index("len(args) == 3") < python_source.index("len(args) >= 0")
    assert_valid_python(python_source)
    namespace = assert_module_executes(python_source, filename="<stats>")
    stats = namespace["Stats"]
    assert stats.run_three() == 3  # type: ignore[attr-defined]
    assert stats.run_varargs() == 7  # type: ignore[attr-defined]


def test_varargs_erasure_collision_keeps_ambiguous_public_fallback() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Unsafe {
            public static int pick(int... values) {
                return 1;
            }

            public static int pick(long... values) {
                return 2;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "j2py warning: overloaded method pick has source-proven body helpers" in result.source
    assert 'raise TypeError("pick overload dispatch is ambiguous")' in result.source
    assert {item.category for item in result.diagnostics.warnings} == {
        "unsafe_numeric_width_boundary"
    }
    assert_valid_python(result.source)


def test_differing_non_comparison_bodies_do_not_collapse() -> None:
    # Guard: same erased signature but genuinely different (non-comparison) bodies must
    # keep separate body helpers and an ambiguous public fallback; the comparison collapse
    # must not over-merge unrelated numeric-width overloads.
    result = translate_source_with_diagnostics(
        """
        public class Widths {
            public static int pick(int value) { return value; }
            public static int pick(long value) { return 1; }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "j2py warning: overloaded method pick has source-proven body helpers" in result.source
    assert 'raise TypeError("pick overload dispatch is ambiguous")' in result.source
    assert {item.category for item in result.diagnostics.warnings} == {
        "unsafe_numeric_width_boundary"
    }
    assert_valid_python(result.source)


def test_comparison_collapse_tolerates_comments_braceless_if_and_parens() -> None:
    # Robustness (review feedback on #379): the comparison-form recogniser must see through
    # comment nodes, a braceless `if` consequence, and parenthesized expressions — these are
    # all the same two sign-contract shapes, just spelled differently.
    python_source, coverage = translate_source(
        """
        public class Cmp {
            public static int compare(byte x, byte y) {
                // narrow overload returns the difference form
                return (x - y);
            }
            public static int compare(int x, int y) {
                if (x == y) return 0;
                return (x < y) ? -1 : 1;
            }
            public static int compare(long x, long y) {
                if (x == y) {
                    return 0;
                }
                return x < y ? -1 : 1;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert python_source.count("def compare(") == 1
    assert "TODO(j2py): overloaded method compare" not in python_source
    assert "NotImplementedError" not in python_source
    assert_module_executes(python_source)
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<cmp>", "exec"), namespace)
    cmp = namespace["Cmp"]
    assert cmp.compare(5, 2) > 0
    assert cmp.compare(2, 5) < 0
    assert cmp.compare(3, 3) == 0


@pytest.mark.parametrize(
    ("fixture_name", "source", "expected_snippets"),
    [
        (
            "boxed_unboxed_char",
            """
            public class CharUtils {
                public static int toIntValue(char ch) { return ch; }
                public static int toIntValue(Character ch, int defaultValue) {
                    return defaultValue;
                }
            }
            """,
            (
                "def to_int_value(ch: str) -> int:",
                "def to_int_value(ch: str, default_value: int) -> int:",
                "_j2py_is_char(args[0])",
            ),
        ),
        (
            "fluent_builder_append",
            """
            public class DiffBuilder {
                public DiffBuilder append(String fieldName, boolean value) {
                    this.flag = value;
                    return this;
                }
                public DiffBuilder append(String fieldName, int value) {
                    this.count = value;
                    return this;
                }
                public DiffBuilder append(String fieldName, Object value) {
                    this.obj = value;
                    return this;
                }
            }
            """,
            (
                "def append(self, field_name: str, value: bool)",
                "def append(self, field_name: str, value: int)",
                "def append(self, *args: object)",
            ),
        ),
        (
            "fixed_arity_vs_varargs_numeric",
            """
            public class IEEE754rUtils {
                public static int max_(int a, int b, int c) { return a; }
                public static int max_(int... values) { return values[0]; }
            }
            """,
            (
                "def max_(a: int, b: int, c: int) -> int:",
                "def max_(*values: int) -> int:",
                "len(args) == 3",
            ),
        ),
        (
            "identical_fluent_builder_merge",
            """
            public class DiffBuilder {
                public DiffBuilder append(String fieldName, boolean value) { return this; }
                public DiffBuilder append(String fieldName, int value) { return this; }
            }
            """,
            ("def append(self, field_name: str, value: bool | int)",),
        ),
    ],
    ids=[
        "boxed_unboxed_char",
        "fluent_builder_append",
        "fixed_arity_vs_varargs_numeric",
        "identical_fluent_builder_merge",
    ],
)
def test_issue_390_overload_families_avoid_manual_dispatch(
    fixture_name: str,
    source: str,
    expected_snippets: tuple[str, ...],
) -> None:
    del fixture_name
    result = translate_source_with_diagnostics(source)

    assert result.coverage == 1.0
    assert "requires manual dispatch" not in result.source
    assert "NotImplementedError" not in result.source
    for snippet in expected_snippets:
        assert snippet in result.source
    assert_valid_python(result.source)


def test_static_instance_collision_split_emits_both_members() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Circuit {
            public static boolean isOpen(Circuit breaker) {
                return breaker.isOpen();
            }

            public boolean isOpen() {
                return true;
            }

            public static boolean runStatic(Circuit breaker) {
                return isOpen(breaker);
            }

            public boolean runInstance() {
                return isOpen();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "requires manual dispatch" not in result.source
    assert "static/instance overload split" in result.source
    assert "def is_open_static(breaker: Circuit) -> bool:" in result.source
    assert "def is_open(self) -> bool:" in result.source
    assert "Circuit.is_open_static(breaker)" in result.source
    assert "return self.is_open()" in result.source
    assert_valid_python(result.source)
    assert_module_executes(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<circuit>", "exec"), namespace)
    circuit = namespace["Circuit"]
    breaker = circuit()  # type: ignore[operator]
    assert circuit.run_static(breaker) is True  # type: ignore[attr-defined]
    assert breaker.run_instance() is True  # type: ignore[attr-defined]


def test_static_instance_collision_subclass_routes_inherited_static_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Base {
            public static boolean isOpen(Base breaker) {
                return true;
            }

            public boolean isOpen() {
                return false;
            }
        }

        public class Child extends Base {
            public static boolean run(Base breaker) {
                return isOpen(breaker);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return Base.is_open_static(breaker)" in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<child>", "exec"), namespace)
    base = namespace["Base"]
    child = namespace["Child"]
    breaker = base()
    assert child.run(breaker) is True  # type: ignore[attr-defined]


def test_static_instance_collision_grandchild_routes_inherited_static_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Base {
            public static boolean isOpen(Base breaker) {
                return true;
            }

            public boolean isOpen() {
                return false;
            }
        }

        public class Mid extends Base {
        }

        public class Child extends Mid {
            public static boolean run(Base breaker) {
                return isOpen(breaker);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return Base.is_open_static(breaker)" in result.source
    assert_valid_python(result.source)


def test_static_instance_collision_preserves_instance_first_declaration_order() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Circuit {
            public boolean isOpen() {
                return true;
            }

            public static boolean isOpen(Circuit breaker) {
                return breaker.isOpen();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert result.source.index("def is_open(self)") < result.source.index(
        "def is_open_static(breaker: Circuit)",
    )
    assert "requires manual dispatch" not in result.source
    assert_valid_python(result.source)


def test_static_instance_collision_renames_multi_static_group() -> None:
    result = translate_source_with_diagnostics(
        """
        public class T {
            public static int pick(int value) {
                return value;
            }

            public static int pick(String value) {
                return 1;
            }

            public int pick() {
                return 0;
            }

            public static int runInt() {
                return pick(2);
            }

            public int runInstance() {
                return pick();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def pick_static(*args: object)" in result.source
    assert "def pick(self) -> int:" in result.source
    assert "return T.pick_static(2)" in result.source
    assert "return self.pick()" in result.source
    assert "requires manual dispatch" not in result.source
    assert_valid_python(result.source)


def test_static_instance_collision_static_forwarding_group_keeps_static_call_surface() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Version {
            private String value;

            private Version(String value) {
                this.value = value;
            }

            public static Version parseValidSemVer(String version) {
                return new Version(version);
            }

            public static Version parseValidSemVer(String version, boolean strict) {
                return parseValidSemVer(version);
            }

            private String parseValidSemVer() {
                return this.value;
            }

            public static Version parse(String version) {
                return parseValidSemVer(version, true);
            }

            public String text() {
                return parseValidSemVer();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def parse_valid_sem_ver_static(" in result.source
    assert "def parse_valid_sem_ver(self) -> str:" in result.source
    assert "return Version.parse_valid_sem_ver_static(version, True)" in result.source
    assert "requires manual dispatch" not in result.source
    assert_valid_python(result.source)
    namespace = assert_module_executes(
        result.source, {"__name__": "test_issue_674_version"}, filename="<version>"
    )
    version = namespace["Version"]
    assert (  # type: ignore[attr-defined]
        version.parse_valid_sem_ver_static("1.2.3").text() == "1.2.3"
    )
    assert (  # type: ignore[attr-defined]
        version.parse_valid_sem_ver_static("2.0.0", True).text() == "2.0.0"
    )
    assert version.parse("3.0.0").text() == "3.0.0"  # type: ignore[attr-defined]


def test_char_utils_three_way_overloads_keep_review_stubs_with_value_dispatch() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CharUtils {
            public static int toIntValue(char ch, int defaultValue) {
                return defaultValue;
            }

            public static int toIntValue(Character ch) {
                return ch;
            }

            public static int toIntValue(Character ch, int defaultValue) {
                return defaultValue;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert result.source.count("@overload") == 3
    assert "def to_int_value(*args: object)" in result.source
    assert "len(args) == 1" in result.source
    assert "len(args) == 2" in result.source
    assert "@overloaded" not in result.source
    assert "requires manual dispatch" not in result.source
    assert_valid_python(result.source)
    namespace = assert_module_executes(result.source)
    char_utils = namespace["CharUtils"]
    assert char_utils.to_int_value("a") == "a"  # type: ignore[attr-defined]
    assert char_utils.to_int_value("b", 9) == 9  # type: ignore[attr-defined]


def test_nullable_character_wrapper_overloads_collapse_to_value_dispatch() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CharUtils {
            public static String toString(char ch) {
                return String.valueOf(ch);
            }

            public static String toString(Character ch) {
                return ch != null ? toString(ch.charValue()) : null;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def to_string(*args: object)" in result.source
    assert "requires manual dispatch" not in result.source
    assert "NotImplementedError" not in result.source
    assert_valid_python(result.source)
    namespace = assert_module_executes(result.source)
    char_utils = namespace["CharUtils"]
    assert char_utils.to_string("A") == "A"  # type: ignore[attr-defined]
    assert char_utils.to_string(None) is None  # type: ignore[attr-defined]


def test_static_instance_collision_zero_arg_static_call_skips_renamed_static() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Circuit {
            public static boolean isOpen(Circuit breaker) {
                return breaker.isOpen();
            }

            public boolean isOpen() {
                return true;
            }

            public static boolean run() {
                return isOpen();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return is_open()" in result.source
    assert "is_open_static()" not in result.source
    assert_valid_python(result.source)


def test_static_instance_collision_zero_arg_static_routes_to_renamed_static() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Widget {
            public static boolean isReady() {
                return true;
            }

            public boolean isReady(int code) {
                return code > 0;
            }

            public static boolean run() {
                return isReady();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return Widget.is_ready_static()" in result.source
    assert "self.is_ready()" not in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<widget>", "exec"), namespace)
    widget = namespace["Widget"]
    assert widget.run() is True  # type: ignore[attr-defined]


def test_static_instance_collision_module_index_merges_parent_from_other_unit() -> None:
    from j2py.analyze.symbols import extract_symbols
    from j2py.config.loader import ConfigLoader
    from j2py.parse.java_ast import parse_source
    from j2py.translate.classes.members import (
        collect_file_class_declarations,
        collect_file_class_static_instance_aliases,
        collect_file_class_static_methods,
        merge_class_declaration_indexes,
        merge_class_static_instance_alias_indexes,
        merge_class_static_method_indexes,
    )
    from j2py.translate.skeleton import translate_skeleton_with_diagnostics

    cfg = ConfigLoader().add_defaults().build()
    base_parsed = parse_source(
        """
        public class Base {
            public static boolean isOpen(Base breaker) {
                return true;
            }

            public boolean isOpen() {
                return false;
            }
        }
        """,
    )
    child_parsed = parse_source(
        """
        public class Child extends Base {
            public static boolean run(Base breaker) {
                return isOpen(breaker);
            }
        }
        """,
    )
    module_methods = merge_class_static_method_indexes(
        collect_file_class_static_methods(base_parsed.root, cfg),
        collect_file_class_static_methods(child_parsed.root, cfg),
    )
    module_aliases = merge_class_static_instance_alias_indexes(
        collect_file_class_static_instance_aliases(base_parsed.root, cfg),
        collect_file_class_static_instance_aliases(child_parsed.root, cfg),
    )
    module_declarations = merge_class_declaration_indexes(
        collect_file_class_declarations(base_parsed.root),
        collect_file_class_declarations(child_parsed.root),
    )
    result = translate_skeleton_with_diagnostics(
        child_parsed,
        extract_symbols(child_parsed),
        cfg,
        module_class_static_methods=module_methods,
        module_class_static_instance_aliases=module_aliases,
        module_class_declarations=module_declarations,
    )

    assert result.coverage == 1.0
    assert "return Base.is_open_static(breaker)" in result.source
    assert "requires manual dispatch" not in result.source
    assert_valid_python(result.source)


def test_class_qualified_static_instance_collision_uses_module_alias() -> None:
    from j2py.analyze.symbols import extract_symbols
    from j2py.config.loader import ConfigLoader
    from j2py.parse.java_ast import parse_source
    from j2py.translate.classes.members import (
        collect_file_class_declarations,
        collect_file_class_static_instance_aliases,
        collect_file_class_static_methods,
        merge_class_declaration_indexes,
        merge_class_static_instance_alias_indexes,
        merge_class_static_method_indexes,
    )
    from j2py.translate.skeleton import translate_skeleton_with_diagnostics

    cfg = ConfigLoader().add_defaults().build()
    parser_parsed = parse_source(
        """
        public class Parser {
            public static String parse(String value) {
                return value;
            }

            public String parse() {
                return "";
            }
        }
        """,
    )
    use_parsed = parse_source(
        """
        public class UseParser {
            public static String run(String value) {
                return Parser.parse(value);
            }
        }
        """,
    )
    module_methods = merge_class_static_method_indexes(
        collect_file_class_static_methods(parser_parsed.root, cfg),
        collect_file_class_static_methods(use_parsed.root, cfg),
    )
    module_aliases = merge_class_static_instance_alias_indexes(
        collect_file_class_static_instance_aliases(parser_parsed.root, cfg),
        collect_file_class_static_instance_aliases(use_parsed.root, cfg),
    )
    module_declarations = merge_class_declaration_indexes(
        collect_file_class_declarations(parser_parsed.root),
        collect_file_class_declarations(use_parsed.root),
    )
    result = translate_skeleton_with_diagnostics(
        use_parsed,
        extract_symbols(use_parsed),
        cfg,
        module_class_static_methods=module_methods,
        module_class_static_instance_aliases=module_aliases,
        module_class_declarations=module_declarations,
    )

    assert result.coverage == 1.0
    assert "return Parser.parse_static(value)" in result.source
    assert "return Parser.parse(value)" not in result.source
    assert_valid_python(result.source)


_CASES = itertools.count()
_SUPERCLASS = """
    static class Base {
        int a = 5;
        String seen = "";
        Base() { note("P"); }
        Base(int a) { this.a = a; note("P" + a); }
        void note(String text) { seen = seen + text; }
    }
"""


@pytest.mark.parametrize(
    ("members", "call", "expected"),
    [
        ("static class Sub extends Base { int b = 1; }", "(q.a, q.b, q.seen)", (5, 1, "P")),
        ("static class Sub extends Base { int b = a + 1; }", "(q.a, q.b)", (5, 6)),
        ("static class Sub extends Base { int c; Sub() { c = a * 2; } }", "(q.a, q.c)", (5, 10)),
        ("static class Sub extends Base { Sub() { } }", "q.a", 5),
        ("static class Sub extends Base { }", "q.a", 5),
        (
            "static class Sub extends Base { int b = a + 1; Sub() { super(8); } }",
            "(q.a, q.b)",
            (8, 9),
        ),
        (
            """static class Sub extends Base { int b = a; Sub() { this(2); }
            Sub(int n) { b = b + n; } }""",
            "(q.a, q.b, q.seen)",
            (5, 7, "P"),
        ),
        (
            """static class Sub extends Base { String s = "x" + a;
            Sub() { super(3); s = s + "!"; } Sub(String t) { s = t; }
            Sub(Integer n) { super(n); } }""",
            "(q.s, C.Sub('t').a, C.Sub('t').s, C.Sub(4).s)",
            ("x3!", 5, "t", "x4"),
        ),
        (
            """static class Sub extends Base { int count; int fixed = 1;
            void note(String text) { count = count + 1; fixed = 9; } }""",
            "(q.count, q.fixed, q.seen)",
            (1, 1, ""),
        ),
        (
            """static class Sub extends Base { int n;
            Sub(int... v) { super(v.length); n = v.length; } }""",
            "(q.a, C.Sub(1, 2).a, C.Sub(1, 2).n)",
            (0, 2, 2),
        ),
        (
            "static class Sub extends Base { int b = 2; { b = b + a; } }",
            "(q.a, q.b)",
            (5, 7),
        ),
    ],
)
def test_superclass_constructor_runs_as_in_java(members: str, call: str, expected: object) -> None:
    # The runtime groups overloads by module and class name, so each case needs its own.
    outer = f"C{next(_CASES)}"
    result = translate_source_with_diagnostics(f"class {outer} {{ {_SUPERCLASS} {members} }}")
    assert not result.diagnostics.unhandled
    module = assert_module_executes(result.source)
    assert eval(call, {"C": module[outer], "q": module[outer].Sub()}) == expected, result.source


def test_class_without_superclass_calls_no_superclass_constructor() -> None:
    source = translate_source_with_diagnostics(
        "interface I { } class C implements I { int a = 1; C() { } }"
    ).source
    assert "super()" not in source


@pytest.mark.parametrize(
    ("creation", "expected"),
    [
        ("new Base() { int b = this.a + 1; int read() { return b; } }", 6),
        ("new Base(8) { int b = this.a + 1; int read() { return b; } }", 9),
        ("new Base(8) { int b; }", 8),
    ],
)
def test_anonymous_class_runs_the_superclass_constructor(creation: str, expected: int) -> None:
    outer = f"C{next(_CASES)}"
    result = translate_source_with_diagnostics(
        f"""class {outer} {{
            static class Base {{
                int a = 5;
                Base() {{ }}
                Base(int a) {{ this.a = a; }}
                int read() {{ return a; }}
            }}
            static int go() {{ Base p = {creation}; return p.read(); }}
        }}"""
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)[outer].go() == expected, result.source


def test_superclass_constructor_receives_the_outer_object() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            int base = 40;
            class Base { int a; Base(int n) { a = C.this.base + n; } }
            class Sub extends Base { int b = 1; Sub() { super(2); } }
            class Leaf extends Sub { int c = b + 1; }
            int go() { Leaf r = new Leaf(); return r.a + r.b + r.c; }
        }"""
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["C"]().go() == 45, result.source


def test_anonymous_interface_implementation_calls_no_superclass_constructor() -> None:
    source = translate_source_with_diagnostics(
        "class C { interface Task { int run(); }"
        " Task make() { return new Task() { int n = 1; public int run() { return n; } }; } }"
    ).source
    assert "super()" not in source


_HOOK = """
    static class Base {
        String seen = "";
        Base() { hook(); }
        void hook() { }
        void note(int count, String name) { seen = seen + count + name; }
    }
"""


@pytest.mark.parametrize(
    ("members", "expected"),
    [
        (
            'int count = size(); String name = "n" + size(); static int size() { return 2; }',
            "0null",
        ),
        ('final int count = 1; final String name = "n";', "1n"),
        ("int count = 1; String name = null;", "0null"),
    ],
)
@pytest.mark.parametrize("anonymous", [False, True])
def test_superclass_constructor_sees_defaults_of_initialized_fields(
    members: str, expected: str, anonymous: bool
) -> None:
    if anonymous and "static" in members:
        pytest.skip("Java 11 has no static methods in anonymous classes")
    body = f"{members} @Override void hook() {{ this.note(count, name); }}"
    create = f"new Base() {{ {body} }}" if anonymous else "new Sub()"
    nested = "" if anonymous else f"static class Sub extends Base {{ {body} }}"
    outer = f"C{next(_CASES)}"
    result = translate_source_with_diagnostics(
        f"class {outer} {{ {_HOOK} {nested}"
        f" static String go() {{ Base b = {create}; return b.seen; }} }}"
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)[outer].go() == expected, result.source


def test_initialized_field_has_no_default_if_the_superclass_cannot_read_it() -> None:
    source = translate_source_with_diagnostics(
        "class C { static class Base { int a = 1; } static class Sub extends Base { int b = 2; } }"
    ).source
    assert "self.b: int = 2" in source
    assert "self.b: int = 0" not in source


@pytest.mark.parametrize("body", ["", "synchronized int one() { return 1; }"])
def test_generated_constructor_keeps_the_superclass_call(body: str) -> None:
    result = translate_source_with_diagnostics(
        f"""class C {{
            int base = 40;
            class Base {{ int a; Base() {{ a = C.this.base + 1; }} }}
            class Sub extends Base {{ {body} }}
            int go() {{ return new Sub().a; }}
        }}"""
    )
    assert assert_module_executes(result.source)["C"]().go() == 41, result.source


def test_generated_lock_constructor_keeps_the_superclass_call() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            static class Base { int a = 3; }
            static class Sub extends Base { synchronized int read() { return a; } }
            static int go() { return new Sub().read(); }
        }"""
    )
    assert assert_module_executes(result.source)["C"].go() == 3, result.source


@pytest.mark.parametrize(
    ("constructor", "expected"),
    [
        ("Sub() { this.count = 1; }", "0null"),
        ("Sub() { super(); this.count = 1; this.name = null; }", "0null"),
        ("Sub(int count) { this.count = count; } Sub() { this(3); }", "0null"),
    ],
)
def test_superclass_constructor_sees_defaults_of_assigned_fields(
    constructor: str, expected: str
) -> None:
    outer = f"C{next(_CASES)}"
    result = translate_source_with_diagnostics(
        f"""class {outer} {{ {_HOOK}
            static class Sub extends Base {{
                int count; String name; {constructor}
                @Override void hook() {{ this.note(count, name); }}
            }}
            static String go() {{ return new Sub().seen; }}
        }}"""
    )
    assert assert_module_executes(result.source)[outer].go() == expected, result.source


@pytest.mark.parametrize(
    ("base", "sub", "hidden"),
    [
        ("int x = 5;", "int x; int read() { return x; }", True),
        ("private int x = 5;", "private int x = 1; int read() { return x; }", True),
        ("static int x = 5;", "int x = 1; int read() { return x; }", False),
        ("int y = 5;", "int x; int read() { return x; }", False),
        ("int x;", "int x;", False),
    ],
)
@pytest.mark.parametrize("anonymous", [False, True])
def test_field_that_hides_a_superclass_field_is_reported(
    base: str, sub: str, hidden: bool, anonymous: bool
) -> None:
    create = (
        f"Object o = new Base() {{ {sub} }};"
        if anonymous
        else f"}} static class Sub extends Base {{ {sub}"
    )
    result = translate_source_with_diagnostics(
        f"class C {{ static class Root {{ {base} }} static class Base extends Root {{ }}"
        f" void make() {{ {create} }} }}"
    )
    reasons = [item.reason for item in result.diagnostics.unhandled]
    assert any("hides" in reason for reason in reasons) is hidden, reasons


def test_superclass_with_the_same_simple_name_is_another_class() -> None:
    result = translate_source_with_diagnostics(
        """import com.example.Other;
        class C {
            static class Items extends Other.Items {
                int size = 1;
                int read() { return size; }
            }
        }"""
    )
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("final int n = -1;", "-1"),
        ("final int n = 1 + 2 * (3 - 1);", "5"),
        ("final int n = LIMIT + 1;", "10"),
        ("final int k = 4; final int n = k + 1;", "5"),
        ("final int n = true ? 6 : 7;", "6"),
        ("final long n = (long) 8;", "8"),
        ('final String n = "a" + "b";', "ab"),
        # Java reads these fields, so the method sees the default.
        ("final Integer n = 1;", "null"),
        ("final int n = three();", "0"),
        ("final int n = OPEN + 1;", "0"),
        ("int k = 4; final int n = k + 1;", "0"),
        ("int n = 1;", "0"),
    ],
)
@pytest.mark.parametrize("anonymous", [False, True])
def test_superclass_constructor_sees_constant_fields(
    field: str, expected: str, anonymous: bool
) -> None:
    if anonymous and any(name in field for name in ("LIMIT", "OPEN", "three")):
        pytest.skip("anonymous classes cannot read static members of the outer class yet (#986)")
    body = f"{field} @Override void hook() {{ this.seen = String.valueOf(n); }}"
    create = f"new Base() {{ {body} }}" if anonymous else "new Sub()"
    nested = "" if anonymous else f"static class Sub extends Base {{ Sub() {{ super(); }} {body} }}"
    outer = f"C{next(_CASES)}"
    result = translate_source_with_diagnostics(
        f"""class {outer} {{ {_HOOK} {nested}
            static final int LIMIT = 9; static int OPEN = 9;
            static int three() {{ return 3; }}
            static String go() {{ Base b = {create}; return b.seen; }} }}"""
    )
    assert assert_module_executes(result.source)[outer].go() == expected, result.source


@pytest.mark.parametrize(
    "constructor",
    [
        "super.dispatch();",
        "(this).dispatch();",
        "Base.this.dispatch();",
        "call(this);",
        "call(Base.this);",
        "Runnable r = this::dispatch; r.run();",
        "Runnable r = super::dispatch; r.run();",
        "Runnable r = () -> dispatch(); r.run();",
        "new Caller();",
        "this.new Caller();",
        "self = this; self.dispatch();",
    ],
)
@pytest.mark.parametrize("modifier", ["", "private "])
def test_every_way_to_the_overridden_method_gets_early_defaults(
    constructor: str, modifier: str
) -> None:
    source = translate_source_with_diagnostics(
        f"""class C {{
            static class Root {{ void dispatch() {{ hook(); }} void hook() {{ }} }}
            static class Base extends Root {{
                Root self;
                Base() {{ {constructor} }}
                class Caller {{ Caller() {{ dispatch(); }} }}
                static void call(Root r) {{ r.hook(); }}
            }}
            static class Sub extends Base {{
                {modifier}int count = 1;
                class Reader {{ int read() {{ return count; }} }}
                @Override void hook() {{ new Reader().read(); }}
            }}
        }}"""
    ).source
    sub = source[source.index("class Sub") :]
    assert sub.index("self.count: int = 0") < sub.index("super().__init__("), source


def test_superclass_constructor_reaches_a_hook_through_super() -> None:
    result = translate_source_with_diagnostics(
        """class SuperHook {
            static class Root { int seen = -1; void dispatch() { hook(); } void hook() { } }
            static class Base extends Root { Base() { super.dispatch(); } }
            static class Sub extends Base {
                int count = 1;
                @Override void hook() { this.seen = count; }
            }
            static int go() { return new Sub().seen; }
        }"""
    )
    assert assert_module_executes(result.source)["SuperHook"].go() == 0, result.source


def test_private_field_read_by_an_inner_class_gets_an_early_default() -> None:
    source = translate_source_with_diagnostics(
        """import com.example.Base;
        class Sub extends Base {
            private int count = 1;
            class Reader { int read() { return count; } }
            @Override void hook() { new Reader().read(); }
        }"""
    ).source
    assert "self.count: int = 0" in source


@pytest.mark.parametrize("modifier", ["static ", ""])
@pytest.mark.parametrize(
    ("subclass", "expected"),
    [
        ("class Sub extends Base { int own = this.v + 1; }", 4),
        ("class Sub extends Base { int own; Sub() { own = this.v + 1; } }", 4),
        ("class Sub extends Base { int own; Sub() { super(); own = this.v + 1; } }", 4),
        (
            "class Sub extends Base { int own; Sub() { this(2); } Sub(int k) { own = k * 3; } }",
            6,
        ),
    ],
)
def test_delegating_superclass_constructor_stays_in_its_class(
    subclass: str, expected: int, modifier: str
) -> None:
    """this(3) in Base means Base(int), also while Python creates a Sub."""
    outer = f"C{next(_CASES)}"
    use_outer = "" if modifier else f"int peek() {{ return {outer}.this.go(); }}"
    result = translate_source_with_diagnostics(
        f"""class {outer} {{
            {modifier}class Base {{
                int v; String log; {use_outer}
                Base() {{ this(3); log = "none"; }}
                Base(int v) {{ this.v = v; log = "int"; }}
                Base(String s, int... more) {{ this.v = more.length; log = s; }}
            }}
            {modifier}{subclass}
            int go() {{ return new Sub().own; }}
        }}"""
    )
    assert assert_module_executes(result.source)[outer]().go() == expected, result.source


def test_anonymous_class_captures_a_local_named_args() -> None:
    result = translate_source_with_diagnostics(
        """class CapturedArgs {
            static class Base { int v; Base(int v) { this.v = v; } int get() { return v; } }
            static int go() {
                int args = 7;
                return new Base(1) {
                    int value = args;
                    @Override int get() { return value; }
                }.get();
            }
        }"""
    )
    assert assert_module_executes(result.source)["CapturedArgs"].go() == 7, result.source


def test_delegation_uses_the_path_of_the_class_around_it() -> None:
    node = """static class Node {{
        int v; String s = "";
        Node() {{ this({0}); s = "set"; }}
        Node(int v) {{ this.v = v; }}
        Node(String s, int... more) {{ this.v = more.length; }}
    }}"""
    result = translate_source_with_diagnostics(
        f"""class SameName {{
            static class Left {{ {node.format(1)} }}
            static class Right {{ {node.format(2)} }}
            static int go() {{
                return new SameName.Left.Node().v * 10 + new SameName.Right.Node().v;
            }}
            static int local() {{ {node.format(3).removeprefix("static ")} return new Node().v; }}
        }}
        class Node {{ Node(int v) {{ throw new IllegalStateException(); }} }}"""
    )
    module = assert_module_executes(result.source)
    assert module["SameName"].go() == 12, result.source
    assert module["SameName"].local() == 3, result.source


def test_local_class_in_a_constructor_delegates_to_itself() -> None:
    result = translate_source_with_diagnostics(
        """class LocalInConstructor {
            int seen;
            LocalInConstructor() {
                class Local {
                    int v; String s = "";
                    Local() { this(3); this.v = this.v + 1; }
                    Local(int v) { this.v = v; }
                    Local(String s, int... more) { this.v = more.length; }
                }
                this.seen = new Local().v;
            }
        }"""
    )
    module = assert_module_executes(result.source)
    assert module["LocalInConstructor"]().seen == 4, result.source


@pytest.mark.parametrize(
    ("creation", "expected"),
    [
        ("new Base() { int b = 1; @Override int sum() { return this.b + 1; } }", 2),
        ("new Base(5) { int b = 1; @Override int sum() { return this.b + 1; } }", 2),
        ("new Base() { }", 40),
        ("new Base(5) { }", 45),
    ],
)
def test_anonymous_subclass_passes_on_the_outer_object(creation: str, expected: int) -> None:
    outer = f"C{next(_CASES)}"
    constructor = f"Base() {{ this.a = {outer}.this.n; }}"
    if "(5)" in creation:
        constructor = f"Base(int more) {{ this.a = {outer}.this.n + more; }}"
    result = translate_source_with_diagnostics(
        f"""class {outer} {{
            int n = 40;
            class Base {{
                int a;
                {constructor}
                int sum() {{ return a; }}
            }}
            int go() {{ return {creation}.sum(); }}
        }}"""
    )
    assert assert_module_executes(result.source)[outer]().go() == expected, result.source


@pytest.mark.parametrize(
    ("header", "base", "early"),
    [
        ("", "external.Base", True),
        ("import external.Base;", "Base", True),
        ("", "Quiet", False),
        ("", "Holder.Quiet", False),
    ],
)
@pytest.mark.parametrize("anonymous", [False, True])
def test_superclass_lookup_follows_java_scopes(
    header: str, base: str, early: bool, anonymous: bool
) -> None:
    """Only a superclass that the file really declares can prove that no hook runs."""
    body = "int count = 1; void hook() { System.out.println(count); }"
    user = (
        f"class User {{ Object make() {{ return new {base}() {{ {body} }}; }} }}"
        if anonymous
        else f"class User extends {base} {{ {body} }}"
    )
    source = translate_source_with_diagnostics(
        f"""{header}
        class Holder {{ static class Base {{ }} static class Quiet {{ }} }}
        class Quiet {{ }}
        {user}"""
    ).source
    assert ("self.count: int = 0" in source) is early, source


@pytest.mark.parametrize(
    ("superclass", "needs_outer"),
    [("Other.Base", False), ("Base", True), ("SiblingBase.Base", True)],
)
def test_outer_object_follows_the_real_superclass(superclass: str, needs_outer: bool) -> None:
    source = translate_source_with_diagnostics(
        f"""class Other {{ static class Base {{ }} }}
        class SiblingBase {{
            int n = 40;
            class Base {{ int a; Base() {{ this.a = SiblingBase.this.n; }} }}
            class Sub extends {superclass} {{ int b = 1; }}
        }}"""
    ).source
    sub = source[source.index("class Sub") :]
    assert ("_outer_self" in sub) is needs_outer, source
