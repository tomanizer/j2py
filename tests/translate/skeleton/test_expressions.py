"""Skeleton translator tests — expressions, literals, and calls."""

import subprocess
import sys
from pathlib import Path

import pytest

import j2py.translate.runtime.j2py_runtime as _j2py_runtime_module
from j2py.analyze.symbols import extract_symbols
from j2py.parse.java_ast import parse_file, parse_source
from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
from j2py.translate.expr.types import infer_expression_py_type
from j2py.translate.skeleton import translate_skeleton_with_diagnostics
from tests.translate.skeleton.helpers import (
    CFG,
    FIXTURES,
    assert_module_executes,
    assert_valid_python,
    translate_source,
    translate_source_with_diagnostics,
)

sys.modules.setdefault("j2py_runtime", _j2py_runtime_module)


def test_comments_and_dropped_annotations_do_not_reduce_coverage() -> None:
    result = translate_source_with_diagnostics(
        """
        /** Type docs are currently ignored outside class bodies. */
        public class Comments {
            /** Field docs. */
            private static String label = "x";

            // Method docs.
            @Override
            public String toString() {
                // Return docs.
                return label;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "# Field docs." in result.source
    assert "# Method docs." in result.source
    assert "# Return docs." in result.source
    assert "unsupported class member block_comment" not in result.source
    assert "unsupported class member line_comment" not in result.source
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        "preserved comment",
        "preserved comment",
        "dropped annotation @Override",
        "preserved comment",
    ]
    assert_valid_python(result.source)


def test_to_string_override_lowers_to_dunder_str_and_calls_use_str() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Label {
            private String value;

            public Label(String value) {
                this.value = value;
            }

            @Override
            public String toString() {
                return this.value;
            }

            public String describe(Label other) {
                return other.toString();
            }

            public String describeSelf() {
                return this.toString();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def __str__(self) -> str:" in result.source
    assert "def to_string(self) -> str:" in result.source
    assert "return self.to_string()" in result.source
    assert "return str(other)" in result.source
    assert "return str(self)" in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(result.source, namespace)
    label = namespace["Label"]("v1")
    other = namespace["Label"]("v2")
    assert str(label) == "v1"
    assert label.describe(other) == "v2"
    assert label.describe_self() == "v1"


def test_to_string_format_overload_and_static_utility_keep_regular_name() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Label {
            private String value;

            public Label(String value) {
                this.value = value;
            }

            public String toString() {
                return this.value;
            }

            public String toString(String prefix) {
                return prefix + this.value;
            }

            public static String toString(int value) {
                return Integer.toString(value);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def __str__(self) -> str:" in result.source
    assert "def to_string(" in result.source
    assert "return self.to_string()" in result.source
    assert "def to_string_static(value: int) -> str:" in result.source
    assert "return str(value)" in result.source
    assert_valid_python(result.source)


def test_unsupported_annotations_are_warnings_not_unhandled() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Annotated {
            @Custom
            public String name() {
                return "x";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        "unsupported annotation @Custom",
    ]
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_same_class_static_field_reads_are_qualified_in_methods() -> None:
    result = translate_source_with_diagnostics(
        """
        public class StaticFields {
            private static final int COUNT = 1;
            private static final int DOUBLE = COUNT + 1;

            public static int count() {
                return COUNT;
            }

            public int instanceCount() {
                return COUNT;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "    COUNT: int = 1" in result.source
    assert "    DOUBLE: int = _j2py_signed(COUNT + 1, 32)" in result.source
    assert "return StaticFields.COUNT" in result.source
    assert "return COUNT" not in result.source
    assert_valid_python(result.source)


def test_bitwise_comparison_operands_are_parenthesized() -> None:
    result = translate_source_with_diagnostics(
        """
        public class BitwiseComparisons {
            public static boolean any(Object left, Object middle, Object right) {
                return left != null | middle != null || right != null;
            }

            public static boolean anyParenthesized(Object left, Object middle, Object right) {
                return (left != null) | (middle != null) || right != null;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return (left is not None) | (middle is not None) or right is not None" in result.source
    assert (
        result.source.count(
            "return (left is not None) | (middle is not None) or right is not None",
        )
        == 2
    )
    assert_valid_python(result.source)


def test_generic_cast_to_translated_class_uses_string_target() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Casts<T> {
            public boolean same(Object obj) {
                Casts<?> other = (Casts<?>) obj;
                return other != null;
            }

            public Casts<T>[] array(Object obj) {
                return (Casts<T>[]) obj;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "other = cast('Casts[Any]', obj)" in result.source
    assert "return cast('list[Casts[T]]', obj)" in result.source
    assert_valid_python(result.source)


def test_char_arithmetic_wraps_operands_in_ord() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Chars {
            public char nextChar(char c) {
                return (char) (c + 1);
            }

            public int charCode(char c) {
                return c + 0;
            }

            public char toUpper(char c) {
                return (char) (c - 32);
            }

            public int distance(char a, char b) {
                return b - a;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "__j2py_todo__" not in result.source
    # char + int / char - int wrap the char operand in ord(); narrowing cast adds chr().
    assert "chr(int(ord(c) + 1) & 0xFFFF)" in result.source
    assert "return ord(c) + 0" in result.source
    assert "chr(int(ord(c) - 32) & 0xFFFF)" in result.source
    # char - char: both operands wrapped.
    assert "return ord(b) - ord(a)" in result.source
    assert all(
        "char arithmetic translated with ord()" in warning.reason
        for warning in result.diagnostics.warnings
    )
    assert_valid_python(result.source)


def test_char_arithmetic_runs_without_type_error() -> None:
    """Acceptance criterion: translated char arithmetic must not raise TypeError."""
    source, coverage = translate_source(
        """
        public class Chars {
            public char nextChar(char c) {
                return (char) (c + 1);
            }

            public int charCode(char c) {
                return c + 0;
            }

            public char toUpper(char c) {
                return (char) (c - 32);
            }
        }
        """,
    )

    assert coverage == 1.0
    namespace: dict[str, object] = {}
    exec(compile(source, "<chars>", "exec"), namespace)
    chars = namespace["Chars"]()  # type: ignore[operator]
    assert chars.next_char("a") == "b"
    assert chars.char_code("a") == 97
    assert chars.to_upper("a") == "A"


def test_static_standard_library_methods_translate_to_python_equivalents() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        public class StaticStdlib {
            public int absValue(int value) {
                return Math.abs(value);
            }

            public int maxValue(int left, int right) {
                return Math.max(left, right);
            }

            public int minValue(int left, int right) {
                return Math.min(left, right);
            }

            public double power(double base, double exponent) {
                return Math.pow(base, exponent);
            }

            public double rounded(double value) {
                return Math.round(value);
            }

            public double roots(double value) {
                return Math.sqrt(value) + Math.floor(value) + Math.ceil(value) + Math.log(value);
            }

            public double constants() {
                return Math.PI + Math.E;
            }

            public int parse(String value) {
                return Integer.parseInt(value);
            }

            public int parseRadix(String value) {
                return Integer.parseInt(value, 16);
            }

            public int integerValue(Object value) {
                return Integer.valueOf(value);
            }

            public String integerStrings(int value) {
                return Integer.toString(value)
                        + Integer.toBinaryString(value)
                        + Integer.toHexString(value);
            }

            public int maxInteger() {
                return Integer.MAX_VALUE;
            }

            public long longValue(String value) {
                return Long.parseLong(value);
            }

            public double doubleValue(String value) {
                return Double.parseDouble(value);
            }

            public String stringValue(Object value) {
                return String.valueOf(value);
            }

            public String formatted(String name, int count) {
                return String.format("%s:%d", name, count);
            }

            public List<String> asList(String first, String second) {
                return Arrays.asList(first, second);
            }

            public Object stream(List<String> values) {
                return Arrays.stream(values);
            }

            public List<String> immutable(List<String> values) {
                return Collections.unmodifiableList(values);
            }

            public boolean missing(Object value) {
                return Objects.isNull(value);
            }

            public boolean present(Object value) {
                return Objects.nonNull(value);
            }

            public Object required(Object value) {
                return Objects.requireNonNull(value);
            }

            public void sortValues(List<Integer> values) {
                Collections.sort(values);
                Collections.reverse(values);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "import math" in result.source
    expected_fragments = (
        "return abs(value)",
        "return max(left, right)",
        "return min(left, right)",
        "return pow(base, exponent)",
        "return math.floor(value + 0.5)",
        "return math.sqrt(value) + math.floor(value) + math.ceil(value) + math.log(value)",
        "return math.pi + math.e",
        "return int(value)",
        "return int(value, 16)",
        'return f"{_j2py_string_value(str(value))}'
        "{_j2py_string_value(format(value, 'b'))}"
        "{_j2py_string_value(format(value, 'x'))}\"",
        "return 2**31 - 1",
        "return float(value)",
        "from j2py_runtime import _j2py_string_value",
        "return _j2py_string_value(value)",
        'return "%s:%d" % (name, count)',
        "return [first, second]",
        "return iter(values)",
        "return values",
        "return value is None",
        "return value is not None",
        "values.sort()",
        "values.reverse()",
    )
    for fragment in expected_fragments:
        assert fragment in result.source
    for unresolved in (
        "Math.",
        "Integer.",
        "Long.",
        "Double.",
        "String.",
        "Collections.",
        "Arrays.",
        "Objects.",
    ):
        assert unresolved not in result.source
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        "Collections.unmodifiableList translated as original list; verify mutability",
    ]
    assert_valid_python(result.source)


def test_arrays_copy_of_range_lowers_to_slices() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Arrays;
        import static java.util.Arrays.copyOfRange;

        public class ArrayCopies {
            public String[] tail(String[] values, int start) {
                return Arrays.copyOfRange(values, start, values.length);
            }

            public String[] middle(String[] values, int start, int end) {
                return Arrays.copyOfRange(values, start, end);
            }

            public String[] head(String[] values, int end) {
                return Arrays.copyOfRange(values, 0, end);
            }

            public String[] whole(String[] values) {
                return copyOfRange(values, 0, values.length);
            }

            public String[] chosen(
                    boolean useLeft, String[] left, String[] right, int start, int end) {
                return Arrays.copyOfRange(useLeft ? left : right, start, end);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return values[start:_j2py_array_length(values)]" in result.source
    assert "return values[start:end]" in result.source
    assert "return values[:end]" in result.source
    assert "return values[:_j2py_array_length(values)]" in result.source
    assert "return (left if use_left else right)[start:end]" in result.source
    assert "copy_of_range" not in result.source
    assert "copyOfRange" not in result.source
    assert "Arrays." not in result.source
    assert_valid_python(result.source)

    from tests.equivalence.harness import load_translated_module

    copies = load_translated_module(result.source, "_ArrayCopies").ArrayCopies()
    assert copies.tail(["a", "b"], 1) == ["b"]
    with pytest.raises(AttributeError):
        copies.whole(None)


def test_arrays_copy_of_and_hash_code_lower_to_python() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Arrays;

        public class ArrayOps {
            public String[] grow(String[] values) {
                return Arrays.copyOf(values, values.length + 1);
            }

            public String[] clone(String[] values) {
                return Arrays.copyOf(values, values.length);
            }

            public int hash(String[] values) {
                return Arrays.hashCode(values);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert (
        "return (values[:(_j2py_len := _j2py_array_length(values) + 1)]"
        " + [None] * (_j2py_len - len(values)))" in result.source
    )
    assert (
        "return (values[:(_j2py_len := _j2py_array_length(values))]"
        " + [None] * (_j2py_len - len(values)))" in result.source
    )
    assert "return hash(tuple(values))" in result.source
    assert "Arrays." not in result.source
    assert_valid_python(result.source)


def test_receiverless_static_sibling_method_calls_are_class_qualified() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CharChecks {
            public static boolean isAlpha(char ch) {
                return isAlphaUpper(ch) || isAlphaLower(ch);
            }

            public static boolean isAlphaUpper(char ch) {
                return ch >= 'A' && ch <= 'Z';
            }

            public static boolean isAlphaLower(char ch) {
                return ch >= 'a' && ch <= 'z';
            }
        }
        """,
    )

    assert "return CharChecks.is_alpha_upper(ch) or CharChecks.is_alpha_lower(ch)" in (
        result.source
    )
    assert "return is_alpha_upper(ch) or is_alpha_lower(ch)" not in result.source
    assert result.coverage == 1.0
    assert_valid_python(result.source)


def test_receiverless_static_calls_qualify_enclosing_class_from_nested_type() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Outer {
            public static int base(int value) {
                return value + 1;
            }

            public static class Inner {
                public static int run(int value) {
                    return base(value);
                }
            }
        }
        """,
    )

    assert "return Outer.base(value)" in result.source
    assert "return base(value)" not in result.source
    assert_valid_python(result.source)


def test_receiverless_static_calls_qualify_inherited_methods() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Base {
            public static int bump(int value) {
                return value + 1;
            }
        }

        public class Child extends Base {
            public static int run(int value) {
                return bump(value);
            }
        }
        """,
    )

    assert "return Base.bump(value)" in result.source
    assert "return bump(value)" not in result.source
    assert_valid_python(result.source)


def test_character_case_apis_on_int_code_points_lower_to_chr_ord() -> None:
    python_source, coverage = translate_source(
        """
        public class CodePointCase {
            public boolean upper(int codePoint) {
                return Character.isUpperCase(codePoint);
            }

            public boolean lower(int codePoint) {
                return Character.isLowerCase(codePoint);
            }

            public boolean title(int codePoint) {
                return Character.isTitleCase(codePoint);
            }

            public boolean whitespace(int codePoint) {
                return Character.isWhitespace(codePoint);
            }

            public int toLower(int codePoint) {
                return Character.toLowerCase(codePoint);
            }

            public int toUpper(int codePoint) {
                return Character.toUpperCase(codePoint);
            }

            public int toTitle(int codePoint) {
                return Character.toTitleCase(codePoint);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "chr(code_point).isupper()" in python_source
    assert "chr(code_point).islower()" in python_source
    assert "chr(code_point).isspace()" in python_source
    assert "ord(chr(code_point).lower())" in python_source
    assert "ord(chr(code_point).upper())" in python_source
    assert "ord(chr(code_point).title()[0])" in python_source
    assert_valid_python(python_source)
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<code-point-case>", "exec"), namespace)
    case = namespace["CodePointCase"]()
    assert case.upper(ord("A")) is True  # type: ignore[attr-defined]
    assert case.lower(ord("a")) is True  # type: ignore[attr-defined]
    assert case.whitespace(ord(" ")) is True  # type: ignore[attr-defined]
    assert case.to_lower(ord("A")) == ord("a")  # type: ignore[attr-defined]
    assert case.to_upper(ord("a")) == ord("A")  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("return Math.abs(left);", "return abs(left)"),
        ("return Math.max(left, right);", "return max(left, right)"),
        ("return Math.min(left, right);", "return min(left, right)"),
        ("return Math.pow(base, exponent);", "return pow(base, exponent)"),
        ("return Math.sqrt(base);", "return math.sqrt(base)"),
        ("return Math.floor(base);", "return math.floor(base)"),
        ("return Math.ceil(base);", "return math.ceil(base)"),
        ("return Math.round(base);", "return math.floor(base + 0.5)"),
        ("return Math.log(base);", "return math.log(base)"),
        ("return Math.PI;", "return math.pi"),
        ("return Math.E;", "return math.e"),
        ("return Integer.parseInt(text);", "return int(text)"),
        ("return Integer.parseInt(text, 16);", "return int(text, 16)"),
        ("return Integer.valueOf(value);", "return int(value)"),
        ("return Integer.toString(left);", "return str(left)"),
        ("return Integer.toBinaryString(left);", "return format(left, 'b')"),
        ("return Integer.toHexString(left);", "return format(left, 'x')"),
        ("return Integer.MAX_VALUE;", "return 2**31 - 1"),
        ("return Character.valueOf(ch);", "return ch"),
        ("return Character.toString(ch);", "return str(ch)"),
        ("return Character.toLowerCase(left);", "return ord(chr(left).lower())"),
        ("return Long.parseLong(text);", "return int(text)"),
        ("return Double.parseDouble(text);", "return float(text)"),
        ("return String.valueOf(value);", "return _j2py_string_value(value)"),
        ('return String.format("%s:%d", name, left);', 'return "%s:%d" % (name, left)'),
        ('return String.format("%,d", left);', 'return "%d" % left'),
        ('return String.format("%,.2f", base);', 'return "%.2f" % base'),
        (
            'return String.format(Locale.US, "%s:%d", name, left);',
            'return "%s:%d" % (name, left)',
        ),
        (
            'return String.format(Locale.US, "index %,d", left);',
            'return "index %d" % left',
        ),
        ("Collections.sort(values); return null;", "values.sort()"),
        ("Collections.reverse(values); return null;", "values.reverse()"),
        ("return Collections.unmodifiableList(values);", "return values"),
        ("return Arrays.asList(left, right);", "return [left, right]"),
        ("return Arrays.stream(values);", "return iter(values)"),
        ("return Objects.requireNonNull(value);", "return value"),
        ("return Objects.isNull(value);", "return value is None"),
        ("return Objects.nonNull(value);", "return value is not None"),
    ],
)
def test_static_standard_library_mapping_cases(body: str, expected: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        import java.util.Locale;

        public class StaticStdlibCase {{
            public Object value(
                    Object value,
                    int left,
                    int right,
                    double base,
                    double exponent,
                    String text,
                    String name,
                    List<Integer> values) {{
                {body}
            }}
        }}
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert expected in result.source
    assert_valid_python(result.source)


def test_character_char_value_lowers_to_python_str_identity() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Characters {
            public char unwrap(Character ch) {
                return ch.charValue();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return ch" in result.source
    assert ".char_value()" not in result.source
    assert_valid_python(result.source)


def test_user_defined_char_value_method_remains_normal_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Probe {
            static class Token {
                public int charValue() {
                    return 7;
                }
            }

            public int read(Token token) {
                return token.charValue();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def char_value(self) -> int:" in result.source
    assert "return token.char_value()" in result.source
    assert "return token\n" not in result.source
    assert_valid_python(result.source)


def test_equals_ignore_case_wraps_complex_argument_before_lower_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Strings {
            public boolean matches(String value, String prefix, String suffix) {
                return value.equalsIgnoreCase(prefix + suffix);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert (
        'return value.lower() == (f"{_j2py_string_value(prefix)}'
        '{_j2py_string_value(suffix)}").lower()' in result.source
    )
    assert_valid_python(result.source)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('return value.toString("debug");', 'return value.to_string("debug")'),
        ('return value.hashCode("debug");', 'return value.hash_code("debug")'),
        ("return value.equals();", "return value.equals()"),
        ("return value.equalsIgnoreCase();", "return value.equals_ignore_case()"),
        ('return value.charAt(0, "extra");', 'return value.char_at(0, "extra")'),
    ],
)
def test_jdk_instance_mappings_fall_back_for_unexpected_arity(
    body: str,
    expected: str,
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        public class InstanceArityFallback {{
            public Object value(String value) {{
                {body}
            }}
        }}
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert expected in result.source
    assert_valid_python(result.source)


def test_unknown_static_import_emits_qualified_fallback_and_warning() -> None:
    result = translate_source_with_diagnostics(
        """
        import static com.example.Helpers.magic;

        public class StaticImports {
            public int apply(int value) {
                return magic(value);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "# TODO(j2py): static import" not in result.source
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        (
            "static import com.example.Helpers.magic emitted as qualified fallback; "
            "verify external member semantics"
        ),
    ]
    assert any(
        item.reason == "bound explicit static import fallback com.example.Helpers.magic"
        for item in result.diagnostics.handled
    )
    assert "return Helpers.magic(value)" in result.source
    assert_valid_python(result.source)


def test_unknown_static_field_import_emits_qualified_identifier() -> None:
    result = translate_source_with_diagnostics(
        """
        import static com.example.BoundType.CLOSED;

        public class StaticField {
            public boolean check(Object x) {
                return x == CLOSED;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "# TODO(j2py): static import" not in result.source
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        (
            "static import com.example.BoundType.CLOSED emitted as qualified fallback; "
            "verify external member semantics"
        ),
    ]
    assert "BoundType.CLOSED" in result.source
    assert "x == BoundType.CLOSED" in result.source or "== BoundType.CLOSED" in result.source
    assert_valid_python(result.source)


def test_static_field_alias_currently_precedes_local_shadowing() -> None:
    result = translate_source_with_diagnostics(
        """
        import static java.lang.Math.PI;

        public class StaticImportAliasPrecedence {
            public double value() {
                double PI = 1.0;
                return PI;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "PI = 1.0" in result.source
    assert "return math.pi" in result.source
    assert "return PI" not in result.source
    assert_valid_python(result.source)


@pytest.mark.parametrize(
    ("static_import", "body", "expected"),
    [
        (
            "import static com.google.common.base.Preconditions.checkNotNull;",
            "return checkNotNull(value);",
            "return value",
        ),
        (
            "import static java.util.Objects.requireNonNull;",
            "return requireNonNull(value);",
            "return value",
        ),
        (
            "import static com.google.common.base.Preconditions.checkNotNull;",
            "this.value = checkNotNull(value);",
            "self.value = value",
        ),
        (
            "import static com.google.common.base.Preconditions.checkState;",
            'checkState(canRemove, "message");',
            'assert can_remove, "message"',
        ),
        (
            "import static com.google.common.base.Preconditions.checkArgument;",
            "checkArgument(size >= 0);",
            "assert size >= 0",
        ),
        (
            "import static com.google.common.base.Preconditions.checkElementIndex;",
            "return checkElementIndex(size, values.length);",
            "return size",
        ),
        (
            "import static com.google.common.base.Preconditions.checkPositionIndex;",
            "return checkPositionIndex(size, values.length);",
            "return size",
        ),
        (
            "import static com.google.common.base.Preconditions.checkPositionIndexes;",
            "checkPositionIndexes(0, size, values.length);",
            "assert 0 <= 0 <= size <= _j2py_array_length(values)",
        ),
        (
            "import static com.google.common.collect.CollectPreconditions.checkNonnegative;",
            'return checkNonnegative(size, "size");',
            "return size",
        ),
        (
            "import static com.google.common.collect.CollectPreconditions.checkEntryNotNull;",
            "checkEntryNotNull(value, values);",
            "assert value is not None and values is not None",
        ),
        (
            "import static com.google.common.base.Preconditions.checkState;",
            'checkState(index >= 0, "index %s out of range", index);',
            'assert index >= 0, "index %s out of range" % index',
        ),
    ],
)
def test_known_static_import_allowlist_cases(
    static_import: str,
    body: str,
    expected: str,
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        {static_import}

        public class StaticImportAllowlist {{
            private Object value;

            public Object apply(Object value, Object[] values, boolean can_remove, int size) {{
                {body}
            }}
        }}
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert expected in result.source
    assert "# TODO(j2py): static import" not in result.source
    assert_valid_python(result.source)


def test_character_static_import_lowers_is_letter() -> None:
    result = translate_source_with_diagnostics(
        """
        import static java.lang.Character.isLetter;

        public class PathSegmentCheck {
            public boolean isNameStart(char ch) {
                return isLetter(ch);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return (len(ch) == 1 and ch.isalpha())" in result.source
    assert "# TODO(j2py): static import" not in result.source
    assert_valid_python(result.source)


def test_double_quote_character_literal_is_escaped_python_string() -> None:
    result = translate_source_with_diagnostics(
        """
        public class QuoteLiterals {
            private static final char DOUBLE_QUOTE = '"';

            public char quote() {
                return '"';
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert 'DOUBLE_QUOTE: str = "\\""' in result.source
    assert 'return "\\""' in result.source
    assert '""""' not in result.source
    assert_valid_python(result.source)


def test_objects_static_import_lowers_is_null() -> None:
    result = translate_source_with_diagnostics(
        """
        import static java.util.Objects.isNull;

        public class NullCheck {
            public boolean missing(Object value) {
                return isNull(value);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return value is None" in result.source
    assert "# TODO(j2py): static import" not in result.source
    assert_valid_python(result.source)


def test_static_imports_resolve_inside_non_class_type_contexts_and_overloads() -> None:
    result = translate_source_with_diagnostics(
        """
        import static java.lang.Integer.MAX_VALUE;
        import static java.lang.Math.PI;
        import static java.lang.Math.sqrt;

        interface StaticImportInterface {
            default double circumference(double radius) {
                return 2 * PI * radius;
            }

            static double root(double value) {
                return sqrt(value);
            }
        }

        enum StaticImportEnum {
            ONE(PI);

            private final double value;

            StaticImportEnum(double value) {
                this.value = value;
            }

            public double limit() {
                return PI;
            }
        }

        @interface StaticImportAnnotation {
            int value() default MAX_VALUE;
        }

        class StaticImportOverload {
            public double value() {
                return PI;
            }

            public double value(int ignored) {
                return PI;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return 2 * math.pi * radius" in result.source
    assert "return math.sqrt(value)" in result.source
    assert "ONE = math.pi" in result.source
    assert "return math.pi" in result.source
    assert "value: int = 2**31 - 1" in result.source
    assert "return pi" not in result.source
    assert_valid_python(result.source)


def test_char_comparison_is_not_rewritten() -> None:
    """Single-char str comparison matches Java numeric char ordering; leave it alone."""
    source, coverage = translate_source(
        """
        public class Chars {
            public boolean isUpper(char c) {
                return c >= 'A' && c <= 'Z';
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "ord(" not in source
    assert 'c >= "A"' in source
    assert 'c <= "Z"' in source


def test_char_comparison_with_numeric_wraps_in_ord() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Chars {
            public boolean isControl(char c) {
                return c < 32;
            }

            public boolean isZero(Character c) {
                return c == 0;
            }

            public boolean isNull(Character c) {
                return c == null;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return ord(c) < 32" in result.source
    assert "return ord(c) == 0" in result.source
    assert "return c is None" in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_char_numeric_comparison_runs_without_type_error() -> None:
    source, coverage = translate_source(
        """
        public class Chars {
            public boolean isControl(char c) {
                return c < 32;
            }

            public boolean isZero(Character c) {
                return c == 0;
            }
        }
        """,
    )

    assert coverage == 1.0
    namespace: dict[str, object] = {}
    exec(compile(source, "<chars>", "exec"), namespace)
    chars = namespace["Chars"]()  # type: ignore[operator]
    assert chars.is_control("\n") is True
    assert chars.is_control("A") is False
    assert chars.is_zero("\x00") is True
    assert chars.is_zero("A") is False


def test_compound_assignment_translates() -> None:
    python_source, coverage = translate_source(
        """
        public class Acc {
            private int count;

            public Acc(int count) {
                this.count = count;
            }

            public void inc(int delta) {
                count += delta;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "self.count += delta" in python_source
    assert "self.count = delta" not in python_source
    assert_valid_python(python_source)


def test_prefix_and_postfix_updates_translate() -> None:
    python_source, coverage = translate_source(
        """
        public class Updates {
            public int apply(int value) {
                ++value;
                value++;
                --value;
                value--;
                return value;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert python_source.count("value += 1") == 2
    assert python_source.count("value -= 1") == 2
    assert "unsupported update operator" not in python_source
    assert_valid_python(python_source)


def test_update_expression_operator_search_ignores_comment_tokens() -> None:
    python_source, coverage = translate_source(
        """
        public class Updates {
            public int apply(int value) {
                /* prefix marker */ ++value;
                value /* postfix marker */ ++;
                return value;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert python_source.count("value += 1") == 2
    assert "unsupported update operator" not in python_source
    assert_valid_python(python_source)


def test_unary_expression_operator_search_ignores_comment_tokens() -> None:
    from j2py.translate.expr.facade import translate_expression

    parsed = parse_source(
        """
        public class UnaryComments {
            public boolean apply(boolean ready) {
                return /* invert */ !ready;
            }
        }
        """,
    )
    unary = next(parsed.root.find_all("unary_expression"))
    ctx = TranslationContext(cfg=CFG, diagnostics=TranslationDiagnostics())

    assert translate_expression(unary, ctx) == "not ready"
    assert not ctx.diagnostics.unhandled


def test_varargs_parameter_with_inline_comment_keeps_element_type() -> None:
    python_source, coverage = translate_source(
        """
        public class VarargsComments {
            public void names(/* caller labels */ String... labels) {
                System.out.println(labels.length);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def names(self, *labels: str) -> None:" in python_source
    assert "block_comment" not in python_source
    assert_valid_python(python_source)


def test_varargs_parameter_normalizes_to_mutable_list() -> None:
    python_source, coverage = translate_source(
        """
        public class VarargsMutation {
            public static String first(String... values) {
                values[0] = String.valueOf((Object) null);
                return values[0];
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "from j2py_runtime import _j2py_array_get, _j2py_null_varargs" in python_source
    assert "values[0] is _j2py_null_varargs" in python_source
    assert "values[0] is None" not in python_source
    assert "values = list(values[0])" in python_source
    assert "values = list(values)" in python_source
    assert "values = tuple" not in python_source
    assert "_j2py_string_value" in python_source
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<translated>", "exec"), namespace)
    translated = namespace["VarargsMutation"]
    assert translated.first("x") == "null"  # type: ignore[attr-defined]
    assert translated.first(None) == "null"  # type: ignore[attr-defined]
    assert translated.first(["x"]) == "null"  # type: ignore[attr-defined]


def test_string_format_spreads_varargs_parameter_after_list_normalization() -> None:
    python_source, coverage = translate_source(
        """
        public class FormatSpread {
            public static String format(String pattern, Object... args) {
                return String.format(pattern, args);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "args = list(args)" in python_source
    assert "return pattern % tuple(args)" in python_source
    namespace: dict[str, object] = {}
    exec(compile(python_source, "<translated>", "exec"), namespace)
    translated = namespace["FormatSpread"]
    assert translated.format_("%s:%d", "n", 3) == "n:3"  # type: ignore[attr-defined]


def test_hex_literals_inline_argument_comments_and_primitive_class_literals_translate() -> None:
    python_source, coverage = translate_source(
        """
        public class LowRisk {
            public Class<?> primitive() {
                return boolean.class;
            }

            public int mask() {
                return 0xFF;
            }

            public int longMask() {
                return 0xFFFFL;
            }

            public int octal() {
                return 0777;
            }

            public int underscoredOctal() {
                return 077_7;
            }

            public LowRisk() {
                super(/* latest api = */ 0x09);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return bool" in python_source
    assert "return 0xFF" in python_source
    assert "return 0xFFFF" in python_source
    assert "return 0o777" in python_source
    assert "return 0o77_7" in python_source
    assert "super().__init__(0x09)" in python_source
    assert "__j2py_todo__" not in python_source
    assert "unsupported expression block_comment" not in python_source
    assert_valid_python(python_source)


def test_array_type_class_literals_translate_to_runtime_comparable_types() -> None:
    result = translate_source_with_diagnostics(
        """
        public class ArrayTypeClassLiteral {
            public Class<?> primitive() {
                return boolean[].class;
            }

            public boolean isPrimitiveBooleanArray(Class<?> candidate) {
                return candidate == boolean[].class;
            }

            public boolean isStringArray(Class<?> candidate) {
                return candidate == String[].class;
            }

            public boolean isQualifiedStringArray(Class<?> candidate) {
                return candidate == java.lang.String[].class;
            }

            public boolean isPrimitiveIntMatrix(Class<?> candidate) {
                return candidate == int[][].class;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return list[bool]" in result.source
    assert "return candidate == list[bool]" in result.source
    assert "return candidate == list[str]" in result.source
    assert "return candidate == list[list[int]]" in result.source
    assert "java.lang.String" not in result.source
    assert not result.diagnostics.unhandled
    assert "__j2py_todo__" not in result.source
    assert_valid_python(result.source)

    namespace: dict[str, object] = {}
    exec(result.source, namespace)
    translated_class = namespace["ArrayTypeClassLiteral"]
    instance = translated_class()
    assert instance.primitive() == list[bool]
    assert instance.is_primitive_boolean_array(list[bool]) is True
    assert instance.is_primitive_boolean_array(list[int]) is False
    assert instance.is_string_array(list[str]) is True
    assert instance.is_qualified_string_array(list[str]) is True
    assert instance.is_primitive_int_matrix(list[list[int]]) is True


def test_get_class_nested_receiver_compares_the_exact_runtime_type() -> None:
    result = translate_source_with_diagnostics(
        """
        class Cache {
            static final class Key {
                boolean accepts(Object obj) {
                    if (this == obj) return true;
                    if (obj == null) return false;
                    if (getClass() != obj.getClass()) return false;
                    return true;
                }
                boolean same(Key other) { return this.getClass() == other.getClass(); }
            }
        }
        """
    )
    assert not result.diagnostics.unhandled
    cache = assert_module_executes(result.source)["Cache"]
    key = cache.Key()
    assert key.accepts(key) is True
    assert key.accepts(cache.Key()) is True
    assert key.accepts(None) is False
    assert key.accepts(cache()) is False
    assert key.same(cache.Key()) is True
    with pytest.raises(AttributeError):
        key.same(None)


def test_get_class_concrete_receiver_against_a_generic_base() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Supplier;
        class Factory implements Supplier<String> {
            public String get() { return "x"; }
            boolean canUseFor(Supplier<?> other) {
                return other.getClass() == getClass();
            }
        }
        """
    )
    assert not result.diagnostics.unhandled
    factory = assert_module_executes(result.source)["Factory"]

    class Child(factory):
        pass

    assert factory().can_use_for(factory()) is True
    assert factory().can_use_for(Child()) is False
    assert Child().can_use_for(factory()) is False
    assert Child().can_use_for(Child()) is True
    with pytest.raises(AttributeError):
        factory().can_use_for(None)


def test_get_class_character_sequence_fields_keep_distinct_implementations() -> None:
    result = translate_source_with_diagnostics(
        """
        class Formatter {
            static class Token {
                private final CharSequence value;
                Token(CharSequence value) { this.value = value; }
                boolean different(Token other) {
                    return this.value.getClass() != other.value.getClass();
                }
            }
        }
        """
    )
    assert not result.diagnostics.unhandled
    token = assert_module_executes(result.source)["Formatter"].Token
    text = token("x")
    buffer = token(_j2py_runtime_module.StringBuilder().append("x"))
    assert text.different(token("y")) is False
    assert buffer.different(token(_j2py_runtime_module.StringBuilder())) is False
    assert text.different(buffer) is True
    assert buffer.different(text) is True
    with pytest.raises(AttributeError):
        text.different(token(None))


@pytest.mark.parametrize(
    "declaration",
    [
        """class C { static <CharSequence> boolean same(CharSequence a, CharSequence b) {
            return a.getClass() == b.getClass();
        }}""",
        """class C { static boolean same(CharSequence a, Object b) {
            return a.getClass() == b.getClass();
        }}""",
        """class C { static boolean exact(CharSequence a) {
            return a.getClass() == CharSequence.class;
        }}""",
        """enum CharSequence { NORMAL, SPECIAL {} }
           class C { static boolean same(CharSequence a, CharSequence b) {
               return a.getClass() == b.getClass();
           }}""",
        """enum Character { NORMAL, SPECIAL {} }
           class C { static boolean same(Character a, Character b) {
               return a.getClass() == b.getClass();
           }}""",
        """class C { boolean same(Class<?> other) { return getClass() == other; } }""",
    ],
)
def test_get_class_does_not_guess_interface_or_erased_class_tokens(declaration: str) -> None:
    result = translate_source_with_diagnostics(declaration)
    assert any("getClass" in gap.reason for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize("error", [AttributeError, ValueError])
def test_get_class_string_comparison_checks_each_receiver(error: type[Exception]) -> None:
    cfg = CFG
    if error is ValueError:
        cfg = CFG.model_copy(
            update={"exception_map": {"java.lang.NullPointerException": "ValueError"}}
        )
    result = translate_source_with_diagnostics(
        """
        class Probe {
            static boolean same(String a, java.lang.String b) {
                return (a.getClass()) == b.getClass(/* no arguments */);
            }
            static boolean different(String a, String b) {
                return a.getClass() != b.getClass();
            }
            static boolean exact(String value) { return String.class == value.getClass(); }
            static boolean present(Object value) { return value.getClass() != null; }
            static boolean guarded(String value) {
                return value != null && value.getClass() == java.lang.String.class;
            }
        }
        """,
        cfg,
    )
    assert not result.diagnostics.unhandled
    probe = assert_module_executes(result.source)["Probe"]
    assert probe.same("a", "") is True
    assert probe.different("a", "") is False
    assert probe.exact("text") is True
    assert probe.present("text") is True
    assert probe.guarded("text") is True
    assert probe.guarded(None) is False
    with pytest.raises(error):
        probe.same(None, "b")
    with pytest.raises(error):
        probe.different("a", None)
    with pytest.raises(error):
        probe.exact(None)
    with pytest.raises(error):
        probe.present(None)


def test_get_class_project_type_is_exact_including_implicit_this() -> None:
    result = translate_source_with_diagnostics(
        """
        class Widget {
            boolean same(Object other) {
                return other != null && other.getClass() == getClass();
            }
            boolean different(Widget other) { return this.getClass() != other.getClass(); }
            static boolean exact(Object value) { return value.getClass() == Widget.class; }
        }
        """
    )
    assert not result.diagnostics.unhandled
    widget = assert_module_executes(result.source)["Widget"]

    class Meta(type):
        def __eq__(self, other):
            raise AssertionError("class comparison called Python equality")

        __ne__ = __eq__

    class Child(widget, metaclass=Meta):
        pass

    assert widget().same(widget()) is True
    assert widget().same(Child()) is False
    assert Child().same(Child()) is True
    assert Child().different(widget()) is True
    assert widget().same(None) is False
    assert widget.exact(widget()) is True
    assert widget.exact(Child()) is False
    with pytest.raises(AttributeError):
        widget.exact(None)


def test_get_class_literals_respect_declared_types_and_known_wrappers() -> None:
    result = translate_source_with_diagnostics(
        """
        class Outer {
            static class String {}
            static boolean nested(Object item) { return String.class == item.getClass(); }
            static boolean box(Integer value) { return value.getClass() == Integer.class; }
            static boolean text(java.lang.String value) {
                return value.getClass() == java.lang.String.class;
            }
        }
        """
    )
    assert not result.diagnostics.unhandled
    outer = assert_module_executes(result.source)["Outer"]
    assert outer.nested(outer.String()) is True
    assert outer.nested("x") is False
    assert outer.box(7) is True
    assert outer.text("x") is True


def test_get_class_reference_guard_uses_identity_for_this() -> None:
    result = translate_source_with_diagnostics(
        """
        class Widget {
            boolean same(Object other) { return other == this; }
            boolean different(Object other) { return (this) != other; }
        }
        """
    )
    widget = assert_module_executes(result.source)["Widget"]()

    class Pretender:
        def __eq__(self, other):
            raise AssertionError("reference comparison called Python equality")

    assert widget.same(widget) is True
    assert widget.same(Pretender()) is False
    assert widget.different(Pretender()) is True


@pytest.mark.parametrize(
    "comparison",
    [
        "(other.getClass() == getClass()) == expected",
        "expected == (this.getClass() == other.getClass())",
        "(this == other) == expected",
        "(getClass() == other.getClass()) != !expected",
        "(this == other) != !expected",
    ],
)
def test_get_class_reference_comparisons_keep_boolean_grouping(comparison: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        class Widget {{
            boolean agrees(Object other, boolean expected) {{ return {comparison}; }}
        }}
        """
    )
    assert not result.diagnostics.unhandled
    widget = assert_module_executes(result.source)["Widget"]()
    assert widget.agrees(widget, True) is True
    assert widget.agrees("other", False) is True
    assert widget.agrees(widget, False) is False


def test_get_class_checks_left_before_hoisted_right_receiver() -> None:
    result = translate_source_with_diagnostics(
        """
        class Probe {
            int index = 0;
            String first(String value) { index++; return value; }
            boolean same(String value, String[] rest) {
                return first(value).getClass() == rest[index++].getClass();
            }
        }
        """
    )
    assert not result.diagnostics.unhandled
    probe = assert_module_executes(result.source)["Probe"]()
    assert probe.same("left", [None, "right"]) is True
    assert probe.index == 2
    probe.index = 0
    with pytest.raises(AttributeError):
        probe.same(None, [])
    assert probe.index == 1
    probe.index = 0
    with pytest.raises(AttributeError):
        probe.same("left", ["wrong index", None])
    assert probe.index == 2


@pytest.mark.parametrize(
    ("parameters", "right", "args"),
    [
        ("Object a, Object b", "b.getClass()", (1, 1)),
        # Widen one receiver so the class tokens are comparable in Java.
        ("Integer a, Long b", "((Number) b).getClass()", (1, 1)),
        ("String a, Object b", "b.getClass()", ("x", "x")),
        ("Object a", "String.class", ("x",)),
        ("Object[] a, String[] b", "b.getClass()", ([], [])),
        ("Object a, Class<?> b", "b", (1, int)),
    ],
)
def test_get_class_comparison_reports_erased_identity(
    parameters: str, right: str, args: tuple[object, ...]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        class Probe {{
            static boolean same({parameters}) {{ return a.getClass() == {right}; }}
        }}
        """
    )
    assert result.coverage < 1
    assert any("getClass" in gap.reason for gap in result.diagnostics.unhandled)
    probe = assert_module_executes(result.source)["Probe"]
    with pytest.raises(NotImplementedError, match="untranslated Java construct"):
        probe.same(*args)


@pytest.mark.parametrize(
    "declaration",
    [
        """class C { static class Token {}
               static <Token> boolean same(Token a, Object b) {
                   return a.getClass() == b.getClass();
               }
           }""",
        """class Other { static class Object {} }
           class C { static boolean same(Object a, Object b) {
               return a.getClass() == b.getClass();
           }}""",
        """class C { static <Character> boolean same(Character a, Character b) {
               return a.getClass() == b.getClass();
           }}""",
        """enum Mode { NORMAL, SPECIAL {} }
           class C { static boolean same(Mode x) { return x.getClass() == Mode.class; } }""",
    ],
)
def test_get_class_cannot_prove_erased_types_from_name_alone(declaration: str) -> None:
    result = translate_source_with_diagnostics(declaration)
    assert any("getClass" in gap.reason for gap in result.diagnostics.unhandled)


def test_get_class_overload_with_arguments_remains_a_project_call() -> None:
    result = translate_source_with_diagnostics(
        """
        class Widget {
            int getClass(int code) { return code; }
            boolean check() { return getClass(2) == 2; }
        }
        """
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["Widget"]().check() is True


def test_nested_type_class_literals_are_enclosing_qualified() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Outer {
            enum Color { RED, GREEN, BLUE }
            static class Inner {}

            Class<?> nestedEnum() {
                return Color.class;
            }

            Class<?> nestedClass() {
                return Inner.class;
            }

            Class<?> self() {
                return Outer.class;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    # Nested-type class literals must be qualified through the enclosing class;
    # the bare name is undefined inside a method body at runtime.
    assert "return Outer.Color" in result.source
    assert "return Outer.Inner" in result.source
    assert "return Outer\n" in result.source
    assert "__j2py_todo__" not in result.source
    assert_valid_python(result.source)

    namespace: dict[str, object] = {}
    exec(result.source, namespace)
    outer = namespace["Outer"]
    instance = outer()
    assert instance.nested_enum() is outer.Color
    assert instance.nested_class() is outer.Inner
    assert instance.self() is outer


def test_text_block_string_literal_translates_to_python_triple_quoted_string() -> None:
    python_source, coverage = translate_source(
        '''
        public class TextBlocks {
            public String message() {
                return """
                    alpha\\s
                    beta\\
                    gamma
                    """;
            }
        }
        ''',
    )

    assert coverage == 1.0
    assert 'return """alpha \nbetagamma\n"""' in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_sized_array_creation_uses_java_default_values() -> None:
    python_source, coverage = translate_source(
        """
        public class Arrays {
            public boolean[] flags(int size) {
                return new boolean[size];
            }

            public double[] values(int size) {
                return new double[size];
            }

            public char[] chars(int size) {
                return new char[size];
            }

            public String[] names(int size) {
                return new String[size];
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return [False] * size" in python_source
    assert "return [0.0] * size" in python_source
    assert 'return ["\\0"] * size' in python_source
    assert "return [None] * size" in python_source
    assert_valid_python(python_source)


def test_sized_array_creation_parenthesizes_non_atomic_sizes() -> None:
    python_source, coverage = translate_source(
        """
        public class Arrays {
            public byte[] decoded(byte[] data) {
                return new byte[data.length >> 1];
            }

            public char[] doubled(int size) {
                return new char[size << 1];
            }

            public int[] combined(int left, int right) {
                return new int[left + right];
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return [0] * (_j2py_array_length(data) >> 1)" in python_source
    assert 'return ["\\0"] * (size << 1)' in python_source
    assert "return [0] * _j2py_signed(left + right, 32)" in python_source
    assert_valid_python(python_source)


def test_multidimensional_array_creation_uses_nested_allocations() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Arrays {
            public int[][] matrix(int rows, int cols) {
                return new int[rows][cols];
            }

            public boolean[][] flags(int rows, int cols) {
                return new boolean[rows][cols];
            }

            public int[][][] cube(int planes, int rows, int cols) {
                return new int[planes][rows][cols];
            }

            public String[][] names(int rows, int cols) {
                return new String[rows][cols];
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return [[0] * cols for _ in range(rows)]" in result.source
    assert "return [[False] * cols for _ in range(rows)]" in result.source
    assert "return [[[0] * cols for _ in range(rows)] for _ in range(planes)]" in (result.source)
    assert "return [[None] * cols for _ in range(rows)]" in result.source
    assert "__j2py_todo__" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)

    namespace: dict[str, object] = {}
    exec(result.source, namespace)
    instance = namespace["Arrays"]()
    matrix = instance.matrix(2, 3)
    cube = instance.cube(2, 2, 3)
    assert matrix == [[0, 0, 0], [0, 0, 0]]
    assert matrix[0] is not matrix[1]
    assert cube == [
        [[0, 0, 0], [0, 0, 0]],
        [[0, 0, 0], [0, 0, 0]],
    ]
    assert cube[0] is not cube[1]
    assert cube[0][0] is not cube[0][1]


def test_common_spring_expression_shapes_translate() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.List;

        public class Expressions {
            public Class<?> type() {
                return Expressions.class;
            }

            public String first(String[] values) {
                return values.length > 0 ? values[0] : "default";
            }

            public boolean has(List<String> values) {
                return !values.isEmpty() && values.contains("x");
            }

            public String get(List<String> values) {
                return values.get(0);
            }

            public int[] numbers() {
                return new int[] {1, 2};
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def type_(self) -> type[Any]:" in python_source
    assert "return Expressions" in python_source
    assert (
        'return _j2py_array_get(values, 0) if _j2py_array_length(values) > 0 else "default"'
        in python_source
    )
    assert "is not None" not in python_source
    assert 'return values and "x" in values' in python_source
    assert "return values[0]" in python_source
    assert "return [1, 2]" in python_source
    assert_valid_python(python_source)


def test_static_utility_contains_not_lowered_to_in() -> None:
    """contains lowering to `in` must be skipped for static utility receivers and super.

    Safe case:  collection.contains(element)  →  element in collection
    Unsafe cases (all would raise TypeError at runtime):
      - 2-arg static: StringUtils.contains(s, sub)  — class is not iterable
      - 1-arg static: MyUtils.contains(s)            — class is not iterable
      - super:        super.contains(x)              — super is not iterable
    """
    python_source, _ = translate_source(
        """
        public class Util {
            public static boolean twoArgStatic(String s) {
                return StringUtils.contains(s, '.');
            }
            public static boolean oneArgStatic(String s) {
                return MyUtils.contains(s);
            }
        }
        """
    )
    # Receiver is snake-cased (StringUtils → string_utils, MyUtils → my_utils)
    assert "string_utils.contains(" in python_source
    assert "in string_utils" not in python_source
    assert "my_utils.contains(" in python_source
    assert "in my_utils" not in python_source
    assert_valid_python(python_source)


@pytest.mark.parametrize(
    ("imports", "call"),
    [
        ("import java.util.Objects;", "Objects.hashCode"),
        ("import java.util.*;", "Objects.hashCode"),
        ("", "java.util.Objects.hashCode"),
        # Source fragments may use static imports. javac rejects these two calls
        # in a class because the inherited Object.hashCode() takes precedence.
        ("import static java.util.Objects.hashCode;", "hashCode"),
        ("import static java.util.Objects.*;", "hashCode"),
    ],
)
def test_string_hash_code_owners(imports: str, call: str) -> None:
    result = translate_source_with_diagnostics(
        f"""{imports}
        class Names {{
            static int of(String text) {{ return {call}(text); }}
            static int absent() {{ return {call}(null); }}
        }}"""
    )
    assert not result.diagnostics.unhandled
    names = assert_module_executes(result.source)["Names"]
    assert names.absent() == 0
    for value, expected in [
        (None, 0),
        ("", 0),
        ("abc", 96354),
        ("abcdef", -1424385949),
        ("😀", 1772899),
        ("\ud83d\ude00", 1772899),
        ("\ud83d", 55357),
        ("\ude00", 56832),
    ]:
        assert names.of(value) == expected
    if call == "hashCode":
        assert any("Object.hashCode()" in w.reason for w in result.diagnostics.warnings)


def test_string_hash_code_width_and_null_mapping() -> None:
    cfg = CFG.model_copy(update={"exception_map": {"java.lang.NullPointerException": "ValueError"}})
    result = translate_source_with_diagnostics(
        """
        import java.util.Objects;
        class Names {
            static int direct(String s) { return s.hashCode(); }
            static int combine(String label, String group, String artifact, int n) {
                return artifact.hashCode() ^ group.hashCode() ^ Objects.hashCode(label) + n - 1 + 1;
            }
            static int increment(String s) { return s.hashCode() + 2147483647; }
        }
        """,
        cfg,
    )
    assert not result.diagnostics.unhandled
    names = assert_module_executes(result.source)["Names"]
    with pytest.raises(ValueError):
        names.direct(None)
    assert names.direct("abcdef") == -1424385949
    assert names.direct("😀") == 1772899
    assert names.combine(None, "", "", 2) == 2
    assert names.combine("é", "a", "b", 2147483647) == -2147483413
    assert names.increment("a") == -2147483552


def test_string_hash_code_is_stable_in_fresh_processes() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Objects;
        class Names {
            static int run(String s) { return s.hashCode() + Objects.hashCode(s); }
        }
        """
    )
    program = (
        "import sys\nsys.path.insert(0, sys.argv[1])\n"
        "exec(sys.argv[2])\nprint(Names.run('abcdef'), Names.run('😀'))"
    )
    for _ in range(2):
        actual = subprocess.check_output(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                program,
                str(Path(_j2py_runtime_module.__file__).parent),
                result.source,
            ],
            text=True,
        )
        assert actual.strip() == "1446195398 3545798"


@pytest.mark.parametrize(
    "call", ["Objects.hashCode(value)", "((int[]) value).hashCode()", "Objects.hashCode(1.0)"]
)
def test_string_hash_code_diagnoses_unproven_operands(call: str) -> None:
    result = translate_source_with_diagnostics(
        f"""import java.util.Objects;
        class Names {{ int f(Object value) {{ return {call}; }} }}"""
    )
    assert [gap.text for gap in result.diagnostics.unhandled] == [call]
    assert "hashCode" in result.diagnostics.unhandled[0].reason
    assert "hash(" not in result.source


@pytest.mark.parametrize("snake", [True, False])
def test_string_hash_code_dispatches_erased_receivers(snake: bool) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Objects;
        class Names<T> {
            static int direct(Object value) { return value.hashCode(); }
            int optional(T value) { return Objects.hashCode(value); }
        }
        """,
        CFG.model_copy(
            update={
                "snake_case_methods": snake,
                "exception_map": {"java.lang.NullPointerException": "ValueError"},
            }
        ),
    )

    class Key:
        def __hash__(self) -> int:
            raise AssertionError("Python hashing leaked into a Java virtual call")

        def hash_code(self) -> int:
            return 23

        def hashCode(self) -> int:
            return 41

    names = assert_module_executes(result.source)["Names"]()
    assert names.optional(None) == 0
    with pytest.raises(ValueError):
        names.direct(None)
    for run in (names.direct, names.optional):
        assert run(Key()) == (23 if snake else 41)
        assert run("abcdef") == -1424385949
        assert run("😀") == 1772899
        assert run(True) == 1231
        assert run(False) == 1237
        assert run(17) == 17
        # Integer(-1) and Long(-1) have different hashes, as do arrays and lists.
        for value in (-1, 2**40, 1.5, [], object()):
            with pytest.raises(NotImplementedError, match="hashCode"):
                run(value)
    assert not result.diagnostics.unhandled
    assert any("hashCode" in w.reason for w in result.diagnostics.warnings)


@pytest.mark.parametrize(
    ("declaration", "argument", "expected"),
    [
        ("java.math.BigInteger", 18446744073709551617, 962),
        ("java.math.BigInteger", -123456789012345678901234567890123456789, -1932860589),
        ("Integer", -1, -1),
        ("Long", -1, 0),
        ("Long", 4294967297, 0),
        ("java.util.List<String>", ["g", None, "h"], 128878),
        ("java.util.Set<String>", {"g", None, "h"}, 207),
        ("java.util.Map<String,String>", {"one": "a", "two": "b"}, 225333),
    ],
)
def test_string_hash_code_runtime_declarations(
    declaration: str, argument: object, expected: int
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.Objects;
        class Names {{
            static int direct({declaration} x) {{ return x.hashCode(); }}
            static int optional({declaration} x) {{ return Objects.hashCode(x); }}
        }}
        """
    )
    names = assert_module_executes(result.source)["Names"]
    assert names.direct(argument) == expected
    assert names.optional(argument) == expected
    assert names.optional(None) == 0
    with pytest.raises(AttributeError):
        names.direct(None)
    assert not result.diagnostics.unhandled


def test_string_hash_code_calculates_boxed_constants() -> None:
    result = translate_source_with_diagnostics(
        """
        class Values {
            static int flag(boolean v) {
                return v ? Boolean.TRUE.hashCode() : Boolean.FALSE.hashCode();
            }
            static int number() { return java.util.Objects.hashCode(1); }
        }
        """
    )
    values = assert_module_executes(result.source)["Values"]
    assert values.flag(True) == 1231
    assert values.flag(False) == 1237
    assert values.number() == 1
    assert not result.diagnostics.unhandled


def test_string_hash_code_external_inheritance() -> None:
    result = translate_source_with_diagnostics(
        """
        class Child extends Parent {
            int direct() { return hashCode(); }
            int base() { return super.hashCode(); }
        }
        """
    )

    class Parent:
        def hash_code(self) -> int:
            return 912

    from tests.equivalence.harness import load_translated_module

    module = load_translated_module(result.source, "_HashChild", {"Parent": Parent})
    instance = module.Child()
    assert instance.direct() == 912
    assert instance.base() == 912
    assert not result.diagnostics.unhandled


def test_string_hash_code_class_token_does_not_invoke_an_instance_method() -> None:
    result = translate_source_with_diagnostics(
        """
        class Key {
            public int hashCode() { return 98; }
            int runtime() { return getClass().hashCode(); }
            int parent() { return super.getClass().hashCode(); }
            static int other(Key k) { return k.getClass().hashCode(); }
            static int token(Class<?> c) { return c.hashCode(); }
        }
        """
    )
    key = assert_module_executes(result.source)["Key"]
    code = key().runtime()
    assert -(2**31) <= code < 2**31
    assert code == key.other(key()) == key.token(key)
    assert code == key().parent()
    with pytest.raises(AttributeError):
        key.other(None)
    assert not result.diagnostics.unhandled
    assert any("hashCode" in w.reason for w in result.diagnostics.warnings)


def test_get_class_literal_is_not_a_shadowing_value() -> None:
    result = translate_source_with_diagnostics(
        """
        class URL {
            static boolean exact(Object URL) { return URL.getClass() == URL.class; }
        }
        class Match {
            static boolean exact(Object URL) { return URL.class == URL.getClass(); }
        }
        """
    )
    scope = assert_module_executes(result.source)
    for cls in (scope["URL"], scope["Match"]):
        assert cls.exact(scope["URL"]()) is True
        assert cls.exact(scope["Match"]()) is False
    assert not result.diagnostics.unhandled


def test_string_hash_code_null_is_not_a_project_varargs_array() -> None:
    result = translate_source_with_diagnostics(
        """
        class HashInputs {
            static int hashCode(String... values) { return 17; }
            static int absent() { return java.util.Objects.hashCode(null); }
        }
        """
    )
    assert assert_module_executes(result.source)["HashInputs"].absent() == 0
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    "call", ["String.valueOf(b).hashCode()", "Objects.hashCode(String.valueOf(b))"]
)
def test_string_hash_code_boxed_text(call: str) -> None:
    result = translate_source_with_diagnostics(
        f"import java.util.Objects; class Flags {{static int flag(boolean b) {{ return {call}; }}}}"
    )
    flag = assert_module_executes(result.source)["Flags"].flag
    assert flag(True) == 3569038
    assert flag(False) == 97196323
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize("method", ["chars", "missing"])
def test_string_hash_code_null_char_array_is_not_a_null_object(method: str) -> None:
    result = translate_source_with_diagnostics(
        """
        class HashInputs {
            static int chars(char[] s) { return String.valueOf(s).hashCode(); }
            static int missing() { return String.valueOf(null).hashCode(); }
            static int absent() { return String.valueOf((Object) null).hashCode(); }
        }
        """,
        CFG.model_copy(update={"exception_map": {"java.lang.NullPointerException": "ValueError"}}),
    )
    inputs = assert_module_executes(result.source)["HashInputs"]
    assert inputs.chars(["a", "b"]) == 3105
    assert inputs.absent() == 3392903
    with pytest.raises(ValueError):
        getattr(inputs, method)(*([None] if method == "chars" else []))


@pytest.mark.parametrize(
    "expression",
    ["chars()", "use ? chars() : null", "use ? text : null", "(char[]) null"],
)
def test_string_hash_checks_nullable_array_expressions(expression: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        class Check {{
            static char[] chars() {{ return null; }}
            static int read(boolean use, char[] text) {{
                return String.valueOf({expression}).hashCode();
            }}
        }}
        """,
        CFG.model_copy(update={"exception_map": {"java.lang.NullPointerException": "ValueError"}}),
    )
    assert not result.diagnostics.unhandled
    read = assert_module_executes(result.source)["Check"].read
    with pytest.raises(ValueError):
        read(True, None)
    with pytest.raises(ValueError):
        read(False, ["a"])


@pytest.mark.parametrize(
    ("java_return", "expression", "selected", "fallback"),
    [
        ("int", '(use ? value.toString() : "ok").hashCode()', 3569038, 3548),
        ("int", 'Objects.hashCode(use ? value.toString() : "ok")', 3569038, 3548),
        ("int", '("" + (use ? value.toString() : "ok")).hashCode()', 3569038, 3548),
        ("boolean", '(use ? value.toString() : "ok").getClass() == String.class', True, True),
    ],
)
def test_string_hash_and_class_preserve_lazy_conversion(
    java_return: str, expression: str, selected: object, fallback: object
) -> None:
    result = translate_source_with_diagnostics(
        "import java.util.Objects; class Check {"
        f"static {java_return} read(boolean use, Object value) {{ return {expression}; }}"
        "}",
        CFG.model_copy(update={"exception_map": {"java.lang.NullPointerException": "ValueError"}}),
    )
    assert not result.diagnostics.unhandled
    read = assert_module_executes(result.source)["Check"].read
    assert read(False, None) == fallback
    with pytest.raises(ValueError):
        read(True, None)
    assert read(True, True) == selected


def test_string_hash_code_method_on_a_project_value_of_result() -> None:
    result = translate_source_with_diagnostics(
        """
        class String {
            public int hashCode() { return 17; }
            static String valueOf(int v) { return new String(); }
        }
        class HashInputs {
            static int number(int value) { return String.valueOf(value).hashCode(); }
        }
        """
    )
    assert assert_module_executes(result.source)["HashInputs"].number(3) == 17


def test_string_hash_code_preserves_project_dispatch() -> None:
    result = translate_source_with_diagnostics(
        """
        class Objects {
            static int hashCode(java.lang.String s) { return 17; }
        }
        class String {
            public int hashCode() { return 23; }
        }
        class Names {
            static int fromType(java.lang.String s) { return Objects.hashCode(s); }
            static int fromInstance(String value) { return value.hashCode(); }
            static int jdk(java.lang.String s) { return java.util.Objects.hashCode(s); }
        }
        """
    )
    assert not result.diagnostics.unhandled
    scope = assert_module_executes(result.source)
    names = scope["Names"]
    assert names.from_type("abc") == 17
    assert names.from_instance(scope["String"]()) == 23
    assert names.jdk("abc") == 96354


@pytest.mark.parametrize(
    "imports",
    ["import static java.util.Objects.*;", "import static java.util.Objects.hashCode;"],
)
def test_string_hash_code_keeps_locally_declared_overloads(imports: str) -> None:
    result = translate_source_with_diagnostics(
        imports
        + """
        class Names {
            static int hashCode(String value) { return 29; }
            static int run(String value) { return hashCode(value); }
        }
        """
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["Names"].run("abc") == 29


def test_string_hash_code_respects_external_dispatch_and_reports_erasure() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Objects;
        import org.example.Key;
        class Names {
            static int direct(Key value) { return value.hashCode(); }
            static int erased(Object value) { return Objects.hashCode(value); }
        }
        """
    )

    class Key:
        def hash_code(self) -> int:
            return 31

    class Objects:
        @staticmethod
        def hash_code(value: Key) -> int:
            return value.hash_code()

    assert any(gap.text == "Objects.hashCode(value)" for gap in result.diagnostics.unhandled)
    scope = assert_module_executes(result.source)
    scope["Objects"] = Objects
    assert scope["Names"].direct(Key()) == 31
    assert scope["Names"].erased(Key()) == 31


def test_string_hash_code_does_not_override_qualified_or_suppressed_project_owners() -> None:
    result = translate_source_with_diagnostics(
        """
        import org.example.Objects;
        class Names {
            static int imported(String value) { return Objects.hashCode(value); }
            static int qualified(String value) { return org.example.Objects.hashCode(value); }
            static int explicit(String value) { return java.util.Objects.hashCode(value); }
        }
        """,
        CFG.model_copy(update={"import_map": {"org.example.Objects": ""}}),
    )
    assert result.source.count("_j2py_string_hash(") == 1
    assert assert_module_executes(result.source)["Names"].explicit("abc") == 96354


def test_string_hash_code_evaluates_nullable_values_once() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Objects;
        class Names {
            static int calls = 0;
            static String next(String s) { Names.calls = Names.calls + 1; return s; }
            static int run(String s) { return Objects.hashCode(next(s)); }
        }
        """
    )
    assert not result.diagnostics.unhandled
    names = assert_module_executes(result.source)["Names"]
    assert names.run(None) == 0 and names.calls == 1
    assert names.run("abc") == 96354 and names.calls == 2
    with pytest.raises(TypeError):
        names.run(7)


@pytest.mark.parametrize(
    "call", ["a.hashCode()", "hashCode()", "this.hashCode()", "super.hashCode()"]
)
def test_string_hash_code_flags_object_identity(call: str) -> None:
    result = translate_source_with_diagnostics(f"class C {{ int use(C a) {{ return {call}; }} }}")
    assert any(gap.text == call for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize("source", ["hashCode", "*"])
def test_string_hash_code_prefers_inherited_user_methods(source: str) -> None:
    result = translate_source_with_diagnostics(
        f"import static java.util.Objects.{source};"
        + """
        class Base {
            static int hashCode(String s) { return 17; }
        }
        class Child extends Base {
            static int run(String s) { return hashCode(s); }
        }
        """
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["Child"].run("abc") == 17


def test_string_hash_code_virtual_call_ignores_inherited_static_overload() -> None:
    result = translate_source_with_diagnostics(
        """
        class Base {
            public int hashCode() { return 47; }
            public static int hashCode(String s) { return 22; }
        }
        class Middle extends Base {}
        class Child extends Middle {
            int implicit() { return hashCode(); }
            int explicit() { return this.hashCode(); }
            int other() { return hashCode("yo"); }
        }
        """
    )
    cls = assert_module_executes(result.source)["Child"]
    child = cls()
    assert child.implicit() == child.explicit() == 47
    assert child.other() == 22

    class Derived(cls):
        def hash_code(self) -> int:
            return 53

    assert Derived().implicit() == 53
    assert not result.diagnostics.unhandled


def test_string_hash_code_prefers_inherited_no_argument_override() -> None:
    result = translate_source_with_diagnostics(
        """
        class Base { public int hashCode() { return 38; } }
        class Child extends Base {
            int direct(Child c) { return c.hashCode(); }
            int implicit() { return hashCode(); }
            int parent() { return super.hashCode(); }
        }
        """
    )
    assert not result.diagnostics.unhandled
    child = assert_module_executes(result.source)["Child"]()
    assert child.direct(child) == child.parent() == child.implicit() == 38


@pytest.mark.parametrize(
    ("java_return", "expression", "expected"),
    [
        ("int", "value.toString().hashCode()", 3569038),
        ("int", "Objects.hashCode(value.toString())", 3569038),
        ("boolean", "value.toString().getClass() == String.class", True),
    ],
)
def test_string_hash_code_preserves_to_string_dereference(
    java_return: str, expression: str, expected: object
) -> None:
    result = translate_source_with_diagnostics(
        "import java.util.Objects; class Names {"
        f"static {java_return} run(Object value) {{ return {expression}; }}"
        "}",
        CFG.model_copy(update={"exception_map": {"java.lang.NullPointerException": "ValueError"}}),
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["Names"].run
    assert run(True) == expected
    with pytest.raises(ValueError):
        run(None)


def test_char_at_uses_utf16() -> None:
    """String.charAt(i) returns a single UTF-16 unit."""
    python_source, coverage = translate_source(
        """
        public class Chars {
            public char first(String text) {
                return text.charAt(0);
            }

            public char at(String text, int index) {
                return text.charAt(index);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return _j2py_utf16_char(text, 0)" in python_source
    assert "return _j2py_utf16_char(text, index)" in python_source
    assert "char_at" not in python_source
    assert_valid_python(python_source)


def test_char_at_compared_to_char_literal_is_str_comparison() -> None:
    """charAt(i) == 'x' is char-vs-char: a str comparison, not wrapped in ord().

    charAt lowers to a 1-char str, so the char literal must stay a str. Wrapping only
    the literal in ord() would compare str to int and silently always be False.
    """
    python_source, coverage = translate_source(
        """
        public class Chars {
            public boolean endsWithDot(String text) {
                return text.charAt(text.length() - 1) == '.';
            }
        }
        """,
    )

    assert coverage == 1.0
    assert '_j2py_utf16_char(text, _j2py_utf16_length(text) - 1) == "."' in python_source
    assert "ord(" not in python_source
    assert_valid_python(python_source)


def test_code_point_at_uses_utf16() -> None:
    """String.codePointAt(i) returns the int code point, at a UTF-16 offset."""
    python_source, coverage = translate_source(
        """
        public class Points {
            public int first(String text) {
                return text.codePointAt(0);
            }

            public int at(String text, int index) {
                return text.codePointAt(index);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return _j2py_utf16_point(text, 0)" in python_source
    assert "return _j2py_utf16_point(text, index)" in python_source
    assert "code_point_at" not in python_source
    assert_valid_python(python_source)


def test_to_lower_upper_case_locale_overload_lowers_to_python_case() -> None:
    """toLowerCase(Locale.ROOT)/toUpperCase(Locale.ROOT) drop the locale-insensitive arg."""
    result = translate_source_with_diagnostics(
        """
        import java.util.Locale;

        public class Cases {
            public String down(String text) {
                return text.toLowerCase(Locale.ROOT);
            }

            public String up(String text) {
                return text.toUpperCase(Locale.ENGLISH);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return text.lower()" in result.source
    assert "return text.upper()" in result.source
    assert "to_lower_case" not in result.source
    assert "to_upper_case" not in result.source
    assert "Locale" not in result.source
    # ROOT/ENGLISH are ASCII-equivalent, so no locale-divergence warning.
    assert result.diagnostics.semantic_warning_count == 0
    assert_valid_python(result.source)


def test_to_lower_case_locale_sensitive_locale_warns() -> None:
    """A locale-sensitive locale still lowers but flags that casing may diverge."""
    result = translate_source_with_diagnostics(
        """
        import java.util.Locale;

        public class Cases {
            public String down(String text, Locale turkish) {
                return text.toLowerCase(turkish);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return text.lower()" in result.source
    assert result.diagnostics.semantic_warning_count >= 1
    assert_valid_python(result.source)


def test_char_array_access_with_char_index_uses_ord_index() -> None:
    python_source, coverage = translate_source(
        """
        public class Chars {
            private static final char[] HEX = {'0', '1', '2', '3'};

            public char nibble(char ch) {
                return HEX[ch & 3];
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return _j2py_array_get(Chars.HEX, ord(ch) & 3)" in python_source
    assert_valid_python(python_source)


def test_substring_uses_utf16_slice() -> None:
    """Both substring overloads use UTF-16 offsets."""
    python_source, coverage = translate_source("""
    public class Slices {
        public String tail(String text, int start) { return text.substring(start); }
        public String mid(String text, int start, int end) { return text.substring(start, end); }
        public String head(String text) { return text.substring(0, 3); }
    }
    """)
    assert coverage == 1.0
    assert "return _j2py_utf16_slice(text, start)" in python_source
    assert "return _j2py_utf16_slice(text, start, end)" in python_source
    assert "return _j2py_utf16_slice(text, 0, 3)" in python_source
    assert "substring" not in python_source
    assert_valid_python(python_source)


def test_to_char_array_lowers_to_list() -> None:
    """String.toCharArray() lowers to list(s) — a list of 1-char strings."""
    python_source, coverage = translate_source("""
    public class Chars {
        public char[] explode(String text) { return text.toCharArray(); }
    }
    """)
    assert coverage == 1.0
    assert "return list(text)" in python_source
    assert "toCharArray" not in python_source
    assert_valid_python(python_source)


def test_new_string_char_array_lowers_to_join() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Chars {
            public String fromChars(char[] chars) {
                return new String(chars);
            }

            public String fromParenthesized(char[] chars) {
                return new String((chars));
            }

            public String fromInline() {
                return new String(new char[] { 'a', 'b' });
            }

            private static char[] make(char a, char b) {
                return new char[] { a, b };
            }

            public String fromCall(char a, char b) {
                return new String(make(a, b));
            }

            private static char[] choose(boolean lower) {
                return new char[] { 'x' };
            }

            private static void choose(char[] out) {
                out[0] = 'z';
            }

            public String fromOverload(boolean lower) {
                return new String(choose(lower));
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert 'return "".join(chars)' in result.source
    assert result.source.count('return "".join(chars)') == 2
    assert 'return "".join(["a", "b"])' in result.source
    assert 'return "".join(Chars.make(a, b))' in result.source
    assert 'return "".join(Chars.choose(lower))' in result.source
    assert "_j2py_string_from_value" not in result.source
    assert "from Chars.String import String" not in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<chars>", "exec"), namespace)
    chars = namespace["Chars"]()
    assert chars.from_chars(["x", "y"]) == "xy"  # type: ignore[attr-defined]
    assert chars.from_parenthesized(["p", "q"]) == "pq"  # type: ignore[attr-defined]
    assert chars.from_inline() == "ab"  # type: ignore[attr-defined]
    assert chars.from_call("c", "d") == "cd"  # type: ignore[attr-defined]
    assert chars.from_overload(True) == "x"  # type: ignore[attr-defined]


def test_new_string_byte_array_keeps_runtime_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Bytes {
            public String fromBytes(byte[] bytes) {
                return new String(bytes);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from j2py_runtime import _j2py_string_from_value" in result.source
    assert "return _j2py_string_from_value(bytes_)" in result.source
    assert_valid_python(result.source)


def test_new_string_offset_count_constructor_lowers_per_element_kind() -> None:
    """String(value, offset, count) slices the source array per its element type.

    int[] holds code points (chr per element); char[] is already a string sequence;
    byte[] must decode. Without this lowering the 3-arg form fell through to str().
    """
    result = translate_source_with_diagnostics(
        """
        public class Slices {
            public String fromCodePoints(int[] cps, int off, int len) {
                return new String(cps, off, len);
            }

            public String fromChars(char[] chars, int off, int len) {
                return new String(chars, off, len);
            }

            public String fromBytes(byte[] bytes, int off, int len) {
                return new String(bytes, off, len);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return str()" not in result.source
    assert 'return "".join([chr(_cp) for _cp in cps[off:off + len_]])' in result.source
    assert 'return "".join(chars[off:off + len_])' in result.source
    assert "return _j2py_string_from_value(bytes_[off:off + len_])" in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<slices>", "exec"), namespace)
    slices = namespace["Slices"]()
    # 0x1F600 (😀) plus surrounding code points; offset/count select a window.
    assert slices.from_code_points([72, 0x1F600, 105], 0, 2) == "H\U0001f600"  # type: ignore[attr-defined]
    assert slices.from_chars(["a", "b", "c", "d"], 1, 2) == "bc"  # type: ignore[attr-defined]
    assert slices.from_bytes([72, 105, 33], 0, 2) == "Hi"  # type: ignore[attr-defined]


def test_array_clone_lowers_to_list_copy() -> None:
    """Java array clone() lowers to a Python shallow list copy."""
    python_source, coverage = translate_source("""
    public class Copies {
        private String[] elements;

        public Copies(String[] elements) {
            this.elements = elements.clone();
        }

        public int[] values(int[] values) {
            return values.clone();
        }
    }
    """)
    assert coverage == 1.0
    assert "self.elements = list(elements)" in python_source
    assert "return list(values)" in python_source
    assert ".clone(" not in python_source
    assert_valid_python(python_source)


def test_array_clone_on_method_result_lowers_to_list_copy() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Copies {
            public int[] source() {
                return new int[] {1, 2};
            }

            public int[] copy() {
                return source().clone();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return list(self.source())" in result.source
    assert ".clone(" not in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(result.source, namespace)
    instance = namespace["Copies"]()
    source = instance.source()
    copy = instance.copy()
    assert copy == source == [1, 2]
    assert copy is not source


def test_array_clone_on_generic_static_helper_result_lowers_to_list_copy() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Copies {
            private static <T> T nonNull(T value, String name) {
                return value;
            }

            public String[] copy(String[] values) {
                return nonNull(values, "values").clone();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert 'return list(Copies.non_null(values, "values"))' in result.source
    assert ".clone(" not in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(result.source, namespace)
    source = ["a", "b"]
    copy = namespace["Copies"]().copy(source)
    assert copy == source
    assert copy is not source


def test_unknown_object_clone_is_not_rewritten_as_list_copy() -> None:
    python_source, coverage = translate_source(
        """
        public class Copies {
            public Object copy(Object value) {
                return value.clone();
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return value.clone()" in python_source
    assert "return list(value)" not in python_source
    assert_valid_python(python_source)


def test_index_of_lowers_to_find() -> None:
    """String.indexOf(sub) and indexOf(sub, from) lower to str.find()."""
    python_source, coverage = translate_source("""
    public class Finder {
        public int pos(String haystack, String needle) {
            return haystack.indexOf(needle);
        }
        public int posFrom(String haystack, String needle, int from) {
            return haystack.indexOf(needle, from);
        }
    }
    """)
    assert coverage == 1.0
    assert "haystack.find(needle)" in python_source
    assert "haystack.find(needle, from_)" in python_source
    assert "indexOf" not in python_source
    assert_valid_python(python_source)


def test_map_get_preserves_missing_key_semantics() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.Map;

        public class Maps {
            public String lookup(Map<String, String> values) {
                return values.get("missing");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert 'return values.get("missing")' in python_source
    assert 'return values["missing"]' not in python_source
    assert_valid_python(python_source)


def test_list_get_uses_local_variable_type() -> None:
    """List.get(index) on a locally declared list rewrites to indexing."""
    python_source, coverage = translate_source(
        """
        import java.util.List;

        public class Calls {
            public String first(List<String> values) {
                List<String> copy = values;
                return copy.get(0);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return copy[0]" in python_source
    assert "copy.get(" not in python_source
    assert_valid_python(python_source)


def test_map_get_uses_local_variable_type() -> None:
    """Map.get(key) on a locally declared map keeps .get semantics."""
    python_source, coverage = translate_source(
        """
        import java.util.Map;

        public class Calls {
            public String lookup(Map<String, Object> values) {
                Map<String, Object> attrs = values;
                return attrs.get("mode");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert 'return attrs.get("mode")' in python_source
    assert_valid_python(python_source)


def test_annotation_attributes_get_is_map_like() -> None:
    """Spring AnnotationAttributes.get(key) is treated as map-like."""
    python_source, coverage = translate_source(
        """
        import org.springframework.core.annotation.AnnotationAttributes;

        public class Calls {
            public Object mode(AnnotationAttributes candidate) {
                return candidate.get("mode");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert 'return candidate.get("mode")' in python_source
    assert_valid_python(python_source)


def test_calendar_get_is_api_call() -> None:
    """Calendar.get(field) is an API method, not ambiguous collection access."""
    result = translate_source_with_diagnostics(
        """
        import java.util.Calendar;

        public class Calls {
            public int day(Calendar calendar) {
                return calendar.get(Calendar.DAY_OF_MONTH);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return calendar.get(Calendar.DAY_OF_MONTH)" in result.source
    assert "calendar[" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_buffer_and_atomic_get_receivers_are_api_calls() -> None:
    """ByteBuffer and atomic-array get(index) calls are API methods."""
    result = translate_source_with_diagnostics(
        """
        import java.nio.ByteBuffer;
        import java.util.concurrent.atomic.AtomicLongArray;
        import java.util.concurrent.atomic.AtomicReferenceArray;

        public class Calls {
            private ByteBuffer byteBuffer;
            private AtomicLongArray counts;

            public byte byteAt(int index) {
                return this.byteBuffer.get(index);
            }

            public long countAt(int index) {
                return this.counts.get(index);
            }

            public Object valueAt(AtomicReferenceArray<Object> values, int index) {
                return values.get(index);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return self.byte_buffer.get(index)" in result.source
    assert "return self.counts.get(index)" in result.source
    assert "return values.get(index)" in result.source
    assert "byte_buffer[index]" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_bitset_get_is_indexed_predicate_api_call() -> None:
    """BitSet.get(index) is a predicate API call, not list-style indexing."""
    result = translate_source_with_diagnostics(
        """
        import java.util.BitSet;

        public class BitSetProbe {
            private BitSet bitSet;

            public boolean isSet(int index) {
                return bitSet.get(index);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return self.bit_set.get(index)" in result.source
    assert "bit_set[index]" not in result.source
    assert not any(
        item.reason == "ambiguous get invocation requires receiver collection type"
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_anonymous_class_outer_field_list_get_chain() -> None:
    """Guava CartesianList-style anonymous class captures outer list fields."""
    result = translate_source_with_diagnostics(
        """
        import com.google.common.collect.ImmutableList;
        import java.util.List;

        final class CartesianList<E> {
            private final ImmutableList<List<E>> axes;

            public ImmutableList<E> get(int index) {
                return new ImmutableList<E>() {
                    public E get(int axis) {
                        int axisIndex = 0;
                        return axes.get(axis).get(axisIndex);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "return _outer_self.axes[axis][axis_index]" in result.source
    assert "axes.get(axis)" not in result.source
    assert not any(
        item.reason == "ambiguous get invocation requires receiver collection type"
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_anonymous_class_local_parameter_shadows_outer_list_field() -> None:
    """Anonymous method parameters keep Java shadowing over enclosing fields."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;

        final class Shadowed {
            private final List<String> axes;

            public Object make() {
                return new Object() {
                    public String read(Map<String, String> axes, String key) {
                        return axes.get(key);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" not in result.source
    assert "return axes.get(key)" in result.source
    assert "return axes[key]" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_anonymous_class_field_initializer_captures_outer_field() -> None:
    """Anonymous class field initializers bind enclosing instance fields explicitly."""
    result = translate_source_with_diagnostics(
        """
        final class Stream {
            private int offset;

            public Object iterator() {
                return new Object() {
                    private int index = offset;

                    public int current() {
                        return index;
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "self.index: int = _outer_self.offset" in result.source
    assert "self.index: int = offset" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_anonymous_java_iterator_implements_python_iterator_protocol() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Iterator;

        final class IteratorFactory {
            public Iterator<Integer> iterator() {
                return new Iterator<Integer>() {
                    private int index = 0;

                    public boolean hasNext() {
                        return index < 1;
                    }

                    public Integer next() {
                        index++;
                        return index;
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "class _J2pyAnonymous1(Iterator):" in result.source
    assert "def __iter__(self):" in result.source
    assert "def __next__(self):" in result.source
    assert "return self.next_()" in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)

    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated-iterator>", "exec"), namespace)
    iterator = namespace["IteratorFactory"]().iterator()  # type: ignore[index, operator]
    assert iter(iterator) is iterator
    assert next(iterator) == 1
    with pytest.raises(StopIteration):
        next(iterator)


def test_java_iterable_class_uses_iterator_for_python_iteration() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Iterator;

        final class Bag implements Iterable<Integer> {
            public Iterator<Integer> iterator() {
                return new Iterator<Integer>() {
                    private int index = 0;

                    public boolean hasNext() {
                        return index < 2;
                    }

                    public Integer next() {
                        index++;
                        return index;
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "def __iter__(self):" in result.source
    assert "return self.iterator()" in result.source
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated-iterable>", "exec"), namespace)
    assert list(namespace["Bag"]()) == [1, 2]


def test_anonymous_java_iterator_bridge_uses_configured_method_names() -> None:
    cfg = CFG.model_copy(update={"snake_case_methods": False})
    result = translate_source_with_diagnostics(
        """
        import java.util.Iterator;

        final class IteratorFactory {
            public Iterator<Integer> iterator() {
                return new Iterator<Integer>() {
                    private int index = 0;

                    public boolean hasNext() {
                        return index < 1;
                    }

                    public Integer next() {
                        index++;
                        return index;
                    }
                };
            }
        }
        """,
        cfg=cfg,
    )

    assert result.coverage == 1.0
    assert "def hasNext(self) -> bool:" in result.source
    assert "if not self.hasNext():" in result.source
    assert "return self.next_()" in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)

    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated-iterator>", "exec"), namespace)
    iterator = namespace["IteratorFactory"]().iterator()  # type: ignore[index, operator]
    assert next(iterator) == 1
    with pytest.raises(StopIteration):
        next(iterator)


def test_anonymous_class_qualified_access_does_not_mask_outer_field_reference() -> None:
    """Qualified same-name fields do not hide separate simple outer-field reads."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        final class QualifiedAlso {
            private final List<String> axes;

            public Object make(Other other) {
                return new Object() {
                    public String read(int index) {
                        Object ignored = other.axes;
                        return axes.get(index);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "ignored = other.axes" in result.source
    assert "return _outer_self.axes[index]" in result.source
    assert "return axes.get(index)" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_anonymous_class_block_local_does_not_mask_later_outer_field_read() -> None:
    """Block-scoped locals do not hide outer fields after the block ends."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        final class BlockScoped {
            private final List<String> axes;

            public Object make() {
                return new Object() {
                    public String read(int index) {
                        if (index > 0) {
                            int axes = 1;
                        }
                        return axes.get(index);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "axes = 1" in result.source
    assert "return _outer_self.axes[index]" in result.source
    assert "return axes.get(index)" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_anonymous_class_local_names_do_not_leak_between_methods() -> None:
    """Locals declared in one anonymous method do not shadow fields in another."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        final class TwoMethods {
            private final List<String> axes;

            public Object make() {
                return new Object() {
                    public int localOnly() {
                        int axes = 1;
                        return axes;
                    }

                    public String read(int index) {
                        return axes.get(index);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "def local_only(self) -> int:" in result.source
    assert "axes = 1" in result.source
    assert "return _outer_self.axes[index]" in result.source
    assert "return axes[index]" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_nested_anonymous_class_reuses_grandparent_outer_field_capture() -> None:
    """Nested anonymous helpers can still read fields from the original class."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        final class Outer {
            private final List<String> config;

            public Object make() {
                return new Object() {
                    public Object nested() {
                        return new Object() {
                            public String read(int index) {
                                return config.get(index);
                            }
                        };
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "return _outer_self.config[index]" in result.source
    assert "return config.get(index)" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_anonymous_class_for_loop_var_does_not_mask_outer_field() -> None:
    """C-style for loop initializer variables do not shadow outer class fields."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        final class ForLoop {
            private final List<String> axes;

            public Object make() {
                return new Object() {
                    public String read(int n) {
                        for (int axes = 0; axes < n; axes++) {
                            // axes here is the loop var, not the field
                        }
                        return axes.get(n);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "return _outer_self.axes[n]" in result.source
    assert "return axes.get(n)" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_anonymous_class_concrete_java_list_get_lowers_to_subscript() -> None:
    """Concrete Java List implementations are list-like `.get(index)` receivers."""
    result = translate_source_with_diagnostics(
        """
        import java.util.ArrayList;

        final class ConcreteList {
            private final ArrayList<String> items;

            public Object make() {
                return new Object() {
                    public String read(int index) {
                        return items.get(index);
                    }
                };
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "_outer_self = self" in result.source
    assert "return _outer_self.items[index]" in result.source
    assert "return items.get(index)" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_multi_value_map_get_is_map_like() -> None:
    """ProfileCondition-style MultiValueMap local uses .get without ambiguous diagnostic."""
    python_source, coverage = translate_source(
        """
        import org.springframework.util.MultiValueMap;

        public class ProfileCondition {
            public boolean matches(MultiValueMap attrs) {
                if (attrs != null) {
                    for (Object value : attrs.get("value")) {
                        return true;
                    }
                }
                return true;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert 'attrs.get("value")' in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_ambiguous_get_invocation_drops_coverage() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Calls {
            public Object lookup(Object values) {
                return values.get("missing");
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert 'return values.get("missing")' in result.source
    assert result.diagnostics.unhandled[-1].reason == (
        "ambiguous get invocation requires receiver collection type"
    )
    assert_valid_python(result.source)


def test_get_after_contains_key_uses_remembered_map_receiver() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Calls<K> {
            private K rowKey;

            public Object lookup() {
                if (backingMap.containsKey(rowKey)) {
                    return backingMap.get(rowKey);
                }
                return null;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "if backing_map.contains_key(self.row_key):" in result.source
    assert "return backing_map.get(self.row_key)" in result.source
    assert not any(
        item.reason == "ambiguous get invocation requires receiver collection type"
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_immutable_list_field_get_uses_indexing() -> None:
    python_source, coverage = translate_source(
        """
        import com.google.common.collect.ImmutableList;

        public class Holder {
            private final ImmutableList<String> delegateList;

            public String at(int index) {
                return delegateList.get(index);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return self.delegate_list[index]" in python_source
    assert_valid_python(python_source)


def test_delegate_multimap_get_is_map_like() -> None:
    python_source, coverage = translate_source(
        """
        import com.google.common.collect.ListMultimap;

        public abstract class Forwarding {
            protected abstract ListMultimap<String, String> delegate();

            public java.util.List<String> lookup(String key) {
                return delegate().get(key);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return self.delegate().get(key)" in python_source
    assert_valid_python(python_source)


def test_chained_declared_method_return_type_get_uses_indexing() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.lang.reflect.Method;
        import java.util.List;

        public class ChainedGetReceiverType {
            private Mapping mapping;

            public Method attribute(int attributeIndex) {
                return this.mapping.getAttributes().get(attributeIndex);
            }

            static class Mapping {
                private List<Method> attributes;

                List<Method> getAttributes() {
                    return this.attributes;
                }
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return self.mapping.get_attributes()[attribute_index]" in result.source
    assert "get_attributes().get(" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_static_factory_get_chain_preserves_api_call() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.lang.annotation.Annotation;

        public class StaticFactoryGetChain {
            public Object lookup(Annotation annotation, Class<?> annotationType) {
                return MergedAnnotations.from(annotation).get(annotationType);
            }

            static class MergedAnnotations {
                static MergedAnnotations from(Annotation annotation) {
                    return new MergedAnnotations();
                }

                MergedAnnotation get(Class<?> annotationType) {
                    return new MergedAnnotation();
                }
            }

            static class MergedAnnotation {
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert (
        "return StaticFactoryGetChain.MergedAnnotations.from_(annotation).get(annotation_type)"
        in result.source
    )
    assert "MergedAnnotations.from_(annotation)[" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_unknown_chained_method_return_type_get_stays_ambiguous() -> None:
    result = translate_source_with_diagnostics(
        """
        public class ChainedUnknown {
            public Object attribute(Object mapping, int attributeIndex) {
                return mapping.getAttributes().get(attributeIndex);
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert "mapping.get_attributes().get(attribute_index)" in result.source
    assert result.diagnostics.unhandled[-1].reason == (
        "ambiguous get invocation requires receiver collection type"
    )
    assert_valid_python(result.source)


def test_unknown_static_factory_get_chain_stays_ambiguous() -> None:
    result = translate_source_with_diagnostics(
        """
        public class UnknownFactoryGetChain {
            public Object lookup(Object annotationType) {
                return UnknownFactory.from().get(annotationType);
            }

            static class UnknownFactory {
                static UnknownFactory from() {
                    return new UnknownFactory();
                }
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert (
        "return UnknownFactoryGetChain.UnknownFactory.from_().get(annotation_type)" in result.source
    )
    assert result.diagnostics.unhandled[-1].reason == (
        "ambiguous get invocation requires receiver collection type"
    )
    assert_valid_python(result.source)


def test_require_non_null_field_get_is_api_call() -> None:
    python_source, coverage = translate_source(
        """
        import java.lang.reflect.Field;
        import java.util.Objects;

        public class Reflection {
            public static Object read(Field field, Object obj) {
                return Objects.requireNonNull(field, "field").get(obj);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert ".get(obj)" in python_source
    assert_valid_python(python_source)


def test_super_future_get_is_not_ambiguous() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.concurrent.Future;

        public class Proxy extends AbstractFutureProxy {
            public Object load(long timeout, java.util.concurrent.TimeUnit unit) {
                return super.get(timeout, unit);
            }
        }

        class AbstractFutureProxy implements Future<Object> {
            public Object get(long timeout, java.util.concurrent.TimeUnit unit) {
                return null;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return super().get(timeout, unit)" in python_source
    assert_valid_python(python_source)


def test_multi_arg_get_skips_collection_disambiguation() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.nio.ByteBuffer;

        public class Reader {
            private final ByteBuffer buffer;

            public void read(byte[] bytes, int off, int len) {
                buffer.get(bytes, off, len);
            }
        }
        """,
    )

    assert not any(
        item.reason == "ambiguous get invocation requires receiver collection type"
        for item in result.diagnostics.unhandled
    )
    assert "self.buffer.get(bytes_, off, len_)" in result.source
    assert_valid_python(result.source)


def test_static_map_field_get_is_map_like() -> None:
    """Static cache fields like BeanAnnotationHelper.beanNameCache use map .get()."""
    python_source, coverage = translate_source(
        """
        import java.util.Map;
        import java.lang.reflect.Method;

        public class BeanAnnotationHelper {
            private static final Map<Method, String> beanNameCache = null;

            public static String resolve(Method beanMethod) {
                return beanNameCache.get(beanMethod);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "bean_name_cache.get(bean_method)" in python_source
    assert_valid_python(python_source)


def test_nested_holder_map_field_get_is_map_like() -> None:
    """Nested holder fields like holder.methodInterceptors.get(...) stay map-like."""
    python_source, coverage = translate_source(
        """
        import java.util.Map;
        import java.lang.reflect.Method;

        public class ConcurrencyLimitBeanPostProcessor {
            private class ConcurrencyLimitInterceptor {
                public Object lookup(ConcurrencyThrottleHolder holder, Method method) {
                    return holder.methodInterceptors.get(method);
                }
            }

            private static class ConcurrencyThrottleHolder {
                public Map methodInterceptors;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "holder.method_interceptors.get(method)" in python_source
    assert_valid_python(python_source)


def test_class_keyed_registry_get_is_api_call() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        public class ClassKeyedRegistryGet {
            public int count(CustomizerRegistry registry) {
                int total = 0;
                for (Customizer customizer : registry.get(Customizer.class)) {
                    total += customizer.weight();
                }
                return total;
            }

            static class CustomizerRegistry {
                <T> List<T> get(Class<T> klass) {
                    return null;
                }
            }

            interface Customizer {
                int weight();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    # The nested-interface class literal is enclosing-qualified so it resolves at runtime.
    assert "for customizer in registry.get(ClassKeyedRegistryGet.Customizer):" in result.source
    assert "registry[ClassKeyedRegistryGet.Customizer]" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_unknown_registry_class_literal_get_receiver_stays_ambiguous() -> None:
    result = translate_source_with_diagnostics(
        """
        public class UnknownClassKeyedGet {
            public Object lookup(Object registry) {
                return registry.get(Customizer.class);
            }

            interface Customizer {
            }
        }
        """,
    )

    assert result.coverage < 1.0
    # The nested-type class literal is qualified through the enclosing class so it
    # resolves at runtime; the get receiver itself stays ambiguous.
    assert "return registry.get(UnknownClassKeyedGet.Customizer)" in result.source
    assert result.diagnostics.unhandled[-1].reason == (
        "ambiguous get invocation requires receiver collection type"
    )
    assert_valid_python(result.source)


def test_inner_class_can_use_outer_map_field_get() -> None:
    """Inner classes can resolve enclosing map fields such as bytesCache.get(name)."""
    python_source, coverage = translate_source(
        """
        import java.util.Map;

        public class ContextTypeMatchClassLoader {
            private final Map<String, byte[]> bytesCache = null;

            private class ContextOverridingClassLoader {
                public byte[] load(String name) {
                    return bytesCache.get(name);
                }
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "bytes_cache.get(name)" in python_source
    assert_valid_python(python_source)


def test_reflect_field_get_is_api_call() -> None:
    """Field.get(instance) is a reflection API call, not list/map indexing."""
    python_source, coverage = translate_source(
        """
        import java.lang.reflect.Field;

        public class JBossLoadTimeWeaver {
            public Object read(Field transformer, ClassLoader classLoader) throws Exception {
                return transformer.get(classLoader);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "transformer.get(class_loader)" in python_source
    assert_valid_python(python_source)


def test_scheduled_future_get_is_api_call() -> None:
    """ScheduledFuture.get() is a blocking future API call."""
    python_source, coverage = translate_source(
        """
        import java.util.concurrent.ScheduledFuture;
        import java.util.concurrent.TimeUnit;

        public class ReschedulingRunnable {
            public Object await(ScheduledFuture<?> future, long timeout,
                    TimeUnit unit) throws Exception {
                return future.get(timeout, unit);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "future.get(timeout, unit)" in python_source
    assert_valid_python(python_source)


def test_class_style_get_invocation_preserves_static_factory_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Calls {
            public Object type(Class<?> value) {
                return ClassName.get(value);
            }

            public Object qualified(Class<?> value) {
                return com.example.ClassName.get(value);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return class_name.get(value)" in result.source
    assert "return com.example.class_name.get(value)" in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_equals_invocation_translates_to_python_equality() -> None:
    python_source, coverage = translate_source(
        """
        public class Equals {
            private String name = "x";

            public boolean same(String a, String b) {
                return a.equals(b);
            }

            public boolean sameField(String value) {
                return this.name.equals(value);
            }

            public boolean sameLiteral(String value) {
                return "x".equals(value);
            }

            public boolean sameNull(String value) {
                return value.equals(null);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return a == b" in python_source
    assert "return self.name == value" in python_source
    assert 'return "x" == value' in python_source
    assert "return value is None" in python_source
    assert ".equals(" not in python_source
    assert_valid_python(python_source)


def test_objects_equals_static_two_arg() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.Objects;

        public class Equals {
            public boolean same(String a, String b) {
                return Objects.equals(a, b);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return a == b" in python_source
    assert_valid_python(python_source)


def test_arrays_equals_static_two_arg() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.Arrays;

        public class CompoundOrdering {
            public boolean same(int[] left, int[] right) {
                return Arrays.equals(left, right);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return left == right" in python_source
    assert_valid_python(python_source)


def test_static_import_equals_two_arg() -> None:
    python_source, coverage = translate_source(
        """
        import static java.util.Objects.equals;

        public class MutableObject {
            public boolean same(Object left, Object right) {
                return equals(left, right);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return left == right" in python_source
    assert_valid_python(python_source)


def test_type_utils_equals_static_two_arg() -> None:
    python_source, coverage = translate_source(
        """
        public class TypeLiteral {
            public boolean same(Object value, Object other) {
                return org.apache.commons.lang3.reflect.TypeUtils.equals(value, other.value);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return value == other.value" in python_source
    assert_valid_python(python_source)


def test_expression_lambdas_and_method_references_translate() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.function.BiFunction;
        import java.util.function.Function;
        import java.util.function.Supplier;

        public class FunctionalCallbacks {
            public void callbacks(Service service) {
                Function<User, String> a = user -> user.getName();
                Function<User, String> b = (User user) -> user.getName();
                Function<User, String> c = User::getName;
                Function<String, User> d = User::new;
                Supplier<String> e = service::name;
                BiFunction<Integer, Integer, Integer> f = (left, right) -> left + right;
                Runnable r = () -> service.run();
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "a = lambda user: user.get_name()" in python_source
    assert "b = lambda user: user.get_name()" in python_source
    assert "c = User.get_name" in python_source
    assert "d = User" in python_source
    assert "e = service.name" in python_source
    assert "f = lambda left, right: left + right" in python_source
    assert "r = lambda: service.run()" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_predicate_test_and_collection_contains_method_reference_translate() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.HashSet;
        import java.util.Set;
        import java.util.function.Predicate;

        public class PredicateCallbacks {
            public boolean containsKnown(int value) {
                Set<Integer> values = new HashSet<>();
                values.add(1);
                Predicate<Integer> hasValue = values::contains;
                Predicate<Integer> never = candidate -> false;
                return hasValue.test(value) && !never.test(value);
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "has_value = values.__contains__" in python_source
    assert "never = lambda candidate: False" in python_source
    assert "return has_value(value) and not never(value)" in python_source
    assert ".test(" not in python_source
    assert ".contains" not in python_source
    assert_valid_python(python_source)


def test_block_lambda_translates_to_local_helper() -> None:
    """Block lambdas are now supported via a local helper function (no more forced TODO/LLM)."""
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Function;

        public class FunctionalCallbacks {
            public void callbacks() {
                Function<User, String> block = user -> { return user.getName(); };
            }
        }
        """,
    )

    # The construct itself is now handled by the rule layer.
    unhandled_reasons = [u.reason for u in result.diagnostics.unhandled]
    assert "block lambda requires helper function" not in unhandled_reasons

    # A helper was emitted and is referenced at the use site.
    assert "def _j2py_lambda_" in result.source
    assert "_j2py_lambda_" in result.source  # the name is used
    assert "return user.get_name()" in result.source or "return user.getName()" in result.source
    assert_valid_python(result.source)


def test_block_lambda_with_multiple_statements_and_capture() -> None:
    """Richer block lambda exercising locals, early return, and captured field."""
    python_source, coverage = translate_source(
        """
        import java.util.function.Function;

        public class Capturing {
            private String prefix = ">> ";

            public Function<String, String> maker() {
                return s -> {
                    String trimmed = s.trim();
                    if (trimmed.isEmpty()) {
                        return prefix + "<empty>";
                    }
                    return prefix + trimmed.toUpperCase();
                };
            }
        }
        """,
    )

    assert "def _j2py_lambda_" in python_source
    # The helper body contains the statements (structure preserved).
    assert "trimmed" in python_source
    # Early return + normal return path present (concat style may be f-string or +).
    assert "<empty>" in python_source
    has_upper = "upper()" in python_source or "to_upper_case()" in python_source
    assert "trimmed" in python_source and has_upper

    # The lambda name is used (returned from maker()).
    assert "_j2py_lambda_" in python_source
    assert "return _j2py_lambda_" in python_source

    assert_valid_python(python_source)


def test_array_constructor_method_reference_in_to_array_translates() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        public class FunctionalCallbacks {
            public String[] names(List<String> names) {
                return names.toArray(String[]::new);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return list(names)" in result.source
    assert "__j2py_todo__" not in result.source
    assert not result.diagnostics.unhandled
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        "array constructor method reference translated as list factory",
    ]
    assert_valid_python(result.source)


def test_generic_type_constructor_reference_strips_type_args() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Foo {
            public void m() {
                Collector.of(ImmutableState<R, C, V>::new, s -> s.build());
            }
        }
        """,
    )
    assert "ImmutableState<R, C, V>" not in result.source
    assert "ImmutableState" in result.source
    assert_valid_python(result.source)


def test_emit_line_comments_flag_suppresses_preserved_comments() -> None:
    cfg = CFG.model_copy(update={"emit_line_comments": False})
    result = translate_source_with_diagnostics(
        """
        public class Comments {
            // Hidden when comment emission is disabled.
            public String value() {
                // Hidden too.
                return "x";
            }
        }
        """,
        cfg=cfg,
    )

    assert result.coverage == 1.0
    assert "Hidden when comment emission is disabled" not in result.source
    assert "Hidden too" not in result.source
    assert [warning.reason for warning in result.diagnostics.warnings] == [
        "preserved comment",
        "preserved comment",
    ]
    assert_valid_python(result.source)


def test_emit_docstrings_flag_keeps_javadocs_as_comments() -> None:
    cfg = CFG.model_copy(update={"emit_docstrings": False})
    result = translate_source_with_diagnostics(
        """
        /**
         * Class docs.
         */
        public class Comments {
            /**
             * Method docs.
             *
             * @param value input value
             * @return output value
             */
            public String value(String value) {
                return value;
            }
        }
        """,
        cfg=cfg,
    )

    assert '"""Class docs.' not in result.source
    assert '"""Method docs.' not in result.source
    assert "# Class docs." in result.source
    assert "# Method docs." in result.source
    assert "# @param value input value" in result.source
    assert "# @return output value" in result.source
    assert result.coverage == 1.0
    assert_valid_python(result.source)


def test_emit_type_hints_flag_suppresses_standard_annotations() -> None:
    cfg = CFG.model_copy(update={"emit_type_hints": False})
    python_source, coverage = translate_source(
        """
        public class Untyped {
            private String name = "x";

            public String getName(String fallback) {
                String value = name;
                return value;
            }
        }
        """,
        cfg=cfg,
    )

    assert coverage == 1.0
    assert 'self.name = "x"' in python_source
    assert "def get_name(self, fallback):" in python_source
    assert "value = self.name" in python_source
    assert ": str" not in python_source
    assert " -> str" not in python_source
    assert_valid_python(python_source)


def test_string_concat_with_nested_quoted_expression_remains_valid_python() -> None:
    python_source, coverage = translate_source(
        """
        public class Strings {
            public String describe(String name) {
                return "Hello " + (name != null ? "<" + name + ">" : "<missing>");
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return 'Hello ' + _j2py_string_value(" in python_source
    assert_valid_python(python_source)


def test_string_concat_preserves_leading_numeric_addition() -> None:
    python_source, coverage = translate_source(
        """
        public class Strings {
            public String label(int a, int b) {
                return a + b + "x";
            }
        }
        """,
    )

    assert coverage == 1.0
    assert 'return f"{_j2py_signed(a + b, 32)}x"' in python_source
    assert 'return f"{a}{b}x"' not in python_source
    assert_valid_python(python_source)


def test_integer_division_truncates_and_records_exception_mapping() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public int half(int n) {
                return n / 2;
            }

            public double ratio(double n, double d) {
                return n / d;
            }
        }
        """,
    )

    # Coverage should not be dropped by the known int case (the float case succeeds cleanly).
    # If other unhandled exist they are unrelated to this rule.
    assert "return _j2py_idiv(n, 2)" in result.source
    assert "return n / d" in result.source
    # The note moves to warnings (visible in CLI/diagnostics) rather than unhandled.
    reasons = [w.reason for w in result.diagnostics.warnings]
    assert any("integer division truncates toward zero" in r for r in reasons)
    # The int/int case no longer drops coverage (we use warn()).
    # See test_ambiguous_division_drops_coverage for the "numeric type certainty" path.
    assert_valid_python(result.source)


def test_ambiguous_division_drops_coverage() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public Object ratio(Object left, Object right) {
                return left / right;
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert "return __j2py_todo__('left / right')" in result.source
    assert result.diagnostics.unhandled[-1].reason == "division requires numeric type certainty"
    assert_valid_python(result.source)


def test_corpus_style_integral_density_division_uses_numeric_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class TableDensity {
            public boolean dense(Object[] cellList, Object[] rowSpace, Object[] columnSpace) {
                return cellList.length > ((long) rowSpace.length * columnSpace.length) / 2;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert (
        "return _j2py_array_length(cell_list) > _j2py_idiv("
        "int(_j2py_array_length(row_space)) * _j2py_array_length(column_space), 2)" in result.source
    )
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_integral_division_uses_method_return_type_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            private int divisor() {
                return 2;
            }

            public int scale(int value) {
                return value / divisor();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv(value, self.divisor())" in result.source
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_integral_division_uses_length_type_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public int lengths(int[] values, String text) {
                return values.length / text.length();
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert (
        "return _j2py_idiv(_j2py_array_length(values), _j2py_utf16_length(text))" in result.source
    )
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_integral_division_uses_jdk_integral_constant_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public int words(int bitCount) {
                return bitCount / Long.SIZE;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv(bit_count, 64)" in result.source
    assert "Long.SIZE" not in result.source
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_integral_division_uses_nested_numeric_expression_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public int words(int[] values) {
                return (values.length - 1) / Long.SIZE;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv((_j2py_array_length(values) - 1), 64)" in result.source
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_integral_division_uses_ordinal_type_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public int bucket(Thread.State state) {
                return state.ordinal() / Long.SIZE;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv(state.ordinal(), 64)" in result.source
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_integral_division_uses_array_access_element_type_certainty() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public int quotient(int[] values) {
                return values[0] / values[1];
            }
        }
        """
    )

    assert result.coverage == 1.0
    assert (
        "return _j2py_idiv(_j2py_array_get(values, 0), _j2py_array_get(values, 1))" in result.source
    )
    assert "division requires numeric type certainty" not in [
        item.reason for item in result.diagnostics.unhandled
    ]
    assert_valid_python(result.source)


def test_floating_point_remainder_infers_float_type() -> None:
    parsed = parse_source(
        """
        public class MathOps {
            public double remainder(double left, double right) {
                return left % right;
            }
        }
        """,
    )
    expression = next(
        node for node in parsed.root.walk() if node.type == "binary_expression" and "%" in node.text
    )
    ctx = TranslationContext(
        cfg=CFG,
        diagnostics=TranslationDiagnostics(),
        variable_types={"left": "float", "right": "float"},
    )

    assert infer_expression_py_type(expression, ctx) == "float"


def test_field_compound_integer_division_uses_truncating_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            private int count;

            public void shrink() {
                this.count /= 2;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "from j2py_runtime import _j2py_idiv" in result.source
    assert "self.count = _j2py_idiv(self.count, 2)" in result.source
    assert "self.count /=" not in result.source
    assert any(
        "integer compound division translated with truncating division" in warning.reason
        for warning in result.diagnostics.warnings
    )
    assert_valid_python(result.source)


def test_field_type_inference_preserves_nested_integer_division_and_long_shift() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            static class Box {
                int count;
                long wide;
            }

            private Box box;

            public int halfBoxCount() {
                return box.count / 2;
            }

            public long shiftBoxWide() {
                return box.wide >>> 4;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv(self.box.count, 2)" in result.source
    assert "return (self.box.wide & 0xFFFFFFFFFFFFFFFF) >> (4 & 0x3F)" in result.source
    assert "__j2py_todo__" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_division_type_inference_reaches_method_and_function_returns() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Function;

        public class MathOps {
            private Function<String, Integer> parser;

            public int localHalf() {
                return value() / 2;
            }

            public int parsedHalf(String text) {
                return parser.apply(text) / 2;
            }

            private int value() {
                return 6;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv(self.value(), 2)" in result.source
    assert "return _j2py_idiv(self.parser.apply(text), 2)" in result.source
    assert "__j2py_todo__" not in result.source
    assert_valid_python(result.source)


def test_ternary_and_object_creation_type_inference_keep_float_and_int_division_distinct() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            static class Box {
                int count;
            }

            public int halfNewBoxCount() {
                return new Box().count / 2;
            }

            public double halfChoice(boolean flag) {
                return (flag ? 1 : 2.0) / 2;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return _j2py_idiv(MathOps.Box().count, 2)" in result.source
    assert "return (1 if flag else 2.0) / 2" in result.source
    assert "return (1 if flag else 2.0) // 2" not in result.source
    assert_valid_python(result.source)


def test_nested_parentheses_around_division_operands_preserve_grouping() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public double halfChoice(boolean flag) {
                return ((flag ? 1 : 2.0)) / 2;
            }

            public double halfSwitch(int value) {
                return ((switch (value) { case 0 -> 4.0; default -> 8.0; })) / 2.0;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return (1 if flag else 2.0) / 2" in result.source
    assert "return 1 if flag else 2.0 / 2" not in result.source
    assert "return (4.0 if value == 0 else 8.0) / 2.0" in result.source
    assert "return 4.0 if value == 0 else 8.0 / 2.0" not in result.source
    assert_valid_python(result.source)


def test_switch_expression_division_operand_preserves_grouping() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public double halfSwitch(int value) {
                return (switch (value) { case 0 -> 4.0; default -> 8.0; }) / 2.0;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return (4.0 if value == 0 else 8.0) / 2.0" in result.source
    assert "return 4.0 if value == 0 else 8.0 / 2.0" not in result.source
    assert_valid_python(result.source)


def test_doubly_parenthesized_ternary_division_keeps_grouping() -> None:
    result = translate_source_with_diagnostics(
        """
        public class MathOps {
            public double halfChoice(boolean flag) {
                return ((flag ? 1 : 2.0)) / 2;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return (1 if flag else 2.0) / 2" in result.source
    assert_valid_python(result.source)


def test_unsigned_right_shift_variants_keep_masks_and_warnings_visible() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Shifts {
            private long bits;
            private int[] values;

            public long shiftLong(long input) {
                return input >>> 3;
            }

            public int shiftUnknown(Object input) {
                return input >>> 1;
            }

            public void shiftField() {
                this.bits >>>= 2;
            }

            public void shiftArray() {
                values[0] >>>= 1;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return (input_ & 0xFFFFFFFFFFFFFFFF) >> (3 & 0x3F)" in result.source
    assert "return (input_ & 0xFFFFFFFF) >> (1 & 0x1F)" in result.source
    assert (
        "_j2py_val = self.bits; self.bits = (_j2py_val & 0xFFFFFFFFFFFFFFFF) >> (2 & 0x3F)"
    ) in result.source
    assert (
        "_j2py_arr_1[_j2py_index_1] = (_j2py_arr_1[_j2py_index_1] & 0xFFFFFFFF) >> (1 & 0x1F)"
    ) in result.source
    assert any(
        warning.reason == "unsigned right shift assumed 32-bit int width; verify operand type"
        for warning in result.diagnostics.warnings
    )
    assert_valid_python(result.source)


def test_null_comparison_uses_python_identity_operators() -> None:
    python_source, coverage = translate_source(
        """
        public class Nulls {
            public boolean present(Object value) {
                return value != null;
            }

            public boolean missing(Object value) {
                return null == value;
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return value is not None" in python_source
    assert "return value is None" in python_source
    assert_valid_python(python_source)


def test_ternary_ignores_inline_comments_near_true_branch() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Ternaries {
            public String choose(boolean flag) {
                return flag ? /* true branch */ "yes" : "no";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert 'return "yes" if flag else "no"' in result.source
    assert "malformed ternary expression" not in result.source
    assert "true branch" not in result.source
    assert_valid_python(result.source)


def test_binary_expression_ignores_line_comments_before_operator() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CommentedBinary {
            public boolean utf8(byte byte2, byte[] bytes, int index) {
                return byte2 > (byte) 0xBF
                    // Third byte trailing-byte test.
                    || bytes[index] > (byte) 0xBF;
            }

            public boolean both(boolean left, boolean right) {
                return left
                    // explanation
                    && right;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "unsupported binary operator" not in result.source
    assert "Third byte trailing-byte test" not in result.source
    assert "return left and right" in result.source
    assert "or _j2py_array_get(bytes_, index) >" in result.source
    assert_valid_python(result.source)

    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    translated = namespace["CommentedBinary"]()
    assert translated.both(True, False) is False
    assert translated.both(True, True) is True


def test_ternary_ignores_inline_comments_near_false_branch() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Ternaries {
            public String choose(boolean flag) {
                return flag ? "yes" : /* false branch */ "no";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert 'return "yes" if flag else "no"' in result.source
    assert "malformed ternary expression" not in result.source
    assert "false branch" not in result.source
    assert_valid_python(result.source)


def test_multiline_ternary_ignores_comments_around_string_concatenation() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Ternaries {
            public String label(boolean enabled, String name) {
                return enabled
                        ? // display name
                          "[" + name + "]"
                        : /* fallback label */
                          "missing:" + name;
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert (
        'return f"[{_j2py_string_value(name)}]" if enabled '
        'else f"missing:{_j2py_string_value(name)}"' in result.source
    )
    assert "malformed ternary expression" not in result.source
    assert "display name" not in result.source
    assert "fallback label" not in result.source
    assert_valid_python(result.source)


def test_stream_with_block_lambda_uses_helper_in_chain() -> None:
    """Phase 1: block lambda in stream (non-rewritten case) uses helper name."""
    # Integration test for block lambda support inside stream chains that don't
    # trigger the listcomp rewrite (e.g. because of block body).
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> complex(List<String> items) {
                return items.stream()
                        .map(s -> { String t = s.trim(); return t.toUpperCase(); })
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    # Pipeline rewrite fails on block -> general path uses the helper name
    assert "def _j2py_lambda_" in python_source
    assert "_j2py_lambda_" in python_source  # name used in map
    assert "stream" in python_source.lower()  # chain visible
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_multidimensional_array_creation_reports_full_coverage() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Arrays {
            public int[][] matrix(int rows, int cols) {
                return new int[rows][cols];
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert result.source.count("__j2py_todo__") == 0
    assert result.source.count("[[0] * cols for _ in range(rows)]") == 1
    assert not result.diagnostics.unhandled


def test_trailing_unsized_array_creation_allocates_outer_shape() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Arrays {
            public int[][] jagged(int rows) {
                return new int[rows][];
            }

            public String[][] names(int rows) {
                return new String[rows][];
            }

            public int[][][] cube(int planes, int rows) {
                return new int[planes][rows][];
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "return [None] * rows" in result.source
    assert "return [[None] * rows for _ in range(planes)]" in result.source
    assert "__j2py_todo__" not in result.source
    assert not result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_caffeine_timerwheel_array_creation_allocates_outer_bucket_shape() -> None:
    result = translate_source_with_diagnostics(
        """
        public class TimerWheel {
            private static final int[] BUCKETS = new int[] { 2, 4, 8 };
            private Object[][] wheel;
            public TimerWheel() {
                wheel = new Object[BUCKETS.length][];
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "self.wheel = [None] * _j2py_array_length(TimerWheel.BUCKETS)" in result.source
    assert not any(
        item.reason == "array creation with unsized dimensions requires allocation handling"
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_interface_default_and_static_methods_translate_to_protocol_bodies() -> None:
    result = translate_source_with_diagnostics(
        """
        public interface Greeter {
            void greet(String name);

            default String greeting(String name) {
                return "Hello " + name;
            }

            default String repeat(String name) {
                greet(name);
                return greeting(name);
            }

            static String systemName() {
                return "j2py";
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert "from typing import Protocol" in result.source
    assert "class Greeter(Protocol):" in result.source
    assert "def greet(self, name: str) -> None: ..." in result.source
    assert "def greeting(self, name: str) -> str:" in result.source
    assert 'return f"Hello {_j2py_string_value(name)}"' in result.source
    assert "self.greet(name)" in result.source
    assert "return self.greeting(name)" in result.source
    assert "@staticmethod" in result.source
    assert "def system_name() -> str:" in result.source
    assert 'return "j2py"' in result.source
    assert not result.diagnostics.unhandled
    assert any(
        diagnostic.reason == "translated interface default method"
        for diagnostic in result.diagnostics.handled
    )
    assert any(
        diagnostic.reason == "translated interface static method"
        for diagnostic in result.diagnostics.handled
    )
    assert_valid_python(result.source)


def test_super_method_receiver_translates_to_super_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Base {
            void endClass() {}
            Object getGenerator(Object resource) { return resource; }
            void setTarget(Object target) {}
            boolean cancel(boolean mayInterrupt) { return mayInterrupt; }
        }

        public class Child extends Base {
            void finish() {
                super.endClass();
            }

            Object generator(Object resource) {
                return super.getGenerator(resource);
            }

            void configure(Object target) {
                super.setTarget(target);
            }

            boolean cancel(boolean mayInterrupt) {
                return super.cancel(mayInterrupt);
            }
        }
        """,
    )

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert not any(
        "unsupported expression super" in diagnostic.reason
        for diagnostic in result.diagnostics.unhandled
    )
    assert "super().end_class()" in result.source
    assert "return super().get_generator(resource)" in result.source
    assert "super().set_target(target)" in result.source
    assert "return super().cancel(may_interrupt)" in result.source
    assert any(
        diagnostic.reason == "translated super expression"
        for diagnostic in result.diagnostics.handled
    )
    assert_valid_python(result.source)


def test_super_method_calls_corpus_construct_reaches_full_coverage() -> None:
    parsed = parse_file(FIXTURES / "corpus" / "constructs" / "SuperMethodCalls.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "super().end_class()" in result.source
    assert "return super().get_generator(resource)" in result.source
    assert_valid_python(result.source)


def test_primitive_int_cast_emits_int_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public int narrow(double x) { return (int) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return int(x)  # cast: (int) - numeric narrowing" in result.source
    assert "verify int narrowing" in result.diagnostics.warnings[0].reason
    assert_valid_python(result.source)


def test_primitive_long_cast_emits_int_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public long widen(int x) { return (long) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return int(x)" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_primitive_byte_cast_emits_signed_narrowing() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public byte truncate(int x) { return (byte) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return ((int(x) & 0xFF) ^ 0x80) - 0x80" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_primitive_short_cast_emits_signed_narrowing() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public short truncate(int x) { return (short) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return ((int(x) & 0xFFFF) ^ 0x8000) - 0x8000" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_primitive_char_cast_emits_chr_with_mask() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public char fromInt(int x) { return (char) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return chr(int(x) & 0xFFFF)" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_primitive_float_cast_emits_float_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public float narrow(double x) { return (float) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return float(x)" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_primitive_double_cast_emits_float_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public double widen(int x) { return (double) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return float(x)" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_reference_cast_emits_typing_cast_with_warning() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public MyType narrow(Object x) { return (MyType) x; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import cast" in result.source
    assert "return cast(MyType, x)  # cast: (MyType)" in result.source
    assert len(result.diagnostics.warnings) == 1
    assert result.diagnostics.warnings[0].reason == (
        "Java reference cast translated to typing.cast; verify runtime type"
    )
    assert_valid_python(result.source)


def test_numeric_cast_does_not_emit_typing_cast_import() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public int narrow(double x) { return (int) x; }
        }
        """,
    )
    assert "from typing import cast" not in result.source
    assert_valid_python(result.source)


def test_cast_expression_comment_is_suppressed_when_line_comments_are_disabled() -> None:
    cfg = CFG.model_copy(update={"emit_line_comments": False})
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public int narrow(double x) { return (int) x; }
        }
        """,
        cfg=cfg,
    )

    assert "return int(x)" in result.source
    assert "# cast:" not in result.source
    assert_valid_python(result.source)


def test_local_variable_cast_emits_trailing_comment() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public String name(Object x) {
                String name = (String) x;
                return name;
            }
        }
        """,
    )

    assert "name = cast(str, x)  # cast: (String)" in result.source
    assert_valid_python(result.source)


def test_condition_cast_comment_stays_on_condition_line() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public int choose(Object x) {
                if ((Integer) x > 0) {
                    return 1;
                }
                return 0;
            }
        }
        """,
    )

    assert "if cast(int, x) > 0:  # cast: (Integer)" in result.source
    assert "return 1  # cast:" not in result.source
    assert_valid_python(result.source)


def test_int_cast_of_char_parameter_emits_ord() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public int code(char c) { return (int) c; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return ord(c)" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_float_cast_of_char_parameter_emits_float_ord() -> None:
    result = translate_source_with_diagnostics(
        """
        public class CastDemo {
            public double asDouble(char c) { return (double) c; }
        }
        """,
    )
    assert result.coverage == 1.0
    assert "return float(ord(c))" in result.source
    assert not result.diagnostics.warnings
    assert_valid_python(result.source)


def test_method_named_forecast_does_not_trigger_cast_import() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Weather {
            public String forecast(int days) { return "sunny"; }
        }
        """,
    )
    assert "from typing import cast" not in result.source
    assert_valid_python(result.source)


# ---------------------------------------------------------------------------
# Assignment-as-expression desugaring (#353)
# ---------------------------------------------------------------------------


def test_simple_assignment_in_null_check_becomes_walrus() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Drain {
            public void drain(java.util.Queue<String> q) {
                String item;
                while ((item = q.poll()) != null) {
                    process(item);
                }
            }
            private void process(String s) {}
        }
        """,
    )
    assert "(item := q.poll()) is not None" in result.source
    assert_valid_python(result.source)


def test_compound_assign_in_binary_condition_is_hoisted() -> None:
    result = translate_source_with_diagnostics(
        """
        public class FreqSketch {
            private int size;
            private int sampleSize;
            public void tryReset(boolean added) {
                if (added && (size += 1) == sampleSize) {
                    doReset();
                }
            }
            private void doReset() {}
        }
        """,
    )
    src = result.source
    assert "self.size += 1" in src
    assert "self.size == self.sample_size" in src
    assert_valid_python(src)


def test_prefix_update_in_binary_condition_is_hoisted() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Timer {
            private int steps;
            private int limit;
            public String nextBucket() {
                return ++steps < limit ? "a" : null;
            }
        }
        """,
    )
    src = result.source
    assert "self.steps += 1" in src
    assert '"a" if self.steps < self.limit else None' in src
    assert_valid_python(src)


def test_field_assignment_in_ternary_branch_is_hoisted() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Lazy {
            private Object cache;
            public Object get() {
                Object v = cache;
                return v != null ? v : (cache = compute());
            }
            private Object compute() { return new Object(); }
        }
        """,
    )
    src = result.source
    assert "self.cache = self.compute()" in src
    assert "if v is not None:" in src
    assert "else:\n            self.cache = self.compute()" in src
    from tests.equivalence.harness import load_translated_module

    lazy = load_translated_module(src, "_Lazy").Lazy()
    lazy.cache = object()
    cached = lazy.cache
    assert lazy.get() is cached
    assert lazy.cache is cached
    assert_valid_python(src)


def test_local_var_assignment_in_not_operand_becomes_walrus() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Strip {
            public void offer(Object e, java.util.Queue<Object> buf) {
                boolean uncontended;
                if (!(uncontended = buf.offer(e))) {
                    retry(e);
                }
            }
            private void retry(Object e) {}
        }
        """,
    )
    src = result.source
    assert "uncontended := buf.offer(e)" in src
    assert "not " in src
    assert_valid_python(src)


def test_nested_assignment_in_assignment_rhs_is_hoisted() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Queue {
            private int size;
            public int insertNext() {
                int insertIndex = size += 1;
                return insertIndex;
            }
        }
        """,
    )
    src = result.source
    assert "self.size += 1" in src
    assert "insert_index = self.size" in src
    assert_valid_python(src)


def test_update_in_local_var_declaration_is_hoisted() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Agg {
            private int i;
            public int nextIndex() {
                int index = i++;
                return index;
            }
        }
        """,
    )
    src = result.source
    # post-increment hoisted; index gets the old value
    assert "self.i += 1" in src
    assert "index = " in src
    assert_valid_python(src)


def test_postfix_update_array_access_preserves_original_index() -> None:
    result = translate_source_with_diagnostics(
        """
        public class PostfixSubscripts {
            private int index;
            private int[] values;

            public PostfixSubscripts(int[] values) {
                this.values = values;
                this.index = 0;
            }

            public int nextValue() {
                return values[index++];
            }

            public int storeValue() {
                int value = values[index++];
                return value;
            }

            public int nestedValue(int[] lookup) {
                return lookup[values[index++]];
            }
        }
        """,
    )

    src = result.source
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert not result.diagnostics.warnings
    assert src.count("_j2py_arr_1 = self.values") == 3
    assert src.count("_j2py_index_1 = self.index") == 3
    assert src.count("_j2py_value_1 = _j2py_array_get(_j2py_arr_1, _j2py_index_1)") == 3
    assert src.count("self.index += 1") == 3
    assert "return _j2py_value_1" in src
    assert "value = _j2py_value_1" in src
    assert "_j2py_arr_2 = lookup" in src
    assert "return _j2py_array_get(_j2py_arr_2, _j2py_value_1)" in src
    assert "self.values[self.index += 1]" not in src
    assert_valid_python(src)

    namespace: dict[str, object] = {}
    exec(compile(src, "<postfix-subscripts>", "exec"), namespace)
    instance = namespace["PostfixSubscripts"]([1, 2, 0])
    assert instance.next_value() == 1  # type: ignore[attr-defined]
    assert instance.store_value() == 2  # type: ignore[attr-defined]
    assert instance.nested_value([10, 11, 12]) == 10  # type: ignore[attr-defined]
    assert instance.index == 3  # type: ignore[attr-defined]


def test_varargs_parameters_are_mutable_inside_method_body() -> None:
    result = translate_source_with_diagnostics(
        """
        public class VarargsMutation {
            public static Object firstOrDefault(Object... args) {
                if (args.length == 0) {
                    args = new Object[] {"fallback"};
                } else {
                    args[0] = "changed";
                }
                return args[0];
            }

            public static String message(String template, Object... args) {
                args[0] = String.valueOf(args[0]);
                return String.format(template, args);
            }
        }
        """,
    )

    src = result.source
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "args = list(args[0])" in src
    assert "args = list(args)" in src
    assert "args = tuple(args[0])" not in src
    assert_valid_python(src)

    namespace: dict[str, object] = {}
    exec(compile(src, "<varargs-mutation>", "exec"), namespace)
    varargs_mutation = namespace["VarargsMutation"]
    assert varargs_mutation.first_or_default() == "fallback"  # type: ignore[attr-defined]
    assert varargs_mutation.first_or_default("old") == "changed"  # type: ignore[attr-defined]
    assert varargs_mutation.message("%s=%X", "n", 10) == "n=A"  # type: ignore[attr-defined]


def test_spread_parameter_format_detection_is_scoped_per_method() -> None:
    result = translate_source_with_diagnostics(
        """
        public class FormatScope {
            public static String varargsMessage(String template, Object... args) {
                return String.format(template, args);
            }

            public static String singleArgMessage(String template, Object args) {
                return String.format(template, args);
            }
        }
        """,
    )

    src = result.source
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return template % tuple(args)" in src
    assert src.count("return template % tuple(args)") == 1
    assert "def single_arg_message(template: str, args: object) -> str:" in src
    assert "return template % args" in src
    assert_valid_python(src)

    namespace: dict[str, object] = {}
    exec(compile(src, "<format-scope>", "exec"), namespace)
    format_scope = namespace["FormatScope"]
    assert format_scope.varargs_message("%s=%X", "n", 10) == "n=A"  # type: ignore[attr-defined]
    assert format_scope.single_arg_message("%s", "ok") == "ok"  # type: ignore[attr-defined]


def test_postfix_update_array_access_evaluates_field_target_receiver_once() -> None:
    result = translate_source_with_diagnostics(
        """
        public class PostfixFieldTarget {
            private int[] values;
            private Cursor cursor;

            public int nextFromCursor() {
                return values[getCursor().index++];
            }

            private Cursor getCursor() {
                return cursor;
            }
        }
        """,
    )

    src = result.source
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "_j2py_arr_1 = self.values" in src
    assert "_j2py_target_1 = self.get_cursor()" in src
    assert "_j2py_index_1 = _j2py_target_1.index" in src
    assert "_j2py_value_1 = _j2py_array_get(_j2py_arr_1, _j2py_index_1)" in src
    assert "_j2py_target_1.index += 1" in src
    assert src.count("self.get_cursor()") == 1
    assert_valid_python(src)


def test_postfix_update_array_assignment_lhs_remains_assignable() -> None:
    result = translate_source_with_diagnostics(
        """
        public class PostfixArrayAssignment {
            public int writeFirst(int[] output) {
                int index = 0;
                output[index++] = 7;
                return output[0] + index;
            }
        }
        """,
    )

    src = result.source
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "index += 1" in src
    assert "output[_j2py_index((index - 1))] = 7" in src
    assert "_j2py_value_" not in src
    assert_valid_python(src)

    namespace: dict[str, object] = {}
    exec(compile(src, "<postfix-array-assignment>", "exec"), namespace)
    assert namespace["PostfixArrayAssignment"]().write_first([0]) == 8


def test_length_field_on_assignment_lhs_is_not_rewritten_to_len_call() -> None:
    result = translate_source_with_diagnostics(
        """
        public class ByteBuffer {
            private int length;

            public ByteBuffer(int n) {
                this.length = n;
            }
        }
        """,
    )
    src = result.source
    assert "self.length = n" in src
    assert "len(self) = " not in src
    assert_valid_python(src)


def test_compound_assign_in_method_argument_is_hoisted() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Iter {
            private int position;
            public String nextValue() {
                return get(position += 1);
            }
            private String get(int idx) { return ""; }
        }
        """,
    )
    src = result.source
    assert "self.position += 1" in src
    assert "self.get(self.position)" in src
    assert_valid_python(src)


def test_field_assignment_in_expression_lambda_is_promoted_to_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        public class Splitter {
            private String prefix;
            private java.util.function.Function<String,String> fn;
            public void process(java.util.Spliterator<String> src) {
                src.tryAdvance(elem -> this.prefix = fn.apply(elem));
            }
        }
        """,
    )
    src = result.source
    assert "self.prefix = self.fn.apply(elem)" in src
    assert_valid_python(src)


def _class_reference_source(reference: str, *, declarations: str = "") -> str:
    return f"""
        import java.util.List;
        import java.util.function.Function;
        import java.util.stream.Collectors;

        public class Refs {{
            static class Animal {{}}
            static class Dog extends Animal {{}}
            enum Color {{ RED }}
            interface Named {{}}
            @interface Marker {{}}
            {declarations}

            static Object ref() {{
                Function<Object, Object> rule = {reference};
                return rule;
            }}

            static List<Object> mapped(List<Object> values) {{
                return values.stream().map({reference}).collect(Collectors.toList());
            }}
        }}
        """


def test_class_literal_references_to_declared_classes_keep_java_results() -> None:
    result = translate_source_with_diagnostics(
        (FIXTURES / "java" / "ClassLiteralReferences.java").read_text()
    )
    refs = assert_module_executes(result.source)["ClassLiteralReferences"]
    dog, animal = refs.Dog(), refs.Animal()

    assert refs.DOGS(dog) is True and refs.DOGS(animal) is False
    is_animal, accepts = refs.animal_rule(), refs.assignable_rule()
    assert is_animal(dog) is True
    assert is_animal("dog") is False and is_animal(None) is False
    assert accepts(refs.Dog) is True and accepts(refs.Animal) is True
    assert accepts(str) is False and accepts(object) is False
    assert refs.owner_rule()(refs()) is True and refs.owner_rule()(dog) is False
    assert refs.animals([dog, "x", None, animal]) == [dog, animal]


def test_class_literal_references_without_a_reliable_identity_are_explicit_gaps() -> None:
    result = translate_source_with_diagnostics(
        (FIXTURES / "java" / "ClassLiteralReferences.java").read_text()
    )
    refs = assert_module_executes(result.source)["ClassLiteralReferences"]

    for call in (
        lambda: refs.IS_STRING("x"),
        lambda: refs.string_rule()(str),
        lambda: refs.qualified_string_rule()("x"),
        lambda: refs.named_rule()("x"),
        lambda: refs.strings(["x"]),
    ):
        with pytest.raises(NotImplementedError, match="untranslated Java construct"):
            call()
    assert [(item.text, item.reason) for item in result.diagnostics.unhandled] == [
        (text, "class literal method reference requires a reliable Python type")
        for text in (
            "String.class::isInstance",
            "String.class::isAssignableFrom",
            "java.lang.String.class::isInstance",
            "Named.class::isInstance",
            "String.class::isInstance",
        )
    ]
    assert result.coverage < 1.0


@pytest.mark.parametrize(
    "reference",
    [
        "String.class::isInstance",
        "(String.class)::isInstance",
        "java.lang.String.class::isAssignableFrom",
        "int.class::isAssignableFrom",
        "int[].class::isInstance",
        "Animal[].class::isInstance",
        "Named.class::isInstance",
        "Marker.class::isInstance",
        "Unknown.class::isInstance",
        "Animal.class::cast",
        "Animal.class::equals",
    ],
)
def test_unreliable_class_literal_reference_never_guesses(reference: str) -> None:
    result = translate_source_with_diagnostics(_class_reference_source(reference))

    assert_valid_python(result.source)
    assert "from j2py_runtime import __j2py_todo__" in result.source
    assert ".class" not in result.source.replace(repr(reference), "")
    assert result.source.count(f"__j2py_todo__({reference!r})") == 2
    assert "isinstance(" not in result.source and "issubclass(" not in result.source
    assert len(result.diagnostics.unhandled) == 2


@pytest.mark.parametrize(
    ("reference", "type_name"),
    [
        ("Animal.class::isInstance", "Refs.Animal"),
        ("(Animal.class)::isInstance", "Refs.Animal"),
        ("Refs.Animal.class::isInstance", "Refs.Animal"),
        ("Color.class::isInstance", "Refs.Color"),
        ("Refs.class::isInstance", "Refs"),
    ],
)
def test_declared_class_literal_reference_is_qualified(reference: str, type_name: str) -> None:
    result = translate_source_with_diagnostics(_class_reference_source(reference))

    assert result.coverage == 1.0
    assert f"rule = lambda value: isinstance(value, {type_name})" in result.source
    assert f"[isinstance(value, {type_name}) for value in values]" in result.source


def test_ambiguous_declared_class_literal_reference_is_not_guessed() -> None:
    result = translate_source_with_diagnostics(
        _class_reference_source(
            "Animal.class::isInstance",
            declarations="static class Other { static class Animal {} }",
        )
    )
    assert result.source.count("__j2py_todo__('Animal.class::isInstance')") == 2


def test_class_literal_reference_tests_the_mapped_stream_value() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Mapped {
            static class Leaf {}
            static class Box { Leaf leaf; }

            static List<Object> filtered(List<Box> boxes) {
                return boxes.stream().map(box -> box.leaf)
                    .filter(Leaf.class::isInstance).collect(Collectors.toList());
            }

            static List<Boolean> remapped(List<Box> boxes) {
                return boxes.stream().map(box -> box.leaf)
                    .map(Leaf.class::isInstance).collect(Collectors.toList());
            }

            static Map<Boolean, List<Object>> grouped(List<Object> values) {
                return values.stream()
                    .collect(Collectors.groupingBy(Leaf.class::isInstance));
            }
        }
        """
    )
    mapped = assert_module_executes(result.source)["Mapped"]
    box = mapped.Box()
    box.leaf = mapped.Leaf()

    assert mapped.filtered([box]) == [box.leaf]
    assert mapped.remapped([box]) == [True]
    assert mapped.grouped([box.leaf, box]) == {True: [box.leaf], False: [box]}


def test_static_class_literal_reference_in_a_nested_class_loads() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Predicate;

        public class Outer {
            static class Deep {
                static class Leaf {}
                static final Predicate<Object> IS_LEAF = Leaf.class::isInstance;
            }
        }
        """
    )
    deep = assert_module_executes(result.source)["Outer"].Deep

    assert "IS_LEAF: Callable[[object], bool] = lambda value: isinstance(" in result.source
    assert deep.IS_LEAF(deep.Leaf()) is True and deep.IS_LEAF(deep()) is False


def test_static_field_calling_a_class_literal_reference_runs_after_the_class() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Predicate;

        public class Outer {
            static class Leaf {}
            static final Predicate<Object> IS_LEAF = Leaf.class::isInstance;
            static final boolean ANSWER = IS_LEAF.test(null);
            static final boolean OPPOSITE = !ANSWER;
            static final int UNRELATED = 3;
            static final boolean SAME = Outer.class == Outer.class;
        }
        """
    )
    outer = assert_module_executes(result.source)["Outer"]

    assert outer.ANSWER is False and outer.OPPOSITE is True
    assert outer.SAME is True
    assert "    UNRELATED: int = 3" in result.source


def test_class_literal_references_in_a_ternary_stay_separate_callables() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Predicate;

        public class Pick {
            static class Animal {}
            static class Dog extends Animal {}

            static Predicate<Object> rule(boolean any) {
                return any ? Animal.class::isInstance : Dog.class::isInstance;
            }
        }
        """
    )
    pick = assert_module_executes(result.source)["Pick"]

    assert pick.rule(True)(pick.Animal()) is True
    assert pick.rule(False)(pick.Animal()) is False
    assert pick.rule(False)(pick.Dog()) is True


def test_nested_conditionals_and_lambda_branches_keep_java_grouping() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.function.Function;

        public class Grouping {
            static int bare(boolean p, boolean q) { return p ? q ? 1 : 2 : 3; }
            static int parens(boolean p, boolean q) { return p ? (q ? 1 : 2) : 3; }
            static int leading(boolean p, int a, int b) {
                return p ? (a + b) * 2 > 6 ? (a + b) * 3 : 0 : -1;
            }
            static int last(boolean p, boolean q) { return p ? 1 : q ? 2 : 3; }
            static int condition(boolean p, boolean q) { return (p ? q : !q) ? 1 : 2; }
            static int both(boolean p, boolean q) { return p ? (q ? 1 : 2) : (q ? 3 : 4); }
            static Function<Integer, Integer> pick(boolean p) {
                return p ? x -> x + 1 : y -> y * 2;
            }
            static Function<Integer, Integer> choose(int k) {
                return switch (k) { case 1 -> x -> x + 1; default -> y -> y * 2; };
            }
            static int arm(int k, boolean q) {
                return switch (k) { case 1 -> q ? 1 : 2; default -> 3; };
            }
        }
        """
    )
    grouping = assert_module_executes(result.source)["Grouping"]

    for p in (True, False):
        for q in (True, False):
            nested = (1 if q else 2) if p else 3
            assert grouping.bare(p, q) == nested and grouping.parens(p, q) == nested
            assert grouping.last(p, q) == (1 if p else (2 if q else 3))
            assert grouping.condition(p, q) == (1 if p == q else 2)
            assert grouping.both(p, q) == (nested if p else (3 if q else 4))
    assert [grouping.leading(p, 2, b) for p in (True, False) for b in (2, 1)] == [12, 0, -1, -1]
    assert grouping.pick(True)(5) == 6 and grouping.pick(False)(5) == 10
    assert grouping.choose(1)(5) == 6 and grouping.choose(2)(5) == 10
    assert [grouping.arm(k, q) for k in (1, 2) for q in (True, False)] == [1, 2, 3, 3]
