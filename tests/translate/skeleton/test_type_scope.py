"""Java scoping rules for the names of classes that one file declares (#1008, #1009, #1010)."""

from __future__ import annotations

import pytest

from tests.translate.skeleton.helpers import (
    assert_module_executes,
    translate_source_with_diagnostics,
)

OTHER = """static class Other {
    static class Base { int a() { return 1; } static int s() { return 3; } static int F = 4; }
}
static class Base { int a() { return 2; } static int s() { return 5; } static int F = 6; }
"""


@pytest.mark.parametrize(
    ("members", "expected"),
    [
        ("static class Sub extends Other.Base { } int go() { return new Sub().a(); }", 1),
        ("static class Sub extends Base { } int go() { return new Sub().a(); }", 2),
        (
            "static class Sub extends Other.Base { int b() { return a(); } }"
            " int go() { return new Sub().b(); }",
            1,
        ),
        ("int go() { class Loc extends Other.Base { } return new Loc().a(); }", 1),
        ("int go() { class Loc extends Base { } return new Loc().a(); }", 2),
        ("int go() { return new Other.Base() { }.a(); }", 1),
        ("int go() { return new Base() { }.a(); }", 2),
        ("int go() { return new Other.Base().a(); }", 1),
        ("int go() { Object o = new Other.Base(); return ((Other.Base) o).a(); }", 1),
        ("int go() { Object o = new Base(); return o instanceof Other.Base ? 1 : 0; }", 0),
        ("int go() { return Other.Base.s() * 10 + Base.s(); }", 35),
        ("int go() { return Other.Base.F * 10 + Base.F; }", 46),
        (
            "static class Holder extends Other { static int h() { return new Base().a(); } }"
            " int go() { return Holder.h(); }",
            1,
        ),
    ],
)
def test_type_name_means_the_class_that_java_finds(members: str, expected: int) -> None:
    result = translate_source_with_diagnostics(f"class Main {{ {OTHER} {members} }}")
    assert assert_module_executes(result.source)["Main"]().go() == expected, result.source
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    "body",
    [
        "int go() { return help(); }",
        "static int go() { return help(); }",
        "int go() { return Inner.up(); } static class Inner { static int up() { return help(); } }",
    ],
)
def test_static_calls_stay_in_their_class_if_two_classes_share_a_name(body: str) -> None:
    left, right = (
        f"static class {outer} {{ static class Builder {{"
        f" static int help() {{ return {number}; }} {body} }} }}"
        for outer, number in (("Left", 1), ("Right", 2))
    )
    result = translate_source_with_diagnostics(
        f"""class Main {{ {left} {right}
            int go() {{ return new Left.Builder().go() * 10 + new Right.Builder().go(); }}
        }}"""
    )
    assert assert_module_executes(result.source)["Main"]().go() == 12, result.source


def test_inherited_static_method_comes_from_the_named_superclass() -> None:
    result = translate_source_with_diagnostics(
        f"""class Main {{ {OTHER}
            static class A extends Other.Base {{ int go() {{ return s() * 10 + F; }} }}
            static class B extends Base {{ int go() {{ return s() * 10 + F; }} }}
            int go() {{ return new A().go() * 100 + new B().go(); }}
        }}"""
    )
    assert assert_module_executes(result.source)["Main"]().go() == 3456, result.source


def test_class_can_share_the_simple_name_of_its_superclass() -> None:
    result = translate_source_with_diagnostics(
        """class Main {
            static class Other { static class Items { int i() { return 4; } } }
            static class Items extends Other.Items { int j() { return i() + 1; } }
            int go() { return new Items().j(); }
        }"""
    )
    assert assert_module_executes(result.source)["Main"]().go() == 5, result.source


def test_nested_superclass_hides_a_top_level_class_in_the_method_search() -> None:
    result = translate_source_with_diagnostics(
        """class Base { int n() { return 1; } }
        class Main {
            static int n() { return 9; }
            static class Base { }
            static class Sub extends Base { int go() { return n(); } }
            int go() { return new Sub().go(); }
        }"""
    )
    assert assert_module_executes(result.source)["Main"]().go() == 9, result.source


@pytest.mark.parametrize(
    "source",
    [
        "class Main extends Base { } class Base { int go() { return 7; } }",
        "class Main extends Mid { } class Mid extends Base { } class Base { int go() {return 7;} }",
        """class Main { int go() { return new Sub().v(); }
            static class Sub extends Base { } static class Base { int v() { return 7; } } }""",
        """class Main { int go() { return new Sub().v(); } static class Sub extends Base { } }
        class Base { int v() { return 7; } }""",
        """class Main { int go() { return new A.Sub().v(); }
            static class A { static class Sub extends Base { } } }
        class Base { int v() { return 7; } }""",
    ],
)
def test_superclass_is_written_before_its_subclass(source: str) -> None:
    result = translate_source_with_diagnostics(source)
    assert assert_module_executes(result.source)["Main"]().go() == 7, result.source
    assert not result.diagnostics.unhandled


def test_independent_classes_keep_their_order() -> None:
    result = translate_source_with_diagnostics(
        "class A { } class B extends D { } class C { } class D { } class E { }"
    )
    names = [line.split()[1].rstrip(":") for line in result.source.splitlines() if "class " in line]
    assert names == ["A", "D", "B(D)", "C", "E"]


@pytest.mark.parametrize(
    "source",
    [
        "class Main { static class In extends Main { } }",
        "class Main { static class B { } static class A { static class In extends B { } } }",
    ],
)
def test_superclass_that_python_cannot_reach_is_reported(source: str) -> None:
    result = translate_source_with_diagnostics(source)
    reasons = [item.reason for item in result.diagnostics.unhandled]
    assert len(reasons) == 1 and "does not exist yet" in reasons[0], reasons


def test_superclass_nested_in_a_class_of_another_file_keeps_its_path() -> None:
    result = translate_source_with_diagnostics(
        """import com.example.Maps;
        class Main { static class KeySet extends Maps.KeySet<String> { } }"""
    )
    assert "class KeySet(Maps.KeySet):" in result.source
    assert "from com.example.Maps import Maps" in result.source


def test_nested_class_of_another_file_keeps_its_capital_letter() -> None:
    result = translate_source_with_diagnostics(
        """import com.example.Coll;
        class Main {
            int size() { return Coll.Builder.SIZE; }
            int made() { return Coll.Builder.make(); }
            int constant() { return Coll.LIMIT; }
        }"""
    )
    assert "return Coll.Builder.SIZE" in result.source
    assert "return Coll.Builder.make()" in result.source
    assert "return Coll.LIMIT" in result.source
