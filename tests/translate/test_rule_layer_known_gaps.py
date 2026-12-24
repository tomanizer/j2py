"""Unit tests documenting known rule-layer translation bugs.

Each test covers a previously broken semantic translation edge so the rule layer cannot
regress silently.

These tests are fast (no JDK, no LLM, no subprocess) and run in the normal suite via
``make check``.
"""

from __future__ import annotations

import ast
from pathlib import Path

from j2py.analyze.symbols import extract_symbols
from j2py.parse.java_ast import parse_file
from j2py.translate.skeleton import translate_skeleton_with_diagnostics
from tests.translate.skeleton.helpers import (
    CFG,
    translate_source,
    translate_source_with_diagnostics,
)

CFG_FIXTURES = Path(__file__).parents[1] / "fixtures"

# ---------------------------------------------------------------------------
# Bug 1: Parentheses dropped in arithmetic expressions
# ---------------------------------------------------------------------------


def test_parenthesized_arithmetic_grouping_preserved() -> None:
    """(a + b) * 2 must translate with grouping intact, not drop the parens."""
    src, _ = translate_source("""
    public class Calc {
        public static int run(int a, int b) {
            return (a + b) * 2;
        }
    }
    """)
    assert "(_j2py_signed(a + b, 32)) * 2" in src


def test_nested_parenthesized_grouping_preserved() -> None:
    src, _ = translate_source("""
    public class Calc {
        public static int run(int a, int b, int c, int d) {
            return (a - b) * (c + d);
        }
    }
    """)
    assert "(_j2py_signed(a - b, 32)) * (_j2py_signed(c + d, 32))" in src


def test_right_hand_division_grouping_preserved_under_multiplication() -> None:
    src, _ = translate_source("""
    public class Calc {
        public static int run(int a, int b, int c) {
            return a * (b / c);
        }
    }
    """)
    assert "a * (_j2py_idiv(b, c))" in src
    assert "a * b // c" not in src


# ---------------------------------------------------------------------------
# Bug 2: Compound integer division emits /= (float) instead of truncating int division
# ---------------------------------------------------------------------------


def test_compound_int_division_uses_truncating_helper() -> None:
    """x /= 6 on a Java int must truncate toward zero, not use Python /= or //=."""
    src, _ = translate_source("""
    public class Div {
        public static int run() {
            int x = 20;
            x /= 6;
            return x;
        }
    }
    """)
    assert "from j2py_runtime import _j2py_idiv" in src
    assert "x = _j2py_idiv(x, 6)" in src
    assert "//=" not in src
    assert "/=" not in src


def test_compound_negative_int_division_uses_truncating_helper() -> None:
    src, _ = translate_source("""
    public class Div {
        public static int run() {
            int x = -20;
            x /= 6;
            return x;
        }
    }
    """)
    assert "x = -20" in src
    assert "x = _j2py_idiv(x, 6)" in src


# ---------------------------------------------------------------------------
# Bug 3: Collection-method lowering fires on user-defined .add() methods
# ---------------------------------------------------------------------------


def test_user_defined_add_method_not_lowered_to_append() -> None:
    src, _ = translate_source("""
    public class Counter {
        private int value = 0;
        public void add(int n) { value += n; }
        public int getValue() { return value; }
        public static void main(String[] args) {
            Counter c = new Counter();
            c.add(5);
        }
    }
    """)
    assert ".add(5)" in src or ".add(" in src
    assert ".append(5)" not in src


def test_list_field_add_still_lowers_to_append() -> None:
    src, _ = translate_source("""
    import java.util.ArrayList;
    import java.util.List;

    public class Names {
        private List<String> values = new ArrayList<>();
        public void addName(String value) {
            values.add(value);
        }
    }
    """)
    assert "self.values.append(value)" in src
    assert "self.values.add(value)" not in src


def test_overload_dispatch_probe_append_char_string_translates_cleanly() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "OverloadDispatchProbe.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "from typing import Self, overload" in result.source
    assert "if len(args) == 2 and _j2py_is_char(args[1]):" in result.source
    assert "overloaded method append requires manual dispatch" not in {
        diagnostic.reason for diagnostic in result.diagnostics.unhandled
    }
    assert "NotImplementedError" not in result.source


# ---------------------------------------------------------------------------
# Bug 4: Builtin-clash rename renames def but not call site
# ---------------------------------------------------------------------------


def test_builtin_clash_rename_consistent_at_def_and_call_site() -> None:
    """A user method named 'sum' must have matching name at def and call site."""
    src, _ = translate_source("""
    public class Stats {
        public int sum(int a, int b) { return a + b; }
        public static void main(String[] args) {
            Stats s = new Stats();
            System.out.println(s.sum(3, 4));
        }
    }
    """)
    has_def_sum_ = "def sum_(" in src
    has_call_sum_ = ".sum_(" in src
    has_def_sum = "def sum(" in src
    has_call_sum = ".sum(" in src
    assert (has_def_sum_ and has_call_sum_) or (has_def_sum and has_call_sum), (
        f"def and call site names diverge:\ndef sum_={has_def_sum_}, call .sum_={has_call_sum_}, "
        f"def sum={has_def_sum}, call .sum={has_call_sum}\n\n{src}"
    )


def test_builtin_clash_rename_consistent_for_sibling_top_level_class() -> None:
    src, _ = translate_source("""
    class Stats {
        public int sum(int a, int b) { return a + b; }
    }
    public class UseStats {
        public static void main(String[] args) {
            Stats s = new Stats();
            System.out.println(s.sum(3, 4));
        }
    }
    """)
    assert "def sum_(" in src
    assert ".sum_(3, 4)" in src
    assert ".sum(3, 4)" not in src


def test_builtin_clash_rename_consistent_for_same_class_receiver() -> None:
    src, _ = translate_source("""
    public class Stats {
        public int sum(int a, int b) { return a + b; }
        public int call(Stats other) {
            return other.sum(3, 4);
        }
    }
    """)
    assert "def sum_(" in src
    assert "return other.sum_(3, 4)" in src


def test_LineCommentInExpression_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "LineCommentInExpression.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return [0, 1, 2]" in result.source
    assert 'return ["alpha", "beta"]' in result.source
    assert "# nop" not in result.source
    assert "# first" not in result.source
    assert "unsupported expression line_comment" not in result.source
    assert "__j2py_todo__" not in result.source


def test_AmbiguousGetProbe_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "AmbiguousGetProbe.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return calendar.get(Calendar.DAY_OF_MONTH)" in result.source
    assert "return values[index]" in result.source
    assert "return values.get(key)" in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_ApiGetReceivers_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "ApiGetReceivers.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return self.byte_buffer.get(index)" in result.source
    assert "return self.counts.get(index)" in result.source
    assert "return values.get(index)" in result.source
    assert "byte_buffer[index]" not in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_IndexedPredicateGetReceivers_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(
        CFG_FIXTURES / "corpus" / "constructs" / "IndexedPredicateGetReceivers.java",
    )
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return self.bit_set.get(index)" in result.source
    assert "return flags.get(index)" in result.source
    assert "bit_set[index]" not in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_ReceiverGetCategories_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "ReceiverGetCategories.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return values[index]" in result.source
    assert "return values.get(key)" in result.source
    assert "return self.bit_set.get(index)" in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_ChainedGetReceiverType_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "ChainedGetReceiverType.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return self.mapping.get_attributes()[attribute_index]" in result.source
    assert "get_attributes().get(" not in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_ClassKeyedRegistryGet_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "ClassKeyedRegistryGet.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "for customizer in registry.get(ClassKeyedRegistryGet.Customizer):" in result.source
    assert "registry[ClassKeyedRegistryGet.Customizer]" not in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_StaticFactoryGetChain_fixture_translates_without_unhandled_diagnostics() -> None:
    parsed = parse_file(CFG_FIXTURES / "corpus" / "constructs" / "StaticFactoryGetChain.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert (
        "return StaticFactoryGetChain.MergedAnnotations.from_(annotation).get(annotation_type)"
        in result.source
    )
    assert "MergedAnnotations.from_(annotation)[" not in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source
    assert "__j2py_todo__" not in result.source


def test_map_returning_receiver_chain_get_stays_mapping_access() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Map;

        public class CacheViewGetProbe {
            private Cache cache;

            public Object value(String key) {
                return cache.asMap().get(key);
            }

            interface Cache {
                Map<String, Object> asMap();
            }
        }
        """,
    )

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "return self.cache.as_map().get(key)" in result.source
    assert "self.cache.as_map()[key]" not in result.source
    assert "ambiguous get invocation requires receiver collection type" not in result.source


# ---------------------------------------------------------------------------
# Bug 5: for-loop with <= bound falls back to while-loop where continue skips increment
# ---------------------------------------------------------------------------


def test_for_loop_le_bound_with_continue_translates_to_range() -> None:
    """for (int i=1; i<=5; i++) with a continue must not produce a while-loop."""
    src, _ = translate_source("""
    public class Loop {
        public static int run() {
            int total = 0;
            for (int i = 1; i <= 5; i++) {
                if (i == 3) continue;
                total += i;
            }
            return total;
        }
    }
    """)
    assert "for i in range(" in src
    assert "while" not in src


def test_for_loop_le_bound_parenthesizes_non_atomic_stop() -> None:
    src, _ = translate_source("""
    public class Loop {
        public static int run(boolean flag) {
            int total = 0;
            for (int i = 0; i <= (flag ? 2 : 3); i++) {
                total += i;
            }
            return total;
        }
    }
    """)
    assert "for i in range(0, (2 if flag else 3) + 1):" in src
    assert "for i in range(0, 2 if flag else 3 + 1):" not in src


def test_outer_capturing_nested_class_constructor_passes_self_with_args() -> None:
    src, _ = translate_source("""
    public class Outer {
        private int base = 2;
        class Inner {
            private int value;
            Inner(int value) { this.value = value; }
            int total() { return Outer.this.base + value; }
        }
        public int run() {
            Inner inner = new Inner(3);
            return inner.total();
        }
    }
    """)
    assert "def __init__(self, _outer_self: object, value: int) -> None:" in src
    assert "self._outer_self = _outer_self" in src
    assert "inner = self.Inner(self, 3)" in src
    assert "return self._outer_self.base + self.value" in src


def test_outer_capturing_local_class_constructor_passes_self() -> None:
    src, coverage = translate_source("""
    public class Outer {
        private int base = 2;
        private void touch() {}

        public Object make() {
            class Local {
                int total() { return Outer.this.base; }
                void call() { Outer.this.touch(); }
            }
            return new Local();
        }
    }
    """)
    assert coverage == 1.0
    assert "class Local:" in src
    assert "def __init__(self, _outer_self: object) -> None:" in src
    assert "self._outer_self = _outer_self" in src
    assert "return self._outer_self.base" in src
    assert "self._outer_self.touch()" in src
    assert "return Local(self)" in src
    assert "qualified outer this requires captured outer self" not in src


# ---------------------------------------------------------------------------
# Diagnostic accuracy: graduated assert statements are handled by the rule layer
# ---------------------------------------------------------------------------


def test_assert_statement_translates_without_unhandled_diagnostic() -> None:
    result = translate_source_with_diagnostics("""
    public class Probe {
        public void run() {
            assert 1 == 1 : "unreachable";
            assert true;
        }
    }
    """)
    assert 'assert 1 == 1, "unreachable"' in result.source
    assert "assert True" in result.source
    assert not any(d.node_type == "assert_statement" for d in result.diagnostics.unhandled)
    assert result.coverage == 1.0


def test_signed_integral_operators() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class Calc {
        public static int literal() { return -5 / 2 + 5 % -2; }
        public static long divide(long x, long y) { return x / y; }
        public static int quotient(int x, int y) { return x / y; }
        public static long remainder(long x, long y) { return x % y; }
        public static int compound(int x, int y) { x %= y; return x; }
        public static int update(int[] xs, int i) { xs[i++] /= 2; return i; }
    }
    """)
    calc = load_translated_module(src, "_SignedCalc").Calc
    for x, y, q, r in [(-5, 2, -2, -1), (5, -2, -2, 1), (-5, -2, 2, -1), (5, 2, 2, 1)]:
        assert calc.divide(x, y) == q
        assert calc.remainder(x, y) == calc.compound(x, y) == r
    assert calc.literal() == -1
    assert calc.divide(9223372036854775807, 3) == 3074457345618258602
    assert calc.divide(-2147483648, -1) == 2147483648
    assert calc.quotient(-2147483648, -1) == -2147483648
    assert calc.divide(-9223372036854775808, -1) == -9223372036854775808
    for operation in (calc.divide, calc.remainder, calc.compound):
        with pytest.raises(ZeroDivisionError):
            operation(1, 0)
    xs = [-5, 3]
    assert calc.update(xs, 0) == 1
    assert xs == [-2, 3]


def test_array_bounds_and_single_evaluation() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class Bounds {
        public static int read(int[] a, int i) { return a[i]; }
        public static void write(int[] a, int i) { a[i] = 7; }
        public static void update(int[] a, int i) { a[i]++; }
        public static void add(int[] a, int i) { a[i] += 5; }
        public static int advance(int[] a, int i) { a[i++]++; return i; }
        public static int post(int[] a, int i) { return a[i++]++; }
    }
    """)
    cls = load_translated_module(src, "_Bounds").Bounds
    values = [10, 20]
    for method in (cls.read, cls.write, cls.update, cls.add, cls.advance, cls.post):
        for index in (-1, 2):
            with pytest.raises(IndexError):
                method(values, index)
            assert values == [10, 20]
    assert cls.advance(values, 0) == 1
    assert cls.post(values, 1) == 20
    assert values == [11, 21]


def test_array_read_order_and_null_catches() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class Reads {
        static int[] source(int[] values, int[] calls) {
            calls[0] = calls[0] * 10 + 1;
            return values;
        }
        static int index(int i, int[] calls) {
            calls[0] = calls[0] * 10 + 2;
            return i;
        }
        public static int read(int[] values, int i, int[] calls) {
            try {
                return source(values, calls)[index(i, calls)];
            } catch (ArrayIndexOutOfBoundsException ex) {
                return -1;
            } catch (NullPointerException ex) {
                return -2;
            }
        }
        public static int position(int[] values, int i) {
            try {
                return values[i++];
            } catch (NullPointerException ex) {
                return i;
            }
        }
        public static int before(int[] values, int[] cursor) {
            return values[cursor[0]++];
        }
        public static int increment(int[] values, int i) {
            return choose(values, i)[++i];
        }
        static int[] choose(int[] values, int i) {
            return i == 0 ? values : null;
        }
        public static int divide(int[] values, int x) {
            return values[1 / x];
        }
        public static int size(String value) {
            try {
                return value.length();
            } catch (java.lang.NullPointerException ex) {
                return -2;
            }
        }
    }
    """)
    reads = load_translated_module(src, "_Reads").Reads
    for values, i, expected in ((None, -1, -2), (None, 0, -2), ([], -1, -1), ([7], 0, 7)):
        calls = [0]
        assert reads.read(values, i, calls) == expected
        assert calls == [12]
    assert reads.position(None, 4) == 5
    assert reads.increment([7, 8], 0) == 8
    cursor = [0]
    assert reads.before([9], cursor) == 9
    assert cursor == [1]
    with pytest.raises(AttributeError):
        reads.before(None, cursor)
    assert cursor == [2]
    with pytest.raises(ZeroDivisionError):
        reads.divide(None, 0)
    assert reads.size(None) == -2


def test_conditional_array_reads_keep_receiver_and_index_in_selected_branch() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source((CFG_FIXTURES / "java/LazyReads.java").read_text())
    reads = load_translated_module(src, "_LazyReads").LazyReads
    assert reads.both(False, None) is False
    assert reads.both(True, [-1, 1]) is True
    assert reads.either(True, None) is True
    assert reads.either(False, [1]) is True
    with pytest.raises(ValueError):
        reads.both(True, None)
    assert reads.choose(True, [7, 8], None) == 9
    assert reads.choose(False, None, [7, 8]) == 8
    assert reads.nested(False, False, None) is False
    assert reads.nested(True, True, None) is True
    assert reads.nested(True, False, [1, 0]) is False
    assert reads.alternative(True, True, None) == 7
    assert reads.alternative(False, False, None) == 0
    assert reads.alternative(False, True, [-1, 2]) == 1
    assert reads.count([1, 3, 2]) == 3
    assert reads.count([1, 0, 9]) == 1
    assert reads.count([]) == 0
    with pytest.raises(AttributeError):
        reads.count(None)


def test_ordered_array_reads_preserve_preceding_operands_and_arguments() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class OrderedReads {
        static int fail() { throw new IllegalStateException("first"); }
        static int[] load() { throw new IllegalArgumentException("second"); }
        static String text() { throw new IllegalStateException("receiver"); }
        static int combine(int a, int b, int c) { return a * 100 + b * 10 + c; }
        public static int add() {
            int i = 0;
            return fail() + load()[++i];
        }
        public static int call() {
            int i = 0;
            return combine(i, fail(), load()[++i]);
        }
        public static char receiver() {
            int i = 0;
            return text().charAt(load()[++i]);
        }
        public static int args(int[] values) {
            int i = 0;
            return combine(i, values[++i], values[i++]);
        }
        public static int sumAt(int[] values) {
            int i = 0;
            return i + values[++i];
        }
        public static String label(int[] values) {
            int i = 0;
            return "i=" + i + " value=" + values[++i];
        }
        static int next(int[] calls) {
            int position = calls[0];
            calls[0] = position + 1;
            return position;
        }
        public static String window(char[] chars, int[] offsets, int[] calls) {
            return new String(chars, offsets[next(calls)], 1);
        }
        public static String fresh(String[] values) {
            int i = 0;
            String value = new String(values[++i]);
            return value + i;
        }
        public static int ratio(int[] data) {
            int i = 1;
            return i / data[++i];
        }
        public static int shift(int[] data) {
            int i = 8;
            return i >>> data[i++];
        }
        public static int charSum(char[] data) {
            int i = 0;
            return i + data[++i];
        }
        public static int[] items(int[] values) {
            int i = 0;
            return new int[]{i, values[i++], i, values[++i]};
        }
    }
    """)
    reads = load_translated_module(src, "_OrderedReads").OrderedReads
    for method in (reads.add, reads.call, reads.receiver):
        with pytest.raises(RuntimeError):
            method()
    assert reads.args([4, 5, 6]) == 55
    assert reads.sum_at([4, 5, 6]) == 5
    assert reads.label([4, 5, 6]) == "i=0 value=5"
    assert reads.items([4, 5, 6]) == [0, 4, 1, 6]
    assert reads.fresh(["a", "b", "c"]) == "b1"
    calls = [0]
    assert reads.window(list("abc"), [0, 1], calls) == "a"
    assert calls == [1]
    assert reads.ratio([0, 0, 1]) == 1
    assert reads.shift([0] * 9) == 8
    assert reads.char_sum(["A", "B"]) == 66


def test_array_reads_in_for_and_do_while_conditions() -> None:
    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class LoopReads {
        public static int countPositive(int[] values) {
            int i = 0;
            int count = 0;
            for (; i < values.length && values[i++] > 0; count++) {
                if (count > values.length) { return -1; }
            }
            return count;
        }
        public static int last(int[] values) {
            int i = 0;
            do {
                if (i == values.length) { return i; }
            } while (values[i++] > 0);
            return i;
        }
        public static int changingBound(int[] limits) {
            int j = 0;
            for (int i = 0; i < limits[j++]; i++) { }
            return j;
        }
    }
    """)
    loops = load_translated_module(src, "_LoopReads").LoopReads
    assert loops.count_positive([]) == 0
    assert loops.count_positive([1, 2, 0]) == 2
    assert loops.last([4, 0, 2]) == 2
    assert loops.last([]) == 0
    assert loops.changing_bound([4, 1]) == 2


def test_implicit_null_uses_the_jdk_mapping_and_flags_unknown_exceptions() -> None:
    from tests.equivalence.harness import load_translated_module

    source = """
    import vendor.NullPointerException;
    class Reads {
        static int size(int[] a) {
            try { return a.length; }
            catch (java.lang.NullPointerException ex) { return -1; }
        }
        static int value(int[] a) {
            try { return a[0]; }
            catch (java.lang.NullPointerException ex) { return -1; }
        }
    }
    """
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map.update(
        {"NullPointerException": "RuntimeError", "vendor.NullPointerException": "KeyError"}
    )
    result = translate_source_with_diagnostics(source, cfg=cfg)
    assert "null_error=RuntimeError" in result.source
    assert "except RuntimeError" in result.source
    reads = load_translated_module(result.source, "_MappedReads").Reads
    assert reads.value(None) == -1
    assert reads.value([8]) == 8
    assert reads.size(None) == -1
    assert reads.size([8]) == 1

    cfg.exception_map["NullPointerException"] = "custom.Error"
    result = translate_source_with_diagnostics(
        "class Reads { static int size(String s) { return s.length(); } }", cfg=cfg
    )
    assert "custom.Error" not in result.source
    assert any("implicit NullPointerException" in w.reason for w in result.diagnostics.warnings)


def test_null_string_concatenation() -> None:
    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class Labels {
        public static String text(String value) { return "x" + null + value; }
        public static String join(String a, String b) { return a + b; }
        public static String labelSum(int a, int b, String s) { return a + b + s + a + b; }
        public static String lines(String s) { return "a\\n" + s; }
    }
    """)
    labels = load_translated_module(src, "_Labels").Labels
    assert labels.text(None) == "xnullnull"
    assert labels.join(None, "b") == "nullb"
    assert labels.label_sum(1, 2, None) == "3null12"
    assert labels.label_sum(1, 2, "x") == "3x12"
    assert labels.lines(None) == "a\nnull"


def test_java_signed_widths_and_checked_math() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    src, _ = translate_source("""
    public class Width {
        public static int add(int x, int y) { return x + y; }
        public static int neg(int x) { return -x; }
        public static long sub(long x, int y) { return x - y; }
        public static long mixed(int x, long y) { return x + 1 + y; }
        public static long times(long x) { return x * 2; }
        public static int narrow(long x) { return (int)x; }
        public static int checked(int x) { return Math.incrementExact(x); }
        public static long product(long x) { return Math.multiplyExact(x, 2); }
        public static int convert(long x) { return Math.toIntExact(x); }
    }
    """)
    cls = load_translated_module(src, "_Widths").Width
    assert cls.add(2147483647, 1) == -2147483648
    assert cls.neg(-2147483648) == -2147483648
    assert cls.sub(-9223372036854775808, 1) == 9223372036854775807
    assert cls.mixed(2147483647, 1) == -2147483647
    assert cls.times(9223372036854775807) == -2
    assert cls.narrow(4294967295) == -1
    assert cls.checked(0) == 1
    for method, value in (
        (cls.checked, 2147483647),
        (cls.product, 9223372036854775807),
        (cls.convert, 2147483648),
    ):
        with pytest.raises(OverflowError):
            method(value)


def test_string_index_operations_use_utf16_boundaries() -> None:
    import pytest

    from tests.equivalence.harness import load_translated_module

    result = translate_source_with_diagnostics("""
    public class Units {
        public static char unit(String s, int i) { return s.charAt(i); }
        public static int point(String s, int i) { return s.codePointAt(i); }
        public static String part(String s, int i, int j) { return s.substring(i, j); }
        public static String tail(String s, int i) { return s.substring(i); }
        public int count(String[] strings) { return strings.length; }
        public int size(CharSequence seq) { return seq.length(); }
    }
    """)
    assert "return _j2py_array_length(strings)" in result.source
    assert any("UTF-16 length" in w.reason for w in result.diagnostics.warnings)
    units = load_translated_module(result.source, "_Units").Units
    assert units().count(["😀"]) == 1
    for method, args in (
        (units.unit, (-1,)),
        (units.point, (0,)),
        (units.part, (1, 0)),
        (units.tail, (0,)),
    ):
        with pytest.raises(AttributeError):
            method(None, *args)
    assert units.unit("a😀b", 1) == "\ud83d"
    assert units.point("a😀b", 1) == 0x1F600
    assert units.point("a😀b", 2) == 0xDE00
    assert units.part("a😀b", 1, 3) == "😀"
    assert units.tail("a😀b", 2) == "\ude00b"
    with pytest.raises(IndexError):
        units.unit("abc", -1)
    with pytest.raises(IndexError):
        units.point("😀", 2)
    for start, end in [(-1, 2), (2, 1), (0, 4)]:
        with pytest.raises(IndexError):
            units.part("abc", start, end)
