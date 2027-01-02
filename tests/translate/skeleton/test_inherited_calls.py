"""Unqualified calls to inherited instance methods (issue 999)."""

import pytest

from tests.translate.skeleton.helpers import (
    assert_module_executes,
    translate_source_with_diagnostics,
)


@pytest.mark.parametrize(
    ("members", "expected"),
    [
        ("int go() { return n(); }", 1),
        ("int go() { return n() + twice(3); }", 7),
        ("int go() { return n() + fixed(); }", 3),
        ("@Override int n() { return 5; } int go() { return viaBase(); }", 5),
        ("int b = n() + 1; int go() { return b; }", 2),
        ("int b; Sub() { b = twice(4); } int go() { return b; }", 8),
        ("int b; { b = twice(5); } int go() { return b; }", 10),
        ("int go() { return deep(); }", 9),
    ],
)
@pytest.mark.parametrize("nested", [True, False])
def test_inherited_method_is_called_through_self(members: str, expected: int, nested: bool) -> None:
    kind = "static class" if nested else "class"
    classes = f"""
        {kind} Root {{ int deep() {{ return 9; }} }}
        {kind} Base extends Root {{
            int n() {{ return 1; }}
            int twice(int v) {{ return v * 2; }}
            static int fixed() {{ return 2; }}
            int viaBase() {{ return n(); }}
        }}
        {kind} Sub extends Base {{ {members} }}
    """
    source = f"class C {{ {classes} }}" if nested else classes
    result = translate_source_with_diagnostics(source)
    assert not result.diagnostics.unhandled
    module = assert_module_executes(result.source)
    sub = module["C"].Sub if nested else module["Sub"]
    assert sub().go() == expected, result.source


def test_inherited_default_method_is_called_through_self() -> None:
    # The class does not inherit the default method yet, so this checks the call only.
    source = translate_source_with_diagnostics(
        """interface Named { default int described() { return 4; } }
        class Base implements Named { }
        class Sub extends Base { int go() { return described(); } }"""
    ).source
    assert "return self.described()" in source


def test_lambda_calls_the_inherited_method() -> None:
    result = translate_source_with_diagnostics(
        """import java.util.List;
        import java.util.stream.Collectors;
        class Base { int twice(int v) { return v * 2; } }
        class Sub extends Base {
            List<Integer> doubled(List<Integer> values) {
                return values.stream().map(v -> twice(v)).collect(Collectors.toList());
            }
        }"""
    )
    assert assert_module_executes(result.source)["Sub"]().doubled([1, 3]) == [2, 6], result.source


def test_static_import_does_not_become_an_inherited_call() -> None:
    source = translate_source_with_diagnostics(
        """import static java.lang.Math.max;
        class Base { int n() { return 1; } }
        class Sub extends Base { int go() { return max(n(), 2); } }"""
    ).source
    assert "max(self.n(), 2)" in source


def test_superclass_from_another_file_asks_for_review() -> None:
    result = translate_source_with_diagnostics(
        """import com.example.Base;
        class Sub extends Base {
            int go() { return hidden(); }
            static int st() { return other(); }
        }"""
    )
    assert "return self.hidden()" in result.source
    assert "return Sub.other()" in result.source
    reasons = [warning.reason for warning in result.diagnostics.warnings]
    assert sum("another file" in reason for reason in reasons) == 2


def test_inherited_method_hides_a_static_import() -> None:
    source = translate_source_with_diagnostics(
        """import static java.lang.Math.max;
        class Base { int max(int a, int b) { return 0; } }
        class Sub extends Base { int go() { return max(1, 2); } }"""
    ).source
    assert "return self.max_(1, 2)" in source


def test_anonymous_class_calls_its_own_and_inherited_methods() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            static abstract class Shape {
                int sides() { return 3; }
                abstract int go();
            }
            static int go() {
                Shape s = new Shape() {
                    int extra() { return 4; }
                    @Override int go() { return sides() * 10 + extra(); }
                };
                return s.go();
            }
        }"""
    )
    assert assert_module_executes(result.source)["C"].go() == 34, result.source


def test_outer_method_is_not_called_on_the_inner_object() -> None:
    source = translate_source_with_diagnostics(
        """class C { int outer() { return 1; }
            class In { int go() { return outer(); } } }"""
    ).source
    assert "self.outer()" not in source


def test_static_block_keeps_static_imports_and_object_methods() -> None:
    source = translate_source_with_diagnostics(
        """import static java.lang.Character.isLetter;
        import com.example.Base;
        class Sub extends Base {
            static boolean letter;
            static { letter = isLetter('a'); }
            void wake() { notifyAll(); }
        }"""
    ).source
    assert "Sub.is_letter" not in source
    assert "self.notify_all" not in source


@pytest.mark.parametrize("outer", ["static int n()", "public static int n()", "int n()"])
@pytest.mark.parametrize("base", ["static int n()", "public static final int n()", "int n()"])
def test_inherited_method_hides_a_method_of_the_outer_class(outer: str, base: str) -> None:
    result = translate_source_with_diagnostics(
        f"""class C {{
            {outer} {{ return 9; }}
            static class Base {{ {base} {{ return 1; }} }}
            static class Middle extends Base {{ }}
            static class Sub extends Middle {{ int go() {{ return n(); }} }}
        }}"""
    )
    assert assert_module_executes(result.source)["C"].Sub().go() == 1, result.source


def test_private_method_of_the_superclass_does_not_hide_the_outer_method() -> None:
    result = translate_source_with_diagnostics(
        """class C {
            static int n() { return 9; }
            static class Base { private final int n() { return 1; } }
            static class Sub extends Base { int go() { return n(); } }
        }"""
    )
    assert assert_module_executes(result.source)["C"].Sub().go() == 9, result.source


def test_enum_constant_body_calls_a_method_of_the_enum() -> None:
    result = translate_source_with_diagnostics(
        """enum Op {
            A { int go() { return base() + 1; } },
            B { int go() { return twice(base()); } };
            int base() { return 60; }
            int twice(int v) { return v * 2; }
            abstract int go();
        }"""
    )
    op = assert_module_executes(result.source)["Op"]
    assert (op.A.go(), op.B.go()) == (61, 120), result.source


@pytest.mark.parametrize("swapped", [False, True])
def test_inherited_overloads_are_told_apart_by_their_arguments(swapped: bool) -> None:
    none, one = ("static ", "") if swapped else ("", "static ")
    result = translate_source_with_diagnostics(
        f"""class Base {{
            {none}int n() {{ return 1; }}
            {one}int n(String s) {{ return 2; }}
        }}
        class Sub extends Base {{ int go() {{ return n() * 10 + n("x"); }} }}"""
    )
    assert assert_module_executes(result.source)["Sub"]().go() == 12, result.source


def test_inherited_method_with_other_arguments_does_not_hide_a_varargs_method() -> None:
    result = translate_source_with_diagnostics(
        """class Root { int sum(int... v) { return v.length; } }
        class Base extends Root { static int sum(String s) { return 50; } }
        class Sub extends Base { int go() { return sum(1, 2, 3); } }"""
    )
    assert "return self.sum_(1, 2, 3)" in result.source


@pytest.mark.parametrize("swapped", [False, True])
@pytest.mark.parametrize("static_first", [False, True])
def test_argument_types_choose_between_static_and_instance(
    swapped: bool, static_first: bool
) -> None:
    for_object, for_text = ("static ", "") if swapped else ("", "static ")
    methods = [
        f"{for_object}int n(Object o) {{ return 1; }}",
        f"{for_text}int n(String s) {{ return 2; }}",
    ]
    if static_first:
        methods.reverse()
    result = translate_source_with_diagnostics(
        f"""class Base {{ {" ".join(methods)} }}
        class Sub extends Base {{
            int text(String s) {{ return n("x") * 10 + n(s); }}
            int other(Object o) {{ return n(o); }}
        }}"""
    )
    sub = assert_module_executes(result.source)["Sub"]()
    assert sub.text("y") == 22, result.source
    assert sub.other(3) == 1, result.source
    assert not [item for item in result.diagnostics.warnings if "overload" in item.reason]


def test_unclear_choice_between_static_and_instance_asks_for_review() -> None:
    result = translate_source_with_diagnostics(
        """class Base { int n(Object o) { return 1; } static int n(String s) { return 2; } }
        class Sub extends Base { int go(Other o) { return n(o.value()); } }"""
    )
    reasons = [item.reason for item in result.diagnostics.warnings]
    assert sum("static and an instance" in reason for reason in reasons) == 1


@pytest.mark.parametrize("parameter", ["String s[]", "String... s"])
def test_array_and_varargs_parameters_are_no_exact_match_for_a_string(parameter: str) -> None:
    result = translate_source_with_diagnostics(
        f"""class Base {{ static int n(Object o) {{ return 1; }} }}
        class Sub extends Base {{
            int n({parameter}) {{ return 2; }}
            int go() {{ return n("x"); }}
        }}"""
    )
    reasons = [item.reason for item in result.diagnostics.warnings]
    called = assert_module_executes(result.source)["Sub"]().go()
    assert called == 1 or any("static and an instance" in reason for reason in reasons)


@pytest.mark.parametrize(
    ("argument", "certain"),
    [
        ("b", True),
        ("(b)", True),
        ("(byte) 1", True),
        ("-b", False),
        ("+b", False),
        ("~b", False),
        ("b + b", False),
        ("true ? b : b", False),
    ],
)
def test_only_arguments_with_a_visible_type_choose_an_overload(
    argument: str, certain: bool
) -> None:
    result = translate_source_with_diagnostics(
        f"""class Base {{
            int n(byte b) {{ return 1; }}
            static int n(int i) {{ return 2; }}
        }}
        class Sub extends Base {{ int go(byte b) {{ return n({argument}); }} }}"""
    )
    called = assert_module_executes(result.source)["Sub"]().go(1)
    reasons = [item.reason for item in result.diagnostics.warnings]
    asked = any("static and an instance" in reason for reason in reasons)
    assert asked is not certain, result.source
    assert called == 1 or not certain


@pytest.mark.parametrize(
    "method",
    [
        "int go(String... s) { return n(s); }",
        "int go(String s[]) { return n(s); }",
        "int go() { String s[] = {}; return n(s); }",
        "int go() { String t = null, s[] = {}; return n(s); }",
        "String s[] = {}; int go() { return n(s); }",
        "int go(String[][] v) { for (String s[] : v) { return n(s); } return 0; }",
        "String s = null; int go(String... s) { return n(s); }",
        "String s; int go(F f) { return f.run((String[] s) -> n(s)); }",
        "String s; int go(F f) { return f.run(s -> n(s)); }",
    ],
)
def test_an_array_variable_is_no_exact_match_for_its_element_type(method: str) -> None:
    result = translate_source_with_diagnostics(
        f"""class Base {{
            int n(String s) {{ return 1; }}
            static int n(Object[] s) {{ return 2; }}
        }}
        class Sub extends Base {{ {method} }}"""
    )
    reasons = [item.reason for item in result.diagnostics.warnings]
    assert any("static and an instance" in reason for reason in reasons), result.source
