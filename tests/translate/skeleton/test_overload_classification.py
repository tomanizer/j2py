"""Overload classifier tests."""

from j2py.config.loader import ConfigLoader
from j2py.parse.java_ast import JavaNode, parse_source
from j2py.translate.classes.members import member_groups, member_python_name
from j2py.translate.classes.model import ParameterInfo
from j2py.translate.overload.classification import OverloadKind, classify_overload_group
from j2py.translate.overload.guards import (
    _DispatchGuard,
    _member_dispatch_key,
    _value_dispatch_condition,
    _varargs_value_guards_checkable,
)

CFG = ConfigLoader().add_defaults().build()


def _overload_group(source: str, name: str) -> list[JavaNode]:
    parsed = parse_source(source)
    for class_node in parsed.root.find_all("class_declaration"):
        body = class_node.child_by_field("body")
        assert body is not None
        members = [
            child
            for child in body.named_children
            if child.type in {"constructor_declaration", "method_declaration"}
        ]
        for group in member_groups(members):
            if member_python_name(group[0]) == name:
                return group
    raise AssertionError(f"missing overload group {name!r}")


def test_classifies_forwarding_overloads_as_merge_forwarding() -> None:
    group = _overload_group(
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
        "of",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.MERGE_FORWARDING
    assert classification.reason == "overload group forwards to one implementation"


def test_classifies_identical_body_overloads_as_merge_equivalent() -> None:
    group = _overload_group(
        """
        public class Over {
            public int get(int value) { return 1; }
            public int get(String value) { return 1; }
        }
        """,
        "get",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.MERGE_IDENTICAL_OR_EQUIVALENT
    assert "identical or equivalent" in classification.reason


def test_classifies_runtime_value_dispatch_when_guards_are_distinct() -> None:
    group = _overload_group(
        """
        public class Over {
            public int get(int value) { return value; }
            public int get(String value) { return 1; }
        }
        """,
        "get",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.VALUE_DISPATCH_SAFE
    assert classification.guard_signatures == (
        ("isinstance({arg}, int) and not isinstance({arg}, bool)",),
        ("isinstance({arg}, str)",),
    )
    assert classification.java_type_shape_signatures == (
        ("numeric:int->int",),
        ("string:String->str",),
    )


def test_classifies_runtime_dispatch_when_erased_signatures_are_distinct() -> None:
    group = _overload_group(
        """
        class Foo {}
        class Bar {}

        public class Over {
            public int get(Foo value) { return 1; }
            public int get(Bar value) { return 2; }
        }
        """,
        "get",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.RUNTIME_DISPATCH_SAFE
    assert classification.reason == "erased Python signatures are pairwise distinct"


def test_classifies_erasure_collisions_as_unsafe() -> None:
    group = _overload_group(
        """
        public class Over {
            public int width(int value) { return value; }
            public int width(long value) { return 1; }
        }
        """,
        "width",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.ERASURE_COLLISION_UNSAFE
    assert classification.erased_signatures == (("int",), ("int",))
    assert classification.java_type_shape_signatures == (
        ("numeric:int->int",),
        ("numeric:long->int",),
    )
    assert "indistinguishable Python runtime shapes" in classification.reason


def test_constructor_pass_through_forwarding_does_not_claim_merge_support() -> None:
    group = _overload_group(
        """
        public class Box {
            public Box(int value) {
                this(Integer.valueOf(value));
            }

            public Box(Integer value) {
                value.toString();
            }
        }
        """,
        "__init__",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.ERASURE_COLLISION_UNSAFE
    assert classification.erased_signatures == (("int",), ("int",))


def test_classifies_static_instance_same_name_collision_separately() -> None:
    group = _overload_group(
        """
        public class Circuit {
            public static boolean isOpen(Circuit breaker) {
                return breaker.isOpen();
            }

            public boolean isOpen() {
                return true;
            }
        }
        """,
        "is_open",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.STATIC_INSTANCE_COLLISION
    assert classification.reason == "static and instance members share one Python name"


def test_classifies_fixed_arity_beats_varargs_as_value_dispatch_varargs_safe() -> None:
    group = _overload_group(
        """
        public class Stats {
            public static int max(int a, int b, int c) {
                return a > b ? (a > c ? a : c) : (b > c ? b : c);
            }

            public static int max(int... values) {
                return values[0];
            }
        }
        """,
        "max_",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.VALUE_DISPATCH_VARARGS_SAFE
    assert "fixed and varargs guards are pairwise distinct" in classification.reason
    assert classification.guard_signatures == (
        ("fixed", "3", "int", "int", "int"),
        ("varargs", "0", "int:spread"),
    )


def test_classifies_equivalent_varargs_erasure_collisions_as_value_dispatch() -> None:
    group = _overload_group(
        """
        public class Stats {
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
        }
        """,
        "max_",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.VALUE_DISPATCH_VARARGS_SAFE
    assert "guard collisions collapsed" in classification.reason
    assert classification.guard_signatures == (
        ("varargs", "0", "int:spread"),
        ("fixed", "3", "int", "int", "int"),
    )


def test_classifies_explicit_floating_nan_minmax_three_arg_as_equivalent() -> None:
    group = _overload_group(
        """
        public class Stats {
            public static double max(double a, double b, double c) {
                if (Double.isNaN(a)) {
                    return Double.NaN;
                }
                return Math.max(Math.max(a, b), c);
            }

            public static float max(float a, float b, float c) {
                if (Float.isNaN(a)) {
                    return Float.NaN;
                }
                return Math.max(Math.max(a, b), c);
            }
        }
        """,
        "max_",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.VALUE_DISPATCH_SAFE
    assert "equivalent arity/guard collisions collapsed" in classification.reason


def test_classifies_varargs_erasure_collisions_as_unsafe() -> None:
    group = _overload_group(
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
        "pick",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.ERASURE_COLLISION_UNSAFE
    assert classification.erased_signatures == (("*int",), ("*int",))
    assert classification.java_type_shape_signatures == (
        ("numeric:int->int",),
        ("numeric:long->int",),
    )
    assert "indistinguishable Python runtime shapes" in classification.reason


def test_classification_exposes_generic_java_shapes_before_erasure() -> None:
    group = _overload_group(
        """
        import java.util.List;

        public class GenericUnsafe {
            public Object first(List<String> values) { return values.get(0); }
            public Object first(List<Integer> values) { return values.get(0) + 1; }
        }
        """,
        "first",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.ERASURE_COLLISION_UNSAFE
    assert classification.erased_signatures == (("list",), ("list",))
    assert classification.java_type_shape_signatures == (
        ("collection:List->list[string:String->str]",),
        ("collection:List->list[numeric:Integer->int]",),
    )


def test_classifies_equivalent_arity_guard_collisions_as_value_dispatch_safe() -> None:
    group = _overload_group(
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
        "to_int_value",
    )

    classification = classify_overload_group(group, CFG)

    assert classification.kind is OverloadKind.VALUE_DISPATCH_SAFE
    assert "equivalent arity/guard collisions collapsed" in classification.reason


def test_varargs_guard_helpers_reject_non_trailing_spread_parameter() -> None:
    params = [
        ParameterInfo("values", "values", "*int", "int", is_spread=True),
        ParameterInfo("suffix", "suffix", "str", "String"),
    ]
    guards = [
        _DispatchGuard(
            "int",
            36,
            "isinstance({arg}, int) and not isinstance({arg}, bool)",
        ),
        _DispatchGuard("str", 40, "isinstance({arg}, str)"),
    ]

    assert _member_dispatch_key(params, guards) == ("invalid",)
    assert not _varargs_value_guards_checkable(params, guards)


def test_varargs_condition_skips_wildcard_spread_element_check() -> None:
    params = [
        ParameterInfo("prefix", "prefix", "str", "String"),
        ParameterInfo("values", "values", "*object", "Object", is_spread=True),
    ]
    guards = [
        _DispatchGuard("str", 40, "isinstance({arg}, str)"),
        _DispatchGuard("object", 0),
    ]

    condition = _value_dispatch_condition(guards, params)

    assert condition == "len(args) >= 1 and isinstance(args[0], str)"
