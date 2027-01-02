"""Arrays.asList with one array argument lists the elements (issue 988)."""

import pytest

from tests.translate.skeleton.helpers import (
    assert_module_executes,
    translate_source_with_diagnostics,
)

_SOURCE = """
import java.util.*;
class C {
    private final String[] names = {"a", "b"};
    private static final String[] SHARED = {"a", "b"};
    static String[] made() { return new String[] {"a", "b"}; }
    int field() { return Arrays.asList(names).indexOf("b"); }
    int own() { return Arrays.asList(this.names).indexOf("b"); }
    static int many(String... values) { return Arrays.asList(values).indexOf("b"); }
    static int same(String[] values) { return Arrays.asList(values).size(); }
    static int pick(boolean first, String[] a, String[] b) {
        return Arrays.asList(first ? a : b).indexOf("b");
    }
    static int copy(String[] values) {
        List<String> list = new ArrayList<>(Arrays.asList(values));
        list.add("c");
        return values.length * 10 + list.size();
    }
    static int view(String[] values) {
        List<String> list = Arrays.asList(values);
        Collections.reverse(list);
        return Arrays.asList(values).indexOf("b");
    }
    static int primitive(int[] values) { return Arrays.asList(values).size(); }
    static int nested(String[][] values) { return Arrays.asList(values).size(); }
    static int list(List<String> values) { return Arrays.asList(values).size(); }
    static int text(String value) { return Arrays.asList(value).size(); }
    static <T> int generic(T[] values) { return Arrays.asList(values).size(); }
    @SafeVarargs static <T> int spread(T... values) { return Arrays.asList(values).size(); }
    static int go() { return %s; }
}
"""


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("new C().field()", 1),
        ("new C().own()", 1),
        ('Arrays.asList(SHARED).indexOf("b")', 1),
        ('Arrays.asList(made()).indexOf("b")', 1),
        ('Arrays.asList(new String[] {"a", "b"}).indexOf("b")', 1),
        ('Arrays.asList("a,b".split(",")).indexOf("b")', 1),
        ('many("a", "b")', 1),
        ("same(made())", 2),
        ('pick(false, new String[] {"z"}, made())', 1),
        ("copy(made())", 23),
        ("view(made())", 0),
        ("primitive(new int[] {1, 2})", 1),
        ('nested(new String[][] {{"a"}, {"b"}, {"c"}})', 3),
        ("generic(made())", 2),
        ('spread("a", "b", "c")', 3),
        ('Arrays.<String[]>asList(new String[] {"a", "b"}).size()', 1),
        ('Arrays.<String>asList(new String[] {"a", "b"}).size()', 2),
        ('Arrays.<String[]>asList(new String[][] {{"a"}, {"b"}, {"c"}}).size()', 3),
        ("Arrays.<int[]>asList(new int[][] {{1}, {2}}).size()", 2),
        ("Arrays.<Object>asList(made()).size()", 2),
        ("list(new ArrayList<>())", 1),
        ('text("abc")', 1),
        ('Arrays.asList("a", "b").size()', 2),
    ],
)
def test_as_list_matches_java(expression: str, expected: int) -> None:
    result = translate_source_with_diagnostics(_SOURCE % expression)
    assert assert_module_executes(result.source)["C"].go() == expected
    assert not [item for item in result.diagnostics.warnings if "asList" in item.reason]


@pytest.mark.parametrize("argument", ["o.values()", "inferred"])
def test_as_list_warns_if_the_argument_type_is_unknown(argument: str) -> None:
    result = translate_source_with_diagnostics(
        f"""import java.util.*;
        class C {{
            int f(Other o) {{ var inferred = o.values(); return Arrays.asList({argument}).size(); }}
        }}"""
    )
    assert any("asList" in item.reason for item in result.diagnostics.warnings)
