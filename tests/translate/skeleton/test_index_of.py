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
