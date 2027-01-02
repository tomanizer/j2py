"""Java equals, hashCode and reference comparison on project classes (ADR 0040)."""

import itertools
from types import SimpleNamespace

import pytest

from j2py.config.loader import TranslationConfig
from j2py.translate.runtime import j2py_runtime
from tests.translate.skeleton.helpers import (
    assert_module_executes,
    translate_source_with_diagnostics,
)

_CASES = itertools.count()
_KEY = """
    static class Key {
        int id;
        Key(int id) { this.id = id; }
        @Override public boolean equals(Object o) { return o instanceof Key && ((Key) o).id == id; }
        @Override public int hashCode() { return id; }
    }
    static class Wide extends Key {
        int width;
        Wide(int id, int width) { super(id); this.width = width; }
        @Override public boolean equals(Object o) {
            return super.equals(o) && o instanceof Wide && ((Wide) o).width == width;
        }
        @Override public int hashCode() { return super.hashCode() * 31 + width; }
    }
    static class Child extends Key { Child(int id) { super(id); } }
    static class Plain { int id = 1; }
    static class OnlyEquals {
        @Override public boolean equals(Object o) { return o instanceof OnlyEquals; }
    }
    static class OnlyHash { @Override public int hashCode() { return 7; } }
    static class Typed { boolean equals(Typed other) { return true; } }
    static class Root { @Override public boolean equals(Object o) { return super.equals(o); } }
"""


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("new Key(1).equals(new Key(1))", True),
        ("new Key(1).equals(new Key(2))", False),
        ("new Key(1).equals(null)", False),
        ("Objects.equals(new Key(1), new Key(1))", True),
        ("Objects.equals(null, new Key(1))", False),
        ("Arrays.asList(new Key(1)).contains(new Key(1))", True),
        ("new HashSet<>(Arrays.asList(new Key(1))).contains(new Key(1))", True),
        ("new Child(1).equals(new Key(1))", True),
        ("new Wide(1, 2).equals(new Wide(1, 2))", True),
        ("new Wide(1, 2).equals(new Wide(1, 3))", False),
        # Java asks the receiver. Python would ask the subclass first.
        ("new Key(1).equals(new Wide(1, 2))", True),
        ("new Wide(1, 2).equals(new Key(1))", False),
        ("new Plain().equals(new Plain())", False),
        ("new OnlyEquals().equals(new OnlyEquals())", True),
        ("new OnlyHash().equals(new OnlyHash())", False),
        ("new Root().equals(new Root())", False),
        ("new Key(1) == new Key(1)", False),
        ("new Key(1) != new Key(1)", True),
    ],
)
def test_equality_of_project_objects(expression: str, expected: bool) -> None:
    result = translate_source_with_diagnostics(
        f"import java.util.*; class C {{ {_KEY} static boolean go() {{ return {expression}; }} }}"
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["C"].go() is expected, result.source


@pytest.mark.parametrize("kind", ["Key", "Object", "T"])
def test_reference_comparison_does_not_call_equals(kind: str) -> None:
    generic = "<T> " if kind == "T" else ""
    result = translate_source_with_diagnostics(
        f"""import java.util.*; class C {{ {_KEY}
            static {generic}boolean same({kind} a, {kind} b) {{ return a == b; }}
            static {generic}boolean differ({kind} a, {kind} b) {{ return a != b; }}
        }}"""
    )
    assert not result.diagnostics.unhandled
    c = assert_module_executes(result.source)["C"]
    key = c.Key(1)
    assert (c.same(key, key), c.same(key, c.Key(1))) == (True, False)
    assert (c.differ(key, key), c.differ(key, c.Key(1))) == (False, True)
    assert (c.same(None, None), c.same(key, None)) == (True, False)


def test_reference_comparison_of_erased_values() -> None:
    result = translate_source_with_diagnostics(
        "class C { static boolean same(Object a, Object b) { return a == b; } }"
    )
    same = assert_module_executes(result.source)["C"].same
    assert same("two words", " ".join(["two", "words"]))
    assert same(3, 3)
    assert not same(1, True)
    assert not same([], [])


def test_objects_as_dictionary_keys() -> None:
    result = translate_source_with_diagnostics(
        f"""import java.util.*; class C {{ {_KEY}
            static int go() {{
                Map<Key, Integer> sizes = new HashMap<>();
                sizes.put(new Key(1), 1);
                sizes.put(new Key(1), 2);
                sizes.put(new Wide(1, 2), 40);
                return sizes.get(new Key(1)) + sizes.get(new Wide(1, 2)) + sizes.size();
            }}
        }}"""
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["C"].go() == 44


def test_hash_of_classes_that_override_one_method() -> None:
    result = translate_source_with_diagnostics(f"import java.util.*; class C {{ {_KEY} }}")
    c = assert_module_executes(result.source)["C"]
    assert hash(c.OnlyHash()) == 7
    one, two = c.OnlyEquals(), c.OnlyEquals()
    assert hash(one) == hash(one)
    assert len({one, two}) == 2
    assert "__eq__" not in c.Typed.__dict__
    assert c.Typed() != c.Typed()


def test_equality_of_an_anonymous_class() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            static Object any() {
                return new Object() {
                    @Override public boolean equals(Object o) { return true; }
                    @Override public int hashCode() { return 3; }
                };
            }
        }"""
    )
    assert not result.diagnostics.unhandled
    any_ = assert_module_executes(result.source)["C"].any_
    assert any_() == object()
    assert hash(any_()) == 3


def test_instanceof_of_a_nested_class() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            static class Left { boolean right(Object o) { return o instanceof Right; } }
            static class Right { static class Deep { } }
            static boolean deep(Object o) { return o instanceof Right.Deep; }
        }"""
    )
    c = assert_module_executes(result.source)["C"]
    assert c.Left().right(c.Right()) and not c.Left().right(1)
    assert c.deep(c.Right.Deep()) and not c.deep(c.Right())


def test_object_argument_reaches_equals_of_object() -> None:
    """Typed.equals(Typed) does not override equals(Object), which compares identity."""
    result = translate_source_with_diagnostics(
        f"""class C {{ {_KEY}
            static boolean typed() {{ return new Typed().equals(new Typed()); }}
            static boolean other() {{ Object o = new Typed(); return new Typed().equals(o); }}
            static boolean same() {{ Typed t = new Typed(); Object o = t; return t.equals(o); }}
            static boolean unknown() {{ return new Typed().equals(Missing.get()); }}
        }}"""
    )
    module = assert_module_executes(result.source)["C"]
    assert module.typed() is True
    assert module.other() is False
    assert module.same() is True
    assert [item.text for item in result.diagnostics.unhandled] == [
        "new Typed().equals(Missing.get())"
    ]


def test_collections_use_equals_of_object_beside_an_overload() -> None:
    result = translate_source_with_diagnostics(
        """import java.util.*;
        class BothEquals {
            static class Name {
                int id; Name(int id) { this.id = id; }
                @Override public boolean equals(Object o) { return this == o; }
                public boolean equals(Name o) { return true; }
                @Override public int hashCode() { return 1; }
            }
            static class Sub extends Name { Sub() { super(1); } }
            static boolean list() { return Arrays.asList(new Name(1)).contains(new Name(1)); }
            static boolean sub() { return Arrays.asList(new Sub()).contains(new Sub()); }
            static boolean typed() { return new Name(1).equals(new Name(2)); }
            static boolean object() { Object o = new Name(2); return new Name(1).equals(o); }
        }"""
    )
    both = assert_module_executes(result.source)["BothEquals"]
    assert (both.list_(), both.sub(), both.typed(), both.object_()) == (False, False, True, False)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ('a.equals(f ? "x" : "y")', False),
        ('"y".equals(f ? "x" : a)', False),
        ('Objects.equals(a, f ? "x" : "y")', False),
        ('!a.equals(f ? "x" : "y")', True),
        ('(f ? "x" : a).equals("z")', True),
        ("b.equals(n == 1)", False),
        ("b.equals(n == 1 && f)", True),
        ("b.equals(!f)", False),
    ],
)
def test_equals_keeps_its_operands_together(expression: str, expected: bool) -> None:
    result = translate_source_with_diagnostics(
        f"""import java.util.Objects;
        class C {{
            static boolean go(String a, Boolean b, int n) {{
                boolean f = b;
                return {expression};
            }}
        }}"""
    )
    go = assert_module_executes(result.source)["C"].go
    assert go("z", False, 1) is expected, result.source


def test_super_equals_compares_a_conditional_argument() -> None:
    result = translate_source_with_diagnostics(
        """class SuperArg {
            boolean go(boolean flag, Object other) { return super.equals(flag ? this : other); }
        }"""
    )
    instance = assert_module_executes(result.source)["SuperArg"]()
    assert instance.go(True, "x") is True
    assert instance.go(False, "x") is False


def test_collections_use_a_merged_equals_method() -> None:
    """Two equals overloads with the same body become one Python method."""
    result = translate_source_with_diagnostics(
        """import java.util.*;
        class MergedEquals {
            static class Name {
                @Override public boolean equals(Object o) { return o instanceof Name; }
                public boolean equals(Name o) { return o instanceof Name; }
                @Override public int hashCode() { return 1; }
            }
            static boolean list() { return Arrays.asList(new Name()).contains(new Name()); }
            static boolean other() { return Arrays.asList(new Name()).contains("x"); }
        }"""
    )
    merged = assert_module_executes(result.source)["MergedEquals"]
    assert (merged.list_(), merged.other()) == (True, False)


def test_operands_of_unknown_type_keep_their_identity() -> None:
    """An inherited, imported or generic operand can be an object that defines equals."""
    result = translate_source_with_diagnostics(
        f"""import com.acme.Money; import java.util.*;
        class UnknownRefs {{ {_KEY}
            static class Base {{
                Key held = new Key(1);
                Key getHeld() {{ return held; }}
                int getSize() {{ return 2; }}
            }}
            static class Sub extends Base {{ }}
            static boolean call(Sub a, Sub b) {{ return a.getHeld() == b.getHeld(); }}
            static boolean field(Sub a, Sub b) {{ return a.held != b.held; }}
            static boolean item(List<Key> a) {{ return a.get(0) == a.get(1); }}
            static boolean size(Sub a, Sub b) {{ return a.getSize() == b.getSize(); }}
            static boolean imported(Money a, Money b) {{ return a == b; }}
            static boolean getter(Money a, Money b) {{ return a.amount() == b.amount(); }}
            static boolean length(String a, String b) {{ return a.length() == b.length(); }}
        }}"""
    )
    refs = assert_module_executes(result.source)["UnknownRefs"]
    one, two = refs.Sub(), refs.Sub()
    assert (refs.call(one, two), refs.call(one, one)) == (False, True)
    assert (refs.field(one, two), refs.field(one, one)) == (True, False)
    assert refs.item([refs.Key(1), refs.Key(1)]) is False
    assert refs.size(one, two) is True
    assert refs.imported(refs.Key(1), refs.Key(1)) is False
    assert "return a is b" in result.source
    amounts = [SimpleNamespace(amount=lambda value=value: value) for value in (1, 1.0, "x")]
    assert refs.getter(amounts[0], amounts[1]) is True
    assert refs.getter(amounts[0], amounts[2]) is False
    assert "_j2py_utf16_length(a) == _j2py_utf16_length(b)" in result.source


@pytest.mark.parametrize("parameter", ["String", "Integer", "int", "char", "Chosen", "Object[]"])
@pytest.mark.parametrize("body", ["return this == o;", "return o instanceof Chosen;"])
def test_every_form_of_an_equals_overload_keeps_equals_of_object(parameter: str, body: str) -> None:
    """j2py merges, registers or dispatches overloads, depending on their parameter types."""
    result = translate_source_with_diagnostics(
        f"""import java.util.*;
        class Overloads{next(_CASES)} {{
            static class Chosen {{
                @Override public boolean equals(Object o) {{ {body} }}
                public boolean equals({parameter} o) {{ return true; }}
                @Override public int hashCode() {{ return 1; }}
            }}
            static boolean item(Object o) {{ return new Chosen().equals(o); }}
            static boolean list() {{ return Arrays.asList(new Chosen()).contains(new Chosen()); }}
        }}"""
    )
    module = assert_module_executes(result.source)
    chosen = next(value for name, value in module.items() if name.startswith("Overloads"))
    assert [chosen.item(value) for value in ("x", 5, [1])] == [False, False, False]
    assert chosen.list_() is ("instanceof" in body)
    assert result.diagnostics.unhandled == []


def test_subclass_overload_does_not_replace_inherited_equals() -> None:
    result = translate_source_with_diagnostics(
        """import java.util.*;
        class InheritedEquals {
            static class Base {
                @Override public boolean equals(Object o) { return this == o; }
                @Override public int hashCode() { return 1; }
            }
            static class Sub extends Base { public boolean equals(Sub o) { return true; } }
            static class Deep extends Sub { }
            static boolean list() { return Arrays.asList(new Sub()).contains(new Sub()); }
            static boolean deep() { return Arrays.asList(new Deep()).contains(new Deep()); }
            static boolean typed() { return new Sub().equals(new Sub()); }
            static boolean base(Base b) { return new Sub().equals(b); }
            static boolean receiver(Base a, Base b) { return a.equals(b); }
            static int size() {
                Set<Sub> s = new HashSet<>(); s.add(new Sub()); s.add(new Sub()); return s.size();
            }
        }"""
    )
    equal = assert_module_executes(result.source)["InheritedEquals"]
    assert (equal.list_(), equal.deep(), equal.typed(), equal.size()) == (False, False, True, 2)
    assert equal.base(equal.Sub()) is False
    assert equal.receiver(equal.Sub(), equal.Sub()) is False


def test_equals_overload_without_type_hints_is_marked_for_review() -> None:
    result = translate_source_with_diagnostics(
        """class Plain {
            @Override public boolean equals(Object o) { return this == o; }
            public boolean equals(Plain o) { return true; }
        }""",
        cfg=TranslationConfig(emit_type_hints=False),
    )
    assert any("verify equality" in item.reason for item in result.diagnostics.warnings)


def test_object_equals_compares_a_collection_superclass_by_content() -> None:
    class Items(list):  # type: ignore[type-arg]
        def equals(self, other: "Items") -> bool:
            return False

    assert j2py_runtime._j2py_object_equals(Items([1]), [1]) is True
    assert j2py_runtime._j2py_object_equals(Items([1]), [2]) is False


def test_other_signatures_do_not_replace_equals_and_hash_code() -> None:
    """Only equals(Object) and hashCode() decide how Java collections compare."""
    result = translate_source_with_diagnostics(
        """import java.util.*;
        class Signatures {
            static class Extra { public boolean equals(Object o, int... x) { return true; } }
            static class Spread { public boolean equals(Object... o) { return true; } }
            static class Base {
                @Override public boolean equals(Object o) { return o instanceof Base; }
                @Override public int hashCode() { return 7; }
            }
            static class IntHash extends Base { public int hashCode(int n) { return n; } }
            static class SpreadHash extends Base { public int hashCode(int... n) { return 9; } }
            static class Below extends IntHash { }
            static class TwoArgs extends Base {
                public boolean equals(Object a, Object b) { return false; }
            }
            static class Both extends Base {
                public boolean equals(Both o) { return false; }
                public int hashCode(int n) { return n; }
            }
            static boolean has(Object a, Object b) {
                List<Object> l = new ArrayList<>(); l.add(a); return l.contains(b);
            }
            static int count(Object a, Object b) {
                Set<Object> s = new HashSet<>(); s.add(a); s.add(b); return s.size();
            }
            static boolean spread() { return new Spread().equals(new Spread()); }
            static boolean twoArgs() { return new TwoArgs().equals(new TwoArgs()); }
        }"""
    )
    kinds = assert_module_executes(result.source)["Signatures"]
    for kind in (kinds.Extra, kinds.Spread):
        assert kinds.has(kind(), kind()) is False
        assert kinds.count(kind(), kind()) == 2
    for kind in (kinds.IntHash, kinds.SpreadHash, kinds.Below, kinds.TwoArgs, kinds.Both):
        assert kinds.has(kind(), kind()) is True
        assert kinds.count(kind(), kind()) == 1
    assert kinds.spread() is False
    assert kinds.two_args() is True


_EQUALS_FORMS = [
    "",
    "public boolean equals(Self o) { return false; }",
    "public boolean equals(String o) { return false; }",
    "public boolean equals(Object... o) { return false; }",
    "public boolean equals(Object o, int... n) { return false; }",
    "public boolean equals(Object a, Object b) { return false; }",
    "public boolean equals(Object o[]) { return false; }",
]
_HASH_FORMS = [
    "",
    "public int hashCode(int n) { return 9; }",
    "public int hashCode(int... n) { return 9; }",
]


@pytest.mark.parametrize(
    ("in_base", "in_sub"),
    [*itertools.product(_EQUALS_FORMS, repeat=2), *itertools.product(_HASH_FORMS, repeat=2)],
)
def test_overloads_in_both_classes_keep_java_equality(in_base: str, in_sub: str) -> None:
    """No overload, in the class or below it, decides how Java collections compare."""
    name = f"Forms{next(_CASES)}"
    result = translate_source_with_diagnostics(
        f"""import java.util.*;
        class {name} {{
            static class Base {{
                @Override public boolean equals(Object o) {{ return o instanceof Base; }}
                @Override public int hashCode() {{ return 7; }}
                {in_base.replace("Self", "Base")}
            }}
            static class Sub extends Base {{ {in_sub.replace("Self", "Sub")} }}
            static boolean has(Object a, Object b) {{
                List<Object> l = new ArrayList<>(); l.add(a); return l.contains(b);
            }}
            static int count(Object a, Object b) {{
                Set<Object> s = new HashSet<>(); s.add(a); s.add(b); return s.size();
            }}
            static boolean call(Object a, Object b) {{ return a.equals(b); }}
        }}"""
    )
    forms = assert_module_executes(result.source)[name]
    for kind in (forms.Base, forms.Sub):
        assert forms.has(kind(), kind()) is True
        assert forms.count(kind(), kind()) == 1
        assert forms.call(kind(), kind()) is True


@pytest.mark.parametrize(
    "declaration", ["int a = {0}; int b = {0};", "var a = {0}; var b = {0};"], ids=["int", "var"]
)
def test_equal_numbers_stay_equal_without_a_known_type(declaration: str) -> None:
    """Two equal Python integers can be distinct objects, so `is` would be wrong."""
    values = declaration.replace("{0}", 'Integer.parseInt("1000")')
    result = translate_source_with_diagnostics(
        f"class Numbers {{ static boolean go() {{ {values} return a == b; }} }}"
    )
    assert assert_module_executes(result.source)["Numbers"].go() is True


def test_jdk_interface_operands_keep_their_identity() -> None:
    result = translate_source_with_diagnostics(
        f"""class Jdk {{ {_KEY}
            static class Box<T> {{
                T value; Box(T value) {{ this.value = value; }}
                boolean same(Box<T> o) {{ return value == o.value; }}
            }}
            static boolean item(Comparable[] xs) {{ return xs[0] == xs[1]; }}
            static boolean run(Runnable a, Runnable b) {{ return a == b; }}
            static boolean box(Object a, Object b) {{
                return new Box<>(a).same(new Box<>(b));
            }}
        }}"""
    )
    jdk = assert_module_executes(result.source)["Jdk"]
    one, two = jdk.Key(1), jdk.Key(1)
    assert (jdk.item([one, two]), jdk.item([one, one])) == (False, True)
    assert (jdk.run(one, two), jdk.run(one, one)) == (False, True)
    assert (jdk.box(one, two), jdk.box(int("1000"), int("1000"))) == (False, True)


def test_array_brackets_after_a_parameter_name_keep_the_array_type() -> None:
    result = translate_source_with_diagnostics(
        "class Brackets { int go(int a[], String s[][]) { return a.length; } }"
    )
    assert "def go(self, a: list[int], s: list[list[str]]) -> int:" in result.source


def test_inherited_method_called_ordinal_can_return_an_object() -> None:
    result = translate_source_with_diagnostics(
        f"""class Sizes {{ {_KEY}
            static class Base {{ Key key = new Key(1); Key ordinal() {{ return key; }} }}
            static class Sub extends Base {{
                boolean same(Object o) {{ return this.ordinal() == o; }}
                boolean either(boolean f, Sub o) {{
                    return (f ? this.ordinal() : o.ordinal()) == o.ordinal();
                }}
                boolean other(Sub o) {{ return this.ordinal() == o.ordinal(); }}
            }}
        }}"""
    )
    sizes = assert_module_executes(result.source)["Sizes"]
    sub = sizes.Sub()
    assert (sub.same(sizes.Key(1)), sub.same(sub.key)) == (False, True)
    assert (sub.either(True, sizes.Sub()), sub.either(False, sizes.Sub())) == (False, True)
    assert (sub.other(sizes.Sub()), sub.other(sub)) == (False, True)


@pytest.mark.parametrize(
    ("before", "inside"), [("", "static class Object { }"), ("import com.acme.Object;", "")]
)
def test_project_class_called_object_is_not_java_object(before: str, inside: str) -> None:
    result = translate_source_with_diagnostics(
        f"{before} class Shadow {{ {inside}"
        " static class Item { public boolean equals(Object o) { return true; } } }"
    )
    assert "__eq__" not in result.source


def test_record_with_its_own_equals_compares_fields_and_adds_a_warning() -> None:
    result = translate_source_with_diagnostics(
        """class Records {
            record Entry(int n) {
                public boolean equals(Object o) { return o instanceof Entry; }
            }
            record Plain(int n) { }
            static boolean own(int a, int b) { return new Entry(a).equals(new Entry(b)); }
            static boolean plain(int a, int b) { return new Plain(a).equals(new Plain(b)); }
            static boolean same(Plain a, Plain b) { return a == b; }
        }"""
    )
    records = assert_module_executes(result.source)["Records"]
    assert (records.own(1, 1), records.plain(1, 1), records.plain(1, 2)) == (True, True, False)
    assert records.same(records.Plain(1), records.Plain(1)) is False
    reasons = [item.reason for item in result.diagnostics.warnings]
    assert sum("equals of a record" in reason for reason in reasons) == 1


def test_class_inside_a_method_hides_a_member_class() -> None:
    result = translate_source_with_diagnostics(
        """class Hiding {
            static class Local {
                @Override public boolean equals(Object o) { return true; }
                @Override public int hashCode() { return 1; }
            }
            static boolean member(Object o) { class Local { } return o instanceof Local; }
            static boolean own() {
                class Local { } Object o = new Local(); return o instanceof Local;
            }
            static boolean equal() {
                class Local { } Local a = new Local(); return a.equals(new Local());
            }
            static boolean overrides() {
                class Local {
                    @Override public boolean equals(Object o) { return true; }
                    @Override public int hashCode() { return 1; }
                }
                Local a = new Local();
                return a.equals(new Local()) && a != new Local();
            }
            static boolean itself(Object o) {
                class Local {
                    @Override public boolean equals(Object x) { return x instanceof Local; }
                    @Override public int hashCode() { return 1; }
                }
                return new Local().equals(o) || !new Local().equals(new Local());
            }
            static boolean outside(Object o) { return o instanceof Local; }
        }"""
    )
    hiding = assert_module_executes(result.source)["Hiding"]
    assert hiding.member(hiding.Local()) is False
    assert hiding.own() is True
    assert hiding.equal() is False
    assert hiding.overrides() is True
    assert hiding.itself(hiding.Local()) is False
    assert hiding.outside(hiding.Local()) is True
