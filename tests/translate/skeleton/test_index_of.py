"""indexOf and lastIndexOf on strings, lists and project classes (issue 988)."""

import pytest

from tests.translate.skeleton.helpers import (
    assert_module_executes,
    translate_source_with_diagnostics,
)

_SOURCE = """
import java.util.*;
class C {
    static class Key {
        int id;
        Key(int id) { this.id = id; }
        @Override public boolean equals(Object o) { return o instanceof Key && ((Key) o).id == id; }
        @Override public int hashCode() { return id; }
    }
    static class Own { int indexOf(String s) { return 7; } int lastIndexOf(String s) { return 8; } }
    static List<String> names() { return Arrays.asList("a", "b", null, "a"); }
    List<String> field = new ArrayList<>(names());
    static int go() { return %s; }
}
"""


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ('names().indexOf("a")', 0),
        ('names().lastIndexOf("a")', 3),
        ("names().indexOf(null)", 2),
        ('names().indexOf("z")', -1),
        ('names().lastIndexOf("z")', -1),
        ('new C().field.lastIndexOf("b")', 1),
        ("Arrays.asList(new Key(3), new Key(1)).indexOf(new Key(1))", 1),
        ("new ArrayList<Object>(Arrays.asList(1, true)).indexOf(true)", 1),
        ('"banana".indexOf("an")', 1),
        ('new StringBuilder("banana").indexOf("an")', 1),
        ('new StringBuilder("banana").lastIndexOf("an")', 3),
        ('new StringBuilder("banana").indexOf("an", 2)', 3),
        ('"banana".lastIndexOf("an")', 3),
        ("\"banana\".lastIndexOf('n')", 4),
        ('"banana".lastIndexOf("z")', -1),
        ('"banana".lastIndexOf("an", 2)', 1),
        ('"banana".lastIndexOf("an", 3)', 3),
        ('"banana".lastIndexOf("an", -4)', -1),
        ('"banana".lastIndexOf("", 99)', 6),
        ("\"banana\".lastIndexOf('b', 0)", 0),
        ('new Own().indexOf("a") + new Own().lastIndexOf("a")', 15),
    ],
)
def test_index_of_by_receiver(expression: str, expected: int) -> None:
    result = translate_source_with_diagnostics(_SOURCE % expression)
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["C"].go() == expected, result.source


def test_index_of_a_code_point() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            static int first(String s, int c) { return s.indexOf(c); }
            static int from(String s, int c, int at) { return s.indexOf(c, at); }
            static int last(String s, int c) { return s.lastIndexOf(c); }
            static int before(String s, int c, int at) { return s.lastIndexOf(c, at); }
        }"""
    )
    c = assert_module_executes(result.source)["C"]
    assert (c.first("banana", 97), c.from_("banana", 97, 2)) == (1, 3)
    assert (c.last("banana", 97), c.before("banana", 97, 4)) == (5, 3)


_EDGE_SOURCE = """
import java.util.*;
class D {
    static class Base {
        @Override public boolean equals(Object o) { return o instanceof Base; }
        @Override public int hashCode() { return 1; }
    }
    static class Child extends Base {
        @Override public boolean equals(Object o) { return o instanceof Child; }
        @Override public int hashCode() { return 1; }
    }
    record Point(int x) { }
    static List<Base> child() { return new ArrayList<>(Arrays.asList(new Child())); }
    static List<Base> base() { return new ArrayList<>(Arrays.asList(new Base())); }
    static List<Double> doubles() {
        return new ArrayList<>(Arrays.asList(0.0, Double.parseDouble("NaN")));
    }
    static int first(String s, int c) { return s.indexOf(c); }
    static int from(String s, int c, int at) { return s.indexOf(c, at); }
    static int last(String s, int c) { return s.lastIndexOf(c); }
    static int before(String s, int c, int at) { return s.lastIndexOf(c, at); }
    static int boxed(String s, Integer c) { return s.indexOf(c) * 10 + s.lastIndexOf(c); }
    static List<List<Object>> nested() {
        return new ArrayList<>(Arrays.asList(
            Arrays.asList(1), Arrays.asList(1, null), Arrays.asList(0.0)));
    }
    static int[] one = {1};
    static List<int[]> arrays() { return new ArrayList<>(Arrays.asList(new int[] {2}, one)); }
    static int find(int[] a) { return arrays().indexOf(a) * 10 + arrays().lastIndexOf(a); }
    static int go() { return %s; }
}
"""


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ('"\\uD83D\\uDE00a".lastIndexOf("a")', 2),
        ("\"\\uD83D\\uDE00a\".lastIndexOf('a')", 2),
        ("nested().indexOf(Arrays.asList(true, null))", -1),
        ("nested().indexOf(Arrays.asList(1, null))", 1),
        ("nested().lastIndexOf(Arrays.asList(1))", 0),
        ("nested().indexOf(Arrays.asList(-0.0))", -1),
        ('new StringBuilder("\\uD83D\\uDE00a").indexOf("a")', 2),
        ('new StringBuilder("abca").indexOf("a", 1)', 3),
        ("find(one)", 11),
        ("find(new int[] {1})", -11),
        ("arrays().indexOf(new int[] {1})", -1),
        ("arrays().indexOf(one)", 1),
        ('"abca".lastIndexOf("a", (char) 1)', 0),
        ("\"abca\".lastIndexOf('a', 'b')", 3),
        ('first("abc", -1)', -1),
        ('from("abc", 0x110000, 1)', -1),
        ('last("abc", -1)', -1),
        ('before("abc", 0x110000, 2)', -1),
        ('first("ab\\uD83D\\uDE00c", 0x1F600)', 2),
        ('last("ab\\uD83D\\uDE00c", 0x1F600)', 2),
        ('before("banana", 97, -1)', -1),
        ('before("banana", 97, 99)', 5),
        ('boxed("banana", 97)', 15),
        ('doubles().indexOf(Double.parseDouble("NaN"))', 1),
        ('doubles().lastIndexOf(Double.parseDouble("NaN"))', 1),
        ("doubles().indexOf(-0.0)", -1),
        ("doubles().lastIndexOf(-0.0)", -1),
        ("doubles().indexOf(0.0)", 0),
        ("child().indexOf(new Base())", 0),
        ("child().lastIndexOf(new Base())", 0),
        ("base().indexOf(new Child())", -1),
        ("Arrays.asList(new Point(1), new Point(2)).indexOf(new Point(2))", 1),
    ],
)
def test_index_of_edge_cases_match_java(expression: str, expected: int) -> None:
    result = translate_source_with_diagnostics(_EDGE_SOURCE % expression)
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["D"].go() == expected, result.source


def test_index_of_an_unknown_receiver_asks_for_review() -> None:
    result = translate_source_with_diagnostics(
        "class C { static int go(Foo f) { return f.items().indexOf(1) + f.name.lastIndexOf(1); } }"
    )
    reasons = [warning.reason for warning in result.diagnostics.warnings]
    assert sum("receiver" in reason for reason in reasons) == 2


def test_index_of_a_null_list_fails_as_in_java() -> None:
    result = translate_source_with_diagnostics(
        "import java.util.*; class C { static int go(List<String> l) { return l.indexOf(null); } }"
    )
    with pytest.raises(AttributeError):
        assert_module_executes(result.source)["C"].go(None)


@pytest.mark.parametrize("name", ["String", "StringBuilder", "StringBuffer"])
def test_project_class_named_like_a_text_class_keeps_its_methods(name: str) -> None:
    result = translate_source_with_diagnostics(
        f"""class Outer {{
            static class {name} {{
                int indexOf(int value) {{ return 6; }}
                int lastIndexOf(int value) {{ return 7; }}
                int lastIndexOf(int value, int start) {{ return 8; }}
            }}
            static int go({name} text) {{
                return text.indexOf(1) * 100 + text.lastIndexOf(1) * 10 + text.lastIndexOf(1, 2);
            }}
        }}"""
    )
    outer = assert_module_executes(result.source)["Outer"]
    assert outer.go(getattr(outer, name)()) == 678, result.source


@pytest.mark.parametrize("target", ['"a"', "'a'", "97"])
def test_last_index_of_rejects_a_null_start(target: str) -> None:
    result = translate_source_with_diagnostics(
        f"""class C {{
            static int go(String s, Integer start) {{ return s.lastIndexOf({target}, start); }}
        }}"""
    )
    c = assert_module_executes(result.source)["C"]
    assert c.go("abca", 2) == 0
    with pytest.raises(AttributeError):
        c.go("abca", None)


@pytest.mark.parametrize("name", ["StringBuilder", "StringBuffer"])
@pytest.mark.parametrize(
    "call", ['indexOf("a")', 'indexOf("a", 1)', 'lastIndexOf("a")', 'lastIndexOf("a", 1)']
)
def test_index_of_a_null_text_builder_fails_as_in_java(name: str, call: str) -> None:
    result = translate_source_with_diagnostics(
        f"class C {{ static int go({name} text) {{ return text.{call}; }} }}"
    )
    with pytest.raises(AttributeError):
        assert_module_executes(result.source)["C"].go(None)
