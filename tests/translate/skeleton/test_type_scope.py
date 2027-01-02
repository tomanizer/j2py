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
        # A nested class extends the class around it.
        """class Main { int v() { return 7; } static class In extends Main { }
            int go() { return new In().v(); } }""",
        # Static fields of the outer class create the nested class.
        """abstract class Main { static final Main ONE = new In(7); abstract int v();
            static class In extends Main { final int n; In(int n) { this.n = n; }
                int v() { return n; } }
            static int go() { return ONE.v(); } }""",
        # A sibling extends the class that had to move.
        """class Main { int v() { return 6; }
            static class B extends A { int v() { return super.v() + 1; } }
            static class A extends Main { }
            int go() { return new B().v(); } }""",
        # The superclass belongs to a class further out.
        """class Main { static class Base { int v() { return 7; } }
            static class Mid { static class In extends Base { } }
            int go() { return new Mid.In().v(); } }""",
        # Both the moved class and a class in it extend the outer class.
        """class Main { int v() { return 7; }
            static class In extends Main { static class Deep extends Main { }
                static class Deeper extends In { } }
            int go() { return new In.Deep().v() + new In.Deeper().v() - new In().v(); } }""",
        # A class in the moved class extends one that moves later.
        """class Main { int v() { return 6; }
            static class X extends Main { static class Z extends Main { }
                static class W extends Y { } }
            static class Y extends X.Z { int v() { return super.v() + 1; } }
            int go() { return new X.W().v(); } }""",
        # Another top-level class extends the moved class.
        """class Main { int v() { return 7; } static class In extends Main { } }
        class User extends Main.In { static int go() { return new User().v(); } }""",
        # An interface holds the classes.
        """interface Main { class Base { int v() { return 7; } }
            class Mid { static class In extends Base { } } }
        class User { static int go() { return new Main.Mid.In().v(); } }""",
        # A non-static inner class keeps its outer object.
        """class Main { int n = 7; int v() { return n; }
            class In extends Main { int w() { return Main.this.n; } }
            int go() { return new In().w(); } }""",
    ],
)
def test_class_that_extends_an_enclosing_class_is_written_after_it(source: str) -> None:
    result = translate_source_with_diagnostics(source)
    namespace = assert_module_executes(result.source)
    owner = namespace["User"] if "class User" in source else namespace["Main"]
    receiver = owner if "static int go" in source else owner()
    assert receiver.go() == 7, result.source
    assert not result.diagnostics.unhandled


def test_moved_class_leaves_a_note_and_keeps_its_name() -> None:
    result = translate_source_with_diagnostics(
        "class Main { static class In extends Main { } void after() { } }"
    )
    lines = result.source.splitlines()
    note = next(line for line in lines if line.startswith("    In:"))
    assert note == "    In: ClassVar[type]  # written after Main, which must exist first"
    main = assert_module_executes(result.source)["Main"]
    assert (main.In.__name__, main.In.__qualname__) == ("In", "Main.In")
    assert issubclass(main.In, main)


def test_superclass_that_no_order_can_reach_is_reported() -> None:
    result = translate_source_with_diagnostics(
        """class A extends B { static class X { } }
        class B { static class Y extends A.X { } }"""
    )
    reasons = [item.reason for item in result.diagnostics.unhandled]
    assert reasons == ["superclass A.X does not exist yet when Python creates this class"]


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


@pytest.mark.parametrize("package", ["", "package com.example;"])
def test_static_field_of_another_class_in_the_file_needs_no_import(package: str) -> None:
    result = translate_source_with_diagnostics(
        f"""{package}
        class Main {{ static int go() {{ return Shape.LIMIT + Shape.UNIT.area(); }} }}
        class Shape {{ static final int LIMIT = 3; static final Shape UNIT = new Shape();
            int area() {{ return 4; }} }}"""
    )
    assert "import Shape" not in result.source
    assert assert_module_executes(result.source)["Main"].go() == 7
