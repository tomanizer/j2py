"""Skeleton translator tests — stream pipeline rewrites."""

import pytest

from tests.translate.skeleton.helpers import (
    CFG,
    assert_module_executes,
    assert_valid_python,
    translate_source,
    translate_source_with_diagnostics,
)


def test_stream_item_name_avoids_bad_singularization() -> None:
    """Regression: _stream_item_name used to produce statu/addres/clas etc."""
    from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
    from j2py.translate.stream import _stream_item_name

    ctx = TranslationContext(cfg=CFG, diagnostics=TranslationDiagnostics())

    cases = {
        "statuses": "status",
        "status": "status",
        "addresses": "address",
        "address": "address",
        "classes": "class",
        "items": "item",
        "entries": "entry",
    }
    for src_name, want in cases.items():
        got = _stream_item_name(src_name, ctx)
        # tolerate "item_" style safety suffix from naming
        ok = got == want or got == want + "_" or got.endswith(want) or got.endswith(want + "_")
        assert ok, f"{src_name} -> {got} (wanted ~{want})"


def test_stream_pipeline_produces_sensible_loop_var_for_statuses() -> None:
    """A successful stream rewrite for a 'statuses' receiver should not emit statu/statuse."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> names(List<Status> statuses) {
                return statuses.stream()
                        .map(Status::getName)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    # The pipeline must have fired and produced a clean listcomp (coverage 1.0 for this file)
    assert coverage == 1.0
    # The loop variable should be a sensible singular ("status" or "status_" after naming),
    # not a truncated form like "statu".
    assert "for status in statuses" in python_source or "for status_ in statuses" in python_source
    # Avoid old bad truncation in the generated comp (signatures may still contain "statuses").
    assert "for statu in" not in python_source and "for statu_" not in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_pipeline_to_set_rewrite() -> None:
    """Phase 1: toSet collector now rewrites to set comprehension."""
    python_source, coverage = translate_source(
        """
        import java.util.Set;
        import java.util.stream.Collectors;

        public class Streams {
            public Set<String> unique(List<Status> statuses) {
                return statuses.stream()
                        .map(Status::getName)
                        .collect(Collectors.toSet());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "{" in python_source and " for " in python_source and "}" in python_source
    assert "for status in statuses" in python_source or "for status_ in statuses" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_pipeline_joining_basic() -> None:
    """Phase 1: basic Collectors.joining() rewrites to .join(genexp)."""
    python_source, coverage = translate_source(
        """
        import java.util.stream.Collectors;

        public class Streams {
            public String joined(List<String> parts) {
                return parts.stream()
                        .filter(s -> !s.isEmpty())
                        .collect(Collectors.joining(", "));
            }
        }
        """,
    )

    assert coverage == 1.0
    assert ".join(" in python_source
    assert "for " in python_source and " in parts" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_pipeline_argument_search_ignores_comment_tokens() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.stream.Collectors;

        public class Streams {
            public String joined(List<String> parts) {
                return parts.stream()
                        .filter(/* keep non-empty */ s -> !s.isEmpty())
                        .collect(Collectors.joining(", "));
            }
        }
        """,
    )

    assert coverage == 1.0
    assert ".join(" in python_source
    assert "if not _j2py_is_empty(part)" in python_source
    subject = assert_module_executes(python_source)["Streams"]()
    assert subject.joined(["", "one", "", "two"]) == "one, two"
    with pytest.raises(AttributeError):
        subject.joined(["one", None])
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_source_call_uses_valid_loop_target_for_collection_values() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.Set;
        import java.util.stream.Collectors;

        public class Streams {
            public Set<ExecutableHint> constructors(Builder builder) {
                return builder.constructors.values().stream()
                        .map(ExecutableHint.Builder::build)
                        .collect(Collectors.toSet());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "for values() in" not in python_source
    assert "for value in builder.constructors.values()" in python_source
    assert "value.build()" in python_source
    assert_valid_python(python_source)


def test_stream_source_getter_call_uses_valid_loop_target_for_joining() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.stream.Collectors;

        public class Streams {
            public String signature(JdkProxyHint left) {
                return left.getProxiedInterfaces().stream()
                        .map(TypeReference::getCanonicalName)
                        .collect(Collectors.joining(","));
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "for get_proxied_interfaces() in" not in python_source
    assert "for interface in left.get_proxied_interfaces()" in python_source
    assert "interface.get_canonical_name()" in python_source
    assert_valid_python(python_source)


def test_stream_pipeline_sorted_and_distinct() -> None:
    """Phase 2: support .sorted() and .distinct() as post-wraps on the comp."""
    # Safe when they appear late in the chain before terminal.
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> sortedUnique(List<String> items) {
                return items.stream()
                        .filter(s -> s.length() > 0)
                        .sorted()
                        .distinct()
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert coverage == 1.0
    # Should have the inner comp wrapped with sorted and distinct
    assert "list(dict.fromkeys(sorted(" in python_source
    assert " for " in python_source and " in items" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


@pytest.mark.parametrize(
    ("comparator", "values", "expected"),
    [
        ("(a, b) -> b - a", [1, 2, 3], [3, 2, 1]),
        ("(left, right) -> right - left", [], []),
        ("(a, b) -> b - a", [-2147483648, 1], [-2147483648, 1]),
        ("(a, b) -> (a % 2) - (b % 2)", [3, 2, 4, -1, 1], [-1, 2, 4, 3, 1]),
        ("(Integer x, Integer y) -> Integer.compare(y, x)", [1, 3, -2], [3, 1, -2]),
        ("Integer::compare", [3, 1, 2], [1, 2, 3]),
        ("(a, b) -> -Integer.compare(a, b)", [2, 1], [2, 1]),
        ("(a, b) -> Integer.compare(a, b) * -1", [1, 2], [2, 1]),
        ("(a, b) -> Integer.compare(a < 0 ? -1 : 1, b < 0 ? -1 : 1)", [1, -1], [-1, 1]),
        ("", [3, 1, 2], [1, 2, 3]),
    ],
)
def test_stream_pipeline_sorted_order(
    comparator: str, values: list[int], expected: list[int]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;

        class Streams {{
            static List<Integer> run(List<Integer> xs) {{
                return xs.stream().sorted({comparator}).toList();
            }}
        }}
        """,
    )
    assert result.diagnostics.unhandled == []
    run = assert_module_executes(result.source)["Streams"].run
    assert run(values) == expected
    if not comparator:
        assert "cmp_to_key" not in result.source


@pytest.mark.parametrize("comparator", ["Integer::compare", "(a, b) -> Integer.compare(a, b)"])
@pytest.mark.parametrize("nested", [False, True])
def test_stream_sorted_declared_integer_needs_a_project_comparator(
    comparator: str, nested: bool
) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.import_map["example.Integer"] = ""
    owner = "java.lang.Integer" if nested else "example.Integer"
    declaration = (
        "static class Integer { static int compare(int a, int b) { return b - a; } }"
        if nested
        else ""
    )
    result = translate_source_with_diagnostics(
        f"""
        import {owner};
        import java.util.List;
        class C {{
            {declaration}
            static List<java.lang.Integer> run(List<java.lang.Integer> xs) {{
                return xs.stream().sorted({comparator}).toList();
            }}
        }}
        """,
        cfg,
    )
    # A project comparator may order descending even when its name is Integer.
    run = assert_module_executes(result.source)["C"].run
    with pytest.raises(NotImplementedError, match="Integer"):
        run([1, 2])
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)


def test_stream_sorted_explicit_java_lang_integer_wins_over_project_import() -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.import_map["example.Integer"] = ""
    result = translate_source_with_diagnostics(
        """
        import example.Integer;
        import java.util.List;
        class C {
            static List<java.lang.Integer> run(List<java.lang.Integer> xs) {
                return xs.stream().sorted(java.lang.Integer::compare).toList();
            }
        }
        """,
        cfg,
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["C"].run([2, 1]) == [1, 2]


@pytest.mark.parametrize("comparator", ["Integer::compare", "(a, b) -> Integer.compare(a, b)"])
def test_stream_sorted_local_integer_is_not_a_jdk_method(comparator: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        class C {{
            static List<Integer> run(List<Integer> xs) {{
                class Integer {{
                    static int compare(int a, int b) {{ return b - a; }}
                }}
                return xs.stream().sorted({comparator}).toList();
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    with pytest.raises(NotImplementedError, match="Integer"):
        run([1, 2])
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)


@pytest.mark.parametrize(
    ("parameters", "expected"),
    [
        ("Object a, Object b", [2, 1]),
        ("Integer a, Integer b", [1, 2]),
        ("var a, var b", [1, 2]),
        ("a, b", [1, 2]),
    ],
)
def test_stream_sorted_parameter_types_choose_the_comparison(
    parameters: str, expected: list[int]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;

        class C {{
            static int rank(Object n) {{ return 0; }}
            static int rank(Integer n) {{ return n; }}
            static int rank(Long n) {{ return 1; }}

            static List<Integer> run(List<Integer> xs) {{
                return xs.stream().sorted(({parameters}) -> C.rank(a) - C.rank(b)).toList();
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([2, 1]) == expected


@pytest.mark.parametrize(
    ("key", "values", "expected"),
    [
        ('indexOf("x")', ["😀x", "ax"], ["ax", "😀x"]),
        ('indexOf("x", 2)', ["😀x", "ax"], ["ax", "😀x"]),
        ("indexOf(120)", ["😀x", "ax"], ["ax", "😀x"]),
        ("indexOf(0x1F600)", ["a😀", "😀"], ["😀", "a😀"]),
        ("indexOf(0xDE00)", ["a😀", "😀"], ["😀", "a😀"]),
        ('indexOf("", 99)', ["😀", "a"], ["a", "😀"]),
        ('indexOf("x", -1)', ["ax", "xx"], ["xx", "ax"]),
    ],
)
def test_stream_sorted_string_index_key_uses_utf16(
    key: str, values: list[str], expected: list[str]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        class C {{
            static List<String> run(List<String> xs) {{
                return xs.stream().sorted((a, b) -> Integer.compare(a.{key}, b.{key})).toList();
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert run(values) == expected
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize("op", ["<<", ">>", ">>>"])
def test_stream_sorted_shift_keys_need_signed_width_review(op: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        class C {{
            static List<Integer> run(List<Integer> xs) {{
                return xs.stream().sorted((a, b) -> Integer.compare(a {op} 1, b {op} 1)).toList();
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    # Java wraps 1073741824 << 1 to -2147483648. An unbounded shift reverses the order.
    with pytest.raises(NotImplementedError):
        run([0, 1073741824])
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)


@pytest.mark.parametrize("comparator", ["Integer::compare", "(a, b) -> -Integer.compare(a, b)"])
def test_stream_sorted_integer_compare_rejects_null_when_compared(comparator: str) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map["java.lang.NullPointerException"] = "LookupError"
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        class C {{
            static List<Integer> run(List<Integer> xs) {{
                return xs.stream().sorted({comparator}).toList();
            }}
        }}
        """,
        cfg,
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([None]) == [None]
    with pytest.raises(LookupError):
        run([1, None])


def test_stream_sorted_integer_compare_evaluates_keys_once() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.function.ToIntFunction;

        class C {
            static List<Integer> run(List<Integer> xs, ToIntFunction<Integer> score) {
                return xs.stream().sorted((a, b) ->
                    Integer.compare(score.applyAsInt(a), score.applyAsInt(b))).toList();
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    calls: list[int] = []

    class Score:
        def apply_as_int(self, x: int) -> int:
            calls.append(x)
            return x

    assert run([2, 1], Score()) == [1, 2]
    assert calls == [1, 2]


@pytest.mark.parametrize("comparator", ["Integer::compare", "(a, b) -> Integer.compare(a, b)"])
def test_stream_sorted_shadowed_integer_is_not_the_jdk_comparator(comparator: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Comparator;
        import java.util.List;

        class C {
            static List<Integer> run(List<Integer> xs, Comparator<Integer> Integer) {
                return xs.stream().sorted(COMPARATOR).toList();
            }
        }
        """.replace("COMPARATOR", comparator),
    )
    run = assert_module_executes(result.source)["C"].run

    class Descending:
        def compare(self, left: int, right: int) -> int:
            return right - left

    with pytest.raises(NotImplementedError, match="Integer"):
        run([1, 2], Descending())
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)


def test_nested_sort_unknown_mapped_capture_width_is_a_gap() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        class C {
            static List<List<Integer>> run(List<Integer> xs, List<Integer> ys) {
                return xs.stream().map(x -> x + 0).map(t -> ys.stream()
                        .sorted((a, b) -> t + 1 < 0 ? b - a : a - b).toList()).toList();
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    # Java wraps the captured Integer addition, so the inner list must be [2, 1].
    with pytest.raises(NotImplementedError, match="t"):
        run([2147483647], [1, 2])
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)


@pytest.mark.parametrize("local", ["", "int item = 1;"])
@pytest.mark.parametrize("hints", [True, False])
def test_nested_sort_captures_outer_stream_element(local: str, hints: bool) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.emit_type_hints = hints
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<List<Integer>> run(List<Integer> xs, List<Integer> ys) {
                LOCAL
                return xs.stream().map(x -> ys.stream()
                        .sorted((a, b) -> x > 0 ? a - b : b - a).toList()).toList();
            }
        }
        """.replace("LOCAL", local),
        cfg,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([-1, 1], [1, 2]) == [[2, 1], [1, 2]]


def test_nested_sort_preserves_outer_integer_width() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<List<Integer>> run(List<? extends Integer> xs, List<Integer> ys) {
                return xs.stream().map(x -> ys.stream()
                        .sorted((a, b) -> x + 1 < 0 ? b - a : a - b).toList()).toList();
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([2147483647], [1, 2]) == [[2, 1]]


def test_stream_sorted_bounded_integers_preserve_comparator_overflow() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        class C {
            static List<? extends Integer> run(List<? extends Integer> xs) {
                return xs.stream().sorted((a, b) -> b - a).toList();
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([-2147483648, 1]) == [-2147483648, 1]
    assert not result.diagnostics.unhandled


def test_stream_sorted_comparator_names_do_not_hide_parameters() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        class C {
            static List<Integer> run(List<Integer> xs, int _j2py_cmp_to_key) {
                return xs.stream().sorted((aB, a_b) -> (a_b - aB) * _j2py_cmp_to_key).toList();
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([3, 1, 2], 1) == [3, 2, 1]
    assert run([3, 1, 2], -1) == [1, 2, 3]


def test_stream_sorted_comparator_captures_and_distinct() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        class C {
            static List<Integer> run(List<Integer> items, boolean reverse) {
                return items.stream().distinct()
                    .sorted((a, b) -> reverse ? b - a : a - b)
                    .collect(Collectors.toList());
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([1, 3, 1, 2], True) == [3, 2, 1]
    assert run([1, 3, 1, 2], False) == [1, 2, 3]


@pytest.mark.parametrize(
    ("comparator", "reverse"),
    [("String::compareTo", False), ("(a, b) -> b.compareTo(a)", True)],
)
def test_stream_sorted_string_comparator_uses_utf16(comparator: str, reverse: bool) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        class C {
            static String run(List<String> words) {
                return words.stream().sorted(COMPARATOR).collect(Collectors.joining("|"));
            }
        }
        """.replace("COMPARATOR", comparator),
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    # Java compares the high surrogate of U+10000 before the BMP character U+E000.
    ordered = ["a", "aa", "\ud800", "\U00010000", "😀", "\ue000"]
    assert run(["\ue000", "aa", "😀", "\U00010000", "a", "\ud800"]) == "|".join(
        reversed(ordered) if reverse else ordered
    )


@pytest.mark.parametrize(
    "comparator",
    ["order", "Comparator.reverseOrder()", "(x, y) -> { return y - x; }", "C::byScore"],
)
def test_untranslated_stream_comparator_is_a_gap(comparator: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Comparator;
        import java.util.List;

        class C {
            static int byScore(Integer x, Integer y) { return y - x; }

            static List<Integer> run(List<Integer> xs, Comparator<Integer> order) {
                return xs.stream().sorted(COMPARATOR).toList();
            }
        }
        """.replace("COMPARATOR", comparator),
    )
    assert result.coverage < 1.0
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)
    assert "return sorted([item for item in xs])" not in result.source
    assert_valid_python(result.source)


def test_comparator_needing_a_local_switch_helper_is_a_gap() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        class C {
            static List<String> run(List<String> xs) {
                return xs.stream().sorted((a, b) -> switch (a) {
                    case String s when !s.isEmpty() -> s.length() - b.length();
                    default -> -b.length();
                }).toList();
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    with pytest.raises(NotImplementedError, match="switch"):
        run(["ab", "a"])
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)
    assert "_j2py_switch_" not in result.source
    assert "_j2py_utf16_length" not in result.source


def test_untranslated_string_comparison_is_a_gap() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        class C {
            static List<String> run(List<String> words) {
                return words.stream().sorted((a, b) -> a.compareToIgnoreCase(b)).toList();
            }
        }
        """,
    )
    assert any("sorted comparator" in d.reason for d in result.diagnostics.unhandled)
    assert_valid_python(result.source)


def test_stream_sorted_before_map_falls_back_to_preserve_order() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> sortedNames(List<Item> items) {
                return items.stream()
                        .sorted()
                        .map(Item::getName)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "stream map after sorted/distinct requires order-preserving translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "return sorted([item.get_name() for item in items])" not in result.source
    assert_valid_python(result.source)


@pytest.mark.parametrize(
    "chain",
    [
        ".sorted(order).map(x -> x + 1).collect(Collectors.toList())",
        ".sorted((a, b) -> b - a).map(x -> x + 1).collect(Collectors.toList())",
        ".sorted(order).collect(Collectors.toSet())",
        ".sorted((a, b) -> b - a).collect(Collectors.toSet())",
    ],
)
def test_rejected_stream_sort_discards_its_helpers_and_imports(chain: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.Comparator;
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {{
            public static Object apply(List<Integer> xs, Comparator<Integer> order,
                                       boolean useOrder) {{
                if (useOrder) {{
                    return xs.stream(){chain};
                }}
                return xs.stream().sorted().collect(Collectors.toList());
            }}
        }}
        """
    )

    assert any("requires order-" in item.reason for item in result.diagnostics.unhandled)
    streams = assert_module_executes(result.source)["Streams"]
    assert streams.apply([3, 1, 2], None, False) == [1, 2, 3]
    assert "__j2py_todo__" not in result.source
    assert "_j2py_cmp_to_key" not in result.source
    assert "def _j2py_compare_" not in result.source


def test_rejected_stream_sort_keeps_only_the_retranslated_source_helper() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public static List<Integer> apply(List<Integer> xs, boolean again) {
                if (again) {
                    return xs.stream().sorted((a, b) -> b - a).collect(Collectors.toList())
                            .stream().sorted().map(x -> x + 1).collect(Collectors.toList());
                }
                return xs.stream().sorted((a, b) -> a - b).collect(Collectors.toList());
            }
        }
        """
    )

    assert any("requires order-" in item.reason for item in result.diagnostics.unhandled)
    streams = assert_module_executes(result.source)["Streams"]
    assert streams.apply([3, 1, 2], False) == [1, 2, 3]
    assert result.source.count("def _j2py_compare_") == 2


def test_stream_alias_does_not_replace_a_later_local() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public static int apply(List<Integer> xs) {
                List<Integer> ys = xs.stream().map(value -> value + 1)
                        .collect(Collectors.toList());
                int value = ys.size();
                return value;
            }
        }
        """
    )

    assert not result.diagnostics.unhandled
    streams = assert_module_executes(result.source)["Streams"]
    assert streams.apply([3, 1, 2]) == 3


def test_stream_source_parameter_does_not_hide_a_field() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.function.Predicate;
        import java.util.stream.Collectors;

        public class Scoped {
            int count = 7;
            static List<Integer> keep(List<Integer> xs, Predicate<Integer> test) {
                return xs;
            }
            public int size(List<Integer> xs) {
                List<Integer> result = Scoped.keep(xs, count -> count > 0).stream()
                        .sorted().collect(Collectors.toList());
                return count + result.size();
            }
        }
        """
    )

    assert not result.diagnostics.unhandled
    scoped = assert_module_executes(result.source)["Scoped"]
    assert scoped().size([3, 1, 2]) == 10


def test_rejected_sort_leaves_no_bindings_or_cast_comments() -> None:
    from j2py.parse.java_ast import parse_source
    from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
    from j2py.translate.stream import _translate_stream_pipeline

    parsed = parse_source(
        """
        import java.util.List;
        public class Streams {
            public List<String> apply(List<Object> xs) {
                return xs.stream().filter(x -> x instanceof String s)
                        .map(x -> (String) x).sorted().limit(1).toList();
            }
        }
        """
    )
    stream = next(
        n for n in parsed.root.find_all("method_invocation") if n.text.endswith(".toList()")
    )
    ctx = TranslationContext(cfg=CFG, diagnostics=TranslationDiagnostics())
    assert _translate_stream_pipeline(stream, ctx) is None
    assert any("limit" in d.reason for d in ctx.diagnostics.unhandled)
    assert not ctx.pending_expression_comments
    assert not ctx.pattern_bindings


def test_stream_distinct_before_map_falls_back_to_preserve_order() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> uniqueNames(List<Item> items) {
                return items.stream()
                        .distinct()
                        .map(Item::getName)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "stream map after sorted/distinct requires order-preserving translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "dict.fromkeys([item.get_name() for item in items])" not in result.source
    assert_valid_python(result.source)


def test_joining_with_prefix_suffix_falls_back() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.stream.Collectors;

        public class Streams {
            public String joined(List<String> parts) {
                return parts.stream()
                        .collect(Collectors.joining(", ", "[", "]"));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "Collectors.joining with prefix/suffix requires manual translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_stream_pipeline_grouping_by_basic() -> None:
    """Phase 3: basic groupingBy produces helper with defaultdict accumulation."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            public Map<String, List<String>> byFirst(List<String> items) {
                return items.stream()
                        .filter(s -> !s.isEmpty())
                        .collect(Collectors.groupingBy(s -> s.substring(0,1)));
            }
        }
        """,
    )

    assert coverage > 0.5  # at least the construct itself handled
    assert "def _j2py_groupby_" in python_source
    assert "from collections import defaultdict" in python_source
    assert "groups[key].append" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_pipeline_grouping_by_mapping_to_list() -> None:
    """groupingBy + Collectors.mapping(identity, toList()) uses groupby helper."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            record Item(String category, int value) {}

            public Map<String, List<Item>> byCategory(List<Item> items) {
                return items.stream()
                        .collect(Collectors.groupingBy(
                                Item::category,
                                Collectors.mapping(i -> i, Collectors.toList())
                        ));
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def _j2py_groupby_" in python_source
    assert "item.category" in python_source
    assert "groups[key].append(item)" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_pipeline_grouping_by_non_identity_mapping_falls_back() -> None:
    """Non-identity mapping downstream still records explicit diagnostic."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            record Item(String category, int value) {}

            public Map<String, List<String>> byCategory(List<Item> items) {
                return items.stream()
                        .collect(Collectors.groupingBy(
                                Item::category,
                                Collectors.mapping(i -> i.category(), Collectors.toList())
                        ));
            }
        }
        """,
    )

    reasons = [u.reason for u in result.diagnostics.unhandled]
    assert any(
        "Collectors.groupingBy with downstream collector requires manual translation" in r
        for r in reasons
    )
    assert_valid_python(result.source)


def test_stream_pipeline_to_map_basic() -> None:
    """Filter the input before calling both method references."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            public Map<String, Integer> toMap(List<Item> items) {
                return items.stream()
                        .filter(i -> i.getValue() > 0)
                        .collect(Collectors.toMap(Item::getKey, Item::getValue));
            }
        }
        """,
    )

    class Item:
        def __init__(self, key: str, value: int) -> None:
            self.key = key
            self.value = value

        def get_key(self) -> str:
            return self.key

        def get_value(self) -> int:
            return self.value

    assert result.diagnostics.unhandled == []
    streams = assert_module_executes(result.source)["Streams"]()
    items = [Item("a", 3), Item("b", 0), Item("c", 5)]
    assert streams.to_map(items) == {"a": 3, "c": 5}


@pytest.mark.parametrize(
    ("mappers", "expected"),
    [
        ("k -> k, v -> v * 10", {2: 20, 3: 30}),
        ("/* key */ k -> k % 2, /* value */ v -> v * 10", {0: 20, 1: 30}),
        ("k -> k + 1, Function.identity()", {3: 2, 4: 3}),
        ("Function.identity(), String::valueOf", {2: "2", 3: "3"}),
        ("k -> k, java.lang.String::valueOf", {2: "2", 3: "3"}),
        ("java.util.function.Function.identity(), v -> v * 2", {2: 4, 3: 6}),
        ("C::timesTwo, v -> v", {4: 2, 6: 3}),
    ],
)
def test_to_map_applies_both_mappers(mappers: str, expected: dict[int, object]) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.function.Function;
        import java.util.stream.Collectors;

        class C {
            static int timesTwo(int value) { return value * 2; }

            static Map<Integer, ?> run(List<Integer> xs) {
                return xs.stream().collect(Collectors.toMap(MAPPERS));
            }
        }
        """.replace("MAPPERS", mappers),
    )
    assert result.diagnostics.unhandled == []
    run = assert_module_executes(result.source)["C"].run
    assert run([2, 3]) == expected
    assert run([]) == {}


@pytest.mark.parametrize(
    ("element", "mappers", "expected"),
    [
        ("Integer", "C::pick, v -> v", {"int": 2}),
        ("Long", "k -> k, C::pick", {2: "long"}),
        ("? extends Integer", "k -> k, C::pick", {2: "int"}),
        ("Integer", "k -> C.pick(k), v -> v", {"int": 2}),
        ("java.lang.Long", "k -> k, v -> C.pick(v)", {2: "long"}),
        ("Short", "k -> k, C::pick", {2: "int"}),
    ],
)
def test_to_map_resolves_erased_static_overloads(
    element: str, mappers: str, expected: dict[object, object]
) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static String pick(int value) { return "int"; }
            static String pick(long value) { return "long"; }

            static Map<?, ?> run(List<ELEMENT> xs) {
                return xs.stream().collect(Collectors.toMap(MAPPERS));
            }
        }
        """.replace("ELEMENT", element).replace("MAPPERS", mappers),
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([2]) == expected
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize("hints", [True, False])
@pytest.mark.parametrize("expression", ["new C()", "(new C())", "obtain()", "C.obtain()"])
def test_to_map_static_forwarder_evaluates_qualifier_at_each_call(
    expression: str, hints: bool
) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;
        class C {
            static int visits = 0;
            C() { C.visits = C.visits + 1; }
            static C obtain() { C.visits = C.visits + 1; return null; }
            static int pick(int n) { return n + C.visits; }
            static Map<Integer, Integer> run(List<Integer> values) {
                return values.stream().filter(x -> x > 0)
                    .collect(Collectors.toMap(k -> EXPR.pick(k), v -> EXPR.pick(v)));
            }
        }
        """.replace("EXPR", expression),
        CFG.model_copy(update={"emit_type_hints": hints}),
    )
    assert not result.diagnostics.unhandled
    cls = assert_module_executes(result.source)["C"]
    assert cls.run([]) == cls.run([0, -1]) == {}
    assert cls.visits == 0
    assert cls.run([1, -1, 2]) == {2: 3, 5: 6}
    assert cls.visits == 4


def test_to_map_static_forwarder_propagates_qualifier_failure_before_argument() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;
        class C {
            C() { throw new IllegalArgumentException("construct"); }
            static int pick(int n) { return n; }
            static Map<Integer, Integer> run(List<Integer> values) {
                return values.stream().collect(Collectors.toMap(k -> k, v -> new C().pick(v)));
            }
        }
        """
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([]) == {}
    for value in (None, 1):
        with pytest.raises(ValueError, match="construct"):
            run([value])


@pytest.mark.parametrize(
    ("element", "method", "ordinary", "overflow"),
    [
        ("Integer", "incrementExact", 3, 2**31 - 1),
        ("Integer", "decrementExact", 1, -(2**31)),
        ("Integer", "negateExact", -2, -(2**31)),
        ("Long", "incrementExact", 3, 2**63 - 1),
        ("Long", "decrementExact", 1, -(2**63)),
        ("Long", "negateExact", -2, -(2**63)),
        ("Long", "toIntExact", 2, 2**31),
    ],
)
def test_to_map_checked_math_reference(
    element: str, method: str, ordinary: int, overflow: int
) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<?, ?> run(List<ELEMENT> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, java.lang.Math::METHOD));
            }
        }
        """.replace("ELEMENT", element).replace("METHOD", method),
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([2]) == {2: ordinary}
    if element == "Long" and method == "incrementExact":
        assert run([2**31 - 1]) == {2**31 - 1: 2**31}
    with pytest.raises(OverflowError):
        run([overflow])
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    ("static_import", "element", "expression", "value", "expected"),
    [
        ("round", "Long", "round(v)", 16_777_217, 16_777_216),
        ("round", "Long", "round(v) == 16777216", 16_777_217, True),
        ("floor", "Long", "floor(v)", 2**53 + 1, 9_007_199_254_740_992.0),
        ("round", "Long", "Math.round(16777217L)", 1, 16_777_216),
        ("round", "Long", "Math.round(bound)", 1, 16_777_216),
        ("round", "String", "Math.round(v.charAt(0))", "A", 65),
        ("round", "Long", "Math.floor((float) v)", 16_777_217, 16_777_216.0),
        ("round", "Long", "Math.round((double) v)", 16_777_217, 16_777_217),
        ("round", "Integer", "Math.log(v - 1.0d)", 1, -float("inf")),
        ("round", "Integer", "Math.sqrt(v - 2.0d)", 1, float("nan")),
    ],
)
def test_to_map_math_argument_uses_its_own_type(
    static_import: str, element: str, expression: str, value: object, expected: object
) -> None:
    import math

    result = translate_source_with_diagnostics(
        f"""
        import static java.lang.Math.{static_import};
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<Integer, Object> run(List<{element}> xs, long bound) {{
                return xs.stream().collect(Collectors.toMap(k -> 1, v -> {expression}));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    actual = run([value], 16_777_217)[1]
    assert type(actual) is type(expected)
    if isinstance(expected, float) and math.isnan(expected):
        assert math.isnan(actual)
    else:
        assert actual == expected


@pytest.mark.parametrize(
    ("imports", "member", "expression"),
    [
        ("", "", "Math.round(Math.abs(v))"),
        ("", "", "Math.round(v << 0)"),
        ("", "", "Math.round(v > 0 ? v : -v)"),
        ("import static java.lang.Math.*;", "", "round(v)"),
        (
            "import static java.lang.Math.round;",
            "static int round(Long n) { return 100; }",
            "round(v) + 1",
        ),
    ],
)
def test_to_map_reports_uncertain_math_calls(imports: str, member: str, expression: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        {imports}
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            {member}
            static Map<Long, Integer> run(List<Long> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, v -> {expression}));
            }}
        }}
        """,
    )
    assert result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    with pytest.raises(NotImplementedError):
        run([16_777_217])


@pytest.mark.parametrize(
    ("element", "expression", "value", "expected"),
    [
        ("Long", "Math.floor(v) == 9007199254740993L", 2**53 + 1, True),
        ("Long", "Math.ceil(v) <= -9007199254740993L", -(2**53 + 1), True),
        ("Long", "Math.round(v) + 1", 2**63 - 1, -(2**31)),
        ("Double", "Math.round(v) + 1", float("inf"), -(2**63)),
        ("Long", "round(v) + 1", 2**63 - 1, -(2**31)),
        ("Double", "Math.round((float) (double) v)", 16_777_217.0, 16_777_216),
        ("Long", "Math.round((v + 0L)) + 1", 2**63 - 1, -(2**31)),
        ("Double", "Math.floor((float) (v + 0.0d))", 16_777_217.0, 16_777_216.0),
    ],
)
def test_to_map_math_result_retains_the_java_return_type(
    element: str, expression: str, value: int | float, expected: int | float | bool
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import static java.lang.Math.round;
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<Integer, Object> run(List<{element}> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> 1, v -> {expression}));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([value]) == {1: expected}


@pytest.mark.parametrize(
    ("element", "value", "expected"),
    [("Double", 2.5, 3), ("Long", 16_777_217, 16_777_216)],
)
def test_stream_map_round_preserves_overload(
    element: str, value: int | float, expected: int
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static List<? extends Number> run(List<{element}> xs) {{
                return xs.stream().map(v -> Math.round(v)).collect(Collectors.toList());
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([value]) == [expected]


def test_to_map_declared_mapper_precedes_wildcard_math_import() -> None:
    result = translate_source_with_diagnostics(
        """
        import static java.lang.Math.*;
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static int round(Long n) { return 100; }
            static Map<Long, Integer> run(List<Long> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, v -> round(v)));
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([1]) == {1: 100}


@pytest.mark.parametrize("mapper", ["Math::METHOD", "v -> Math.METHOD(v)"])
@pytest.mark.parametrize(
    ("element", "method", "value", "expected"),
    [
        ("Long", "round", 16_777_217, 16_777_216),
        ("Integer", "round", -16_777_219, -16_777_220),
        ("Long", "round", 2**63 - 1, 2**31 - 1),
        ("Long", "round", -(2**63), -(2**31)),
        ("Character", "round", "A", 65),
        ("Long", "floor", 2**53 + 1, 9_007_199_254_740_992.0),
        ("Long", "ceil", -(2**53 + 3), -9_007_199_254_740_996.0),
        ("Character", "ceil", "A", 65.0),
        ("Integer", "sqrt", -1, float("nan")),
        ("Long", "log", 0, -float("inf")),
        ("Double", "round", 0.49999999999999994, 0),
        ("Double", "round", -1.5, -1),
        ("Double", "round", 2.5, 3),
        ("Double", "round", float("inf"), 2**63 - 1),
        ("Double", "round", -float("inf"), -(2**63)),
        ("Double", "round", float("nan"), 0),
        ("Float", "round", float("inf"), 2**31 - 1),
        ("Float", "round", -float("inf"), -(2**31)),
        ("Double", "floor", -0.0, -0.0),
        ("Double", "ceil", -0.25, -0.0),
        ("Double", "floor", float("inf"), float("inf")),
        ("Double", "floor", float("nan"), float("nan")),
        ("Float", "ceil", -float("inf"), -float("inf")),
        ("Double", "sqrt", -0.0, -0.0),
        ("Double", "log", -0.5, float("nan")),
    ],
)
def test_to_map_uses_the_numeric_math_overload(
    mapper: str, element: str, method: str, value: object, expected: int | float
) -> None:
    import math

    target = "Double"
    if method == "round":
        target = "Long" if element == "Double" else "Integer"
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<Integer, {target}> run(List<{element}> xs) {{
                return xs.stream().collect(
                        Collectors.<{element}, Integer, {target}>toMap(k -> 1,
                                {mapper.replace("METHOD", method)}));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    actual = run([value])[1]
    assert type(actual) is type(expected)
    if math.isnan(expected):
        assert math.isnan(actual)
    else:
        assert actual == expected
        assert math.copysign(1, actual) == math.copysign(1, expected)
    with pytest.raises(AttributeError):
        run([None])


@pytest.mark.parametrize(
    ("method", "number", "expression", "expected"),
    [
        ("round", 16_777_217, "v", 16_777_216),
        ("round", 16_777_217, "v + 0L", 16_777_216),
        ("floor", 2**53 + 1, "v", 9_007_199_254_740_992.0),
        ("ceil", -(2**53 + 3), "v + 0L", -9_007_199_254_740_996.0),
    ],
)
def test_to_map_composed_math_keeps_the_promoted_argument(
    method: str, number: int, expression: str, expected: int | float
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<Long, Boolean> run(List<Long> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k,
                        v -> java.lang.Math.{method}({expression}) == {expected}));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([number]) == {number: True}


@pytest.mark.parametrize(
    "mapper",
    [
        "C::pick",
        "Math::incrementExact",
        "Math::round",
        "v -> Math.floor(v)",
        "Integer::valueOf",
        "Long::valueOf",
        "v -> Math.abs(v)",
        "v -> Math.abs(v) < 0",
        "v -> C.pick(v)",
    ],
)
def test_to_map_does_not_guess_static_mapper_width(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static String pick(int value) { return "int"; }
            static String pick(long value) { return "long"; }

            static Map<?, ?> run(List<Integer> xs) {
                return getRows(xs).stream().collect(Collectors.toMap(k -> k, MAPPER));
            }

            static List<Integer> getRows(List<Integer> xs) { return xs; }
        }
        """.replace("MAPPER", mapper),
    )
    assert any("value mapper" in d.reason for d in result.diagnostics.unhandled)
    with pytest.raises(NotImplementedError, match="toMap"):
        assert_module_executes(result.source)["C"].run([1])


@pytest.mark.parametrize(("element", "minimum"), [("Integer", -(2**31)), ("Long", -(2**63))])
@pytest.mark.parametrize("mapper", ["Math::abs", "v -> Math.abs(v)"])
def test_to_map_math_abs_preserves_minimum(element: str, minimum: int, mapper: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<?, ?> run(List<ELEMENT> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, MAPPER));
            }
        }
        """.replace("ELEMENT", element).replace("MAPPER", mapper),
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([minimum, -2]) == {minimum: minimum, -2: 2}


@pytest.mark.parametrize(
    ("element", "minimum", "value", "overflows"),
    [
        ("Integer", -(2**31), "v", True),
        ("Long", -(2**63), "v", True),
        ("Integer", -(2**31), "v + 0", True),
        ("Long", -(2**63), "v + 0", True),
        ("Integer", -(2**31), "v + 0L", False),
    ],
)
def test_to_map_composed_abs_preserves_minimum(
    element: str, minimum: int, value: str, overflows: bool
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<{element}, Boolean> run(List<{element}> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, v -> Math.abs({value}) < 0));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([minimum, -2]) == {minimum: overflows, -2: False}
    assert not result.diagnostics.unhandled
    if value == "v":
        with pytest.raises(AttributeError):
            run([None])


@pytest.mark.parametrize(
    "mapper",
    [
        "C::pick",
        "v -> C.pick(v)",
        "C::primitive",
        "v -> C.primitive(v)",
        "v -> primitive(v)",
        "v -> Math.abs(v)",
        "v -> Math.incrementExact(v)",
        "Math::incrementExact",
        "Math::abs",
        "Math::toIntExact",
    ],
)
@pytest.mark.parametrize("mapped_error", [AttributeError, ValueError])
def test_to_map_unboxes_before_calling_a_primitive_mapper(
    mapper: str, mapped_error: type[Exception]
) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map["java.lang.NullPointerException"] = mapped_error.__name__
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static String pick(int n) { return "int"; }
            static String pick(long n) { return "long"; }
            static String primitive(long n) { return "value"; }
            static String boxed(Long n) { return n == null ? "null" : "value"; }

            static Map<?, ?> run(List<Long> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, MAPPER));
            }

            static Map<?, ?> nullable(List<Long> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, C::boxed));
            }
        }
        """.replace("MAPPER", mapper),
        cfg,
    )
    cls = assert_module_executes(result.source)["C"]
    assert not result.diagnostics.unhandled
    assert cls.nullable([None]) == {None: "null"}
    with pytest.raises(mapped_error):
        cls.run([None])


@pytest.mark.parametrize(
    ("mapper", "expected"),
    [
        ("Math::incrementExact", 98),
        ("java.lang.Math::abs", 97),
        ("Math::decrementExact", 96),
        ("Math::negateExact", -97),
        ("Math::toIntExact", 97),
        ("v -> Math.incrementExact(v)", 98),
        ("Integer::toString", "97"),
        ("Long::valueOf", 97),
        ("C::number", 97),
        ("v -> C.number(v)", 97),
        ("v -> number(v)", 97),
        ("C::choose", 97),
        ("v -> C.choose(v)", 97),
        ("C::letter", "a"),
        ("v -> C.letter(v)", "a"),
    ],
)
def test_to_map_promotes_character_only_for_numeric_parameters(
    mapper: str, expected: object
) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static int number(int n) { return n; }
            static int choose(int n) { return n; }
            static long choose(long n) { return -1L; }
            static char letter(char ch) { return ch; }

            static Map<?, ?> run(List<? extends java.lang.Character> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, MAPPER));
            }
        }
        """.replace("MAPPER", mapper),
    )
    run = assert_module_executes(result.source)["C"].run
    assert run(["a"]) == {"a": expected}
    assert not result.diagnostics.unhandled
    with pytest.raises(AttributeError):
        run([None])


@pytest.mark.parametrize(
    ("element", "parameter", "value", "expected"),
    [
        ("Long", "double", 9_007_199_254_740_993, 9_007_199_254_740_992.0),
        ("Integer", "float", 16_777_217, 16_777_216.0),
        ("Long", "float", 16_777_219, 16_777_220.0),
        # Just beyond a midpoint. Rounding to double first gives the wrong float.
        ("Long", "float", 2**62 + 2**38 + 1, float(2**62 + 2**39)),
        ("Long", "float", -(2**62 + 2**38 + 1), -float(2**62 + 2**39)),
        ("Character", "double", "a", 97.0),
    ],
)
@pytest.mark.parametrize("mapper", ["C::pick", "v -> C.pick(v)", "c::bound", "v -> c.bound(v)"])
def test_to_map_widens_before_invoking_a_declared_mapper(
    element: str, parameter: str, value: object, expected: float, mapper: str
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static {parameter} pick({parameter} n) {{ return n; }}
            {parameter} bound({parameter} n) {{ return n; }}
            static Map<?, ?> run(List<? extends {element}> xs, C c) {{
                return xs.stream().collect(
                        Collectors.<{element}, Integer, Object>toMap(k -> 1, {mapper}));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    cls = assert_module_executes(result.source)["C"]
    widened = cls.run([value], cls())[1]
    assert widened == expected
    assert isinstance(widened, float)
    with pytest.raises(AttributeError):
        cls.run([None], cls())


def test_to_map_long_to_double_rounds_before_comparison() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static boolean pick(double n) { return n == 9007199254740992d; }
            static Map<Long, Boolean> run(List<Long> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, v -> C.pick(v)));
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([2**53 + 1, 2**53 + 2]) == {2**53 + 1: True, 2**53 + 2: False}


@pytest.mark.parametrize("call", ["C.pick(v)", "pick(v)", "c.bound(v)", "C.pick(v + 0L)"])
def test_to_map_does_not_skip_widening_inside_a_larger_expression(call: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static boolean pick(double n) {{ return n == 9007199254740992d; }}
            boolean bound(float n) {{ return n == 9007199254740992d; }}
            static Map<Long, Boolean> run(List<Long> xs, C c) {{
                return xs.stream().collect(Collectors.toMap(k -> k, v -> !{call}));
            }}
        }}
        """,
    )
    cls = assert_module_executes(result.source)["C"]
    with pytest.raises(NotImplementedError, match="toMap"):
        cls.run([2**53 + 1], cls())
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize(
    ("parameter", "literal", "value"),
    [
        ("float", "16777217", 16_777_217),
        ("float", "16777217f", 16_777_217),
        ("float", "16777217.0F", 16_777_217),
        ("double", "9007199254740993D", 9_007_199_254_740_993),
        ("float", "-16777217L", -16_777_217),
        ("float", "16777216 + 1", 16_777_217),
        ("double", "9007199254740993L", 9_007_199_254_740_993),
        ("double", "9007199254740992L + 1L", 9_007_199_254_740_993),
    ],
)
@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("n == LIMIT", True),
        ("LIMIT != n", False),
        ("n < LIMIT", False),
        ("n > LIMIT", False),
        ("LIMIT <= n", True),
        ("LIMIT >= n", True),
    ],
)
def test_to_map_promotes_both_operands_inside_declared_mapper(
    parameter: str, literal: str, value: int, expression: str, expected: bool
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static boolean pick({parameter} n) {{ return {expression.replace("LIMIT", literal)}; }}
            static Map<Long, Boolean> run(List<Long> xs) {{
                return xs.stream().collect(Collectors.<Long, Long, Boolean>toMap(k -> k, C::pick));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([value])[value] is expected


@pytest.mark.parametrize(
    ("primitive", "boxed", "number"),
    [("float", "Integer", 16_777_217), ("double", "Long", 9_007_199_254_740_993)],
)
def test_to_map_comparison_unboxes_the_integral_operand(
    primitive: str, boxed: str, number: int
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<{boxed}, Boolean> run(List<{boxed}> xs, {primitive} n) {{
                return xs.stream().collect(Collectors.toMap(k -> k, v -> n == v));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([number], float(number - 1)) == {number: True}
    with pytest.raises(AttributeError):
        run([None], 0.0)


@pytest.mark.parametrize(
    ("primitive", "literal", "same", "different"),
    [
        ("float", "0xffffffff", -1, 4_294_967_296),
        ("float", "0xFFFF_FFFFL", 4_294_967_295, -1),
        ("float", "0xffff_ffff_ffff_ffffL", -1, 0),
        ("float", "0x8000_0000", -2_147_483_648, 2_147_483_648),
        ("float", "-0x8000_0000", -2_147_483_648, 2_147_483_648),
        ("double", "-0x8000000000000000L", -(2**63), 2**63 - 1),
        ("float", "037777777777", -1, 4_294_967_296),
        ("double", "0b11111111111111111111111111111111", -1, 4_294_967_295),
        ("double", "0xffff_ffff_ffff_ffffL", -1, 0),
        ("float", "0xffffffff + 0L", -1, 4_294_967_296),
    ],
)
def test_to_map_promotes_nondecimal_literals_at_their_signed_java_width(
    primitive: str, literal: str, same: int, different: int
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static boolean pick({primitive} n) {{ return n == {literal}; }}
            static Map<Long, Boolean> run(List<Long> xs) {{
                return xs.stream().collect(Collectors.<Long, Long, Boolean>toMap(k -> k, C::pick));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([different, same]) == {different: False, same: True}


def test_to_map_character_references_use_unsigned_utf16_units() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(List<Character> xs) {
                return xs.stream().collect(Collectors.toMap(Math::abs, Math::incrementExact));
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    assert run(["\x00", "\ud800", "\udfff", "\uffff"]) == {
        0: 1,
        0xD800: 0xD801,
        0xDFFF: 0xE000,
        0xFFFF: 0x10000,
    }
    assert not result.diagnostics.unhandled


def test_to_map_switch_helper_can_read_the_current_element() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<String, Integer> run(List<String> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, v -> switch (v) {
                    case String s when !s.isEmpty() -> v.length();
                    default -> 0;
                }));
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    assert run(["abc", "", "😀"]) == {"abc": 3, "": 0, "😀": 2}
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize("owner", ["String", "java.lang.String"])
def test_to_map_string_references_use_java_lengths(owner: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, String> run(List<String> values) {
                return values.stream()
                    .collect(Collectors.toMap(OWNER::length, OWNER::toUpperCase));
            }
        }
        """.replace("OWNER", owner),
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run(["a", "😀"]) == {1: "A", 2: "😀"}


@pytest.mark.parametrize("local", ["", "int item = 1;"])
@pytest.mark.parametrize("hints", [True, False])
def test_nested_map_captures_outer_stream_element(local: str, hints: bool) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.emit_type_hints = hints
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Map<Integer, Integer>> run(List<Integer> xs, List<Integer> ys) {
                LOCAL
                return xs.stream().map(x -> ys.stream()
                        .filter(y -> y > x)
                        .collect(Collectors.toMap(k -> k, v -> x))).toList();
            }
        }
        """.replace("LOCAL", local),
        cfg,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([-1, 1], [1, 2]) == [{1: -1, 2: -1}, {2: 1}]


def test_to_map_source_value_is_not_a_capture_of_the_collector() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Map<Integer, Integer>> run(List<Integer> ids, List<List<Integer>> groups) {
                return ids.stream().map(i -> groups.get(i)).map(row -> row.stream()
                        .filter(x -> x > 0)
                        .collect(Collectors.toMap(k -> k, v -> v))).toList();
            }
        }
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([1, 0], [[0, 2], [3, -1]]) == [{3: 3}, {2: 2}]
    assert not result.diagnostics.unhandled


def test_nested_to_map_unknown_mapped_capture_width_is_a_gap() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Map<Integer, Integer>> run(List<Integer> xs, List<Integer> ys) {
                return xs.stream().map(x -> x + 0).map(t -> ys.stream()
                        .collect(Collectors.toMap(k -> k, v -> t + 1))).toList();
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    # With a Java Integer the result would be [{1: -2147483648}].
    with pytest.raises(NotImplementedError, match="toMap"):
        run([2147483647], [1])
    assert any("capture" in d.reason for d in result.diagnostics.unhandled)


def test_nested_map_preserves_outer_integer_width() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Map<Integer, Integer>> run(List<? extends Integer> xs, List<Integer> ys) {
                return xs.stream().map(x -> ys.stream()
                        .collect(Collectors.toMap(k -> k, v -> x + v))).toList();
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([2147483647], [1, 2]) == [{1: -2147483648, 2: -2147483647}]


def test_to_map_bounded_integers_preserve_overflow_in_both_mappers() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(List<? extends Integer> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k + 1, v -> v * 10));
            }
        }
        """,
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([2147483647]) == {-2147483648: -10}
    assert not result.diagnostics.unhandled


def test_to_map_string_reference_rejects_a_null_receiver() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Boolean, String> run(List<String> xs) {
                return xs.stream().collect(Collectors.toMap(String::isEmpty, String::valueOf));
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run(["", "😀"]) == {True: "", False: "😀"}
    with pytest.raises(AttributeError):
        run([None])


@pytest.mark.parametrize("mapper", ["String::valueOf", "v -> String.valueOf(v)"])
def test_to_map_boolean_string_values(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Boolean, String> run(List<Boolean> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, MAPPER));
            }
        }
        """.replace("MAPPER", mapper),
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([True, False, None]) == {True: "true", False: "false", None: "null"}
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    ("owner", "mapper"),
    [
        ("Function", "Function.identity()"),
        ("Math", "v -> Math.abs(v) + 1"),
        ("Math", "Math::abs"),
        ("Math", "v -> Math.abs(v)"),
        ("Integer", "Integer::valueOf"),
        ("Long", "Long::valueOf"),
        ("String", "String::valueOf"),
        ("String", "v -> String.valueOf(v)"),
        ("Objects", "Objects::nonNull"),
    ],
)
@pytest.mark.parametrize("mapping", [None, "", "from types import SimpleNamespace as Mapper"])
def test_to_map_imported_mapper_is_not_a_jdk_reference(
    owner: str, mapper: str, mapping: str | None
) -> None:
    cfg = CFG.model_copy(deep=True)
    if mapping is not None:
        cfg.import_map[f"my.app.{owner}"] = mapping
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;
        import my.app.{owner};

        class C {{
            static Object run(List<java.lang.Integer> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """,
        cfg,
    )
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)
    with pytest.raises(NotImplementedError):
        assert_module_executes(result.source)["C"].run([-2])


@pytest.mark.parametrize(
    ("owner", "method"),
    [
        ("Math", "abs"),
        ("Integer", "valueOf"),
        ("Long", "hashCode"),
        ("String", "valueOf"),
        ("Objects", "nonNull"),
        ("Character", "valueOf"),
        ("Double", "parseDouble"),
        ("Arrays", "asList"),
        ("Optional", "of"),
    ],
)
def test_to_map_declared_jdk_names_in_composed_calls(owner: str, method: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        import java.util.stream.Collectors;

        class C {{
            static class {owner} {{
                static int {method}(int v) {{ return 100; }}
            }}

            static Object run(List<java.lang.Integer> xs) {{
                return xs.stream().collect(
                        Collectors.toMap(k -> k, v -> {owner}.{method}(v) == 100));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)
    with pytest.raises(NotImplementedError, match="toMap"):
        run([-2])


@pytest.mark.parametrize(
    ("mapper", "expected"),
    [
        ("Math::abs", 100),
        ("v -> Math.abs(v)", 100),
        ("v -> Math.abs(v) + 1", None),
        ("v -> C.Math.abs(v) + 1", None),
        ("v -> Math.abs(v + 1)", None),
        ("java.lang.Math::abs", 2),
        ("v -> java.lang.Math.abs(v) + 1", 3),
    ],
)
def test_to_map_project_math_keeps_direct_and_explicit_jdk_calls(
    mapper: str, expected: int | None
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        import java.util.stream.Collectors;

        class C {{
            static class Math {{ static int abs(int v) {{ return 100; }} }}

            static Object run(List<Integer> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    if expected is None:
        # The project call would give 101 for Math.abs(v) + 1. JDK Math would give 3.
        assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)
        with pytest.raises(NotImplementedError, match="toMap"):
            run([-2])
        return
    assert run([-2]) == {-2: expected}
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    ("declaration", "mapper"),
    [
        ("class Math { static int abs(int v) { return 100; } }", "v -> Math.abs(v) + 1"),
        (
            "class Base { static int abs(int v) { return 100; } } class Math extends Base {}",
            "v -> Math.abs(v)",
        ),
    ],
)
def test_to_map_project_math_top_level_is_not_the_implicit_jdk_class(
    declaration: str, mapper: str
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        import java.util.stream.Collectors;

        {declaration}
        class C {{
            static Object run(List<Integer> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    with pytest.raises(NotImplementedError, match="toMap"):
        run([-2])
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize("mapper", ["Math::abs", "v -> Math.abs(v)", "v -> Math.abs(v) + 1"])
def test_to_map_method_local_class_is_not_the_jdk_owner(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        import java.util.stream.Collectors;

        class Quantity {{ static int abs(int v) {{ return 100; }} }}
        class C {{
            static Object run(List<Integer> xs) {{
                class Math extends Quantity {{}}
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    with pytest.raises(NotImplementedError, match="toMap"):
        run([-2])
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize("mapper", ["Math::abs", "v -> Math.abs(v)", "v -> Math.abs(v) + 1"])
def test_to_map_bound_math_preserves_its_declared_receiver(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;
        import java.util.stream.Collectors;

        class C {{
            static class Calculator {{ int abs(int v) {{ return 100; }} }}

            static Object run(List<Integer> xs, Calculator Math) {{
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """
    )
    subject = assert_module_executes(result.source)["C"]
    if mapper.endswith("+ 1"):
        assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)
        with pytest.raises(NotImplementedError, match="toMap"):
            subject.run([-2], subject.Calculator())
        return
    assert subject.run([-2], subject.Calculator()) == {-2: 100}
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize("mapper", ["java.lang.Math::abs", "v -> java.lang.Math.abs(v)"])
def test_to_map_explicit_jdk_owner_wins_over_an_unrelated_import(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;
        import my.app.Math;

        class C {{
            static Object run(List<Integer> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    assert assert_module_executes(result.source)["C"].run([-2]) == {-2: 2}


@pytest.mark.parametrize(
    "mapper", ["String::valueOf", "v -> String.valueOf(v)", "v -> String.valueOf(v).length()"]
)
@pytest.mark.parametrize("source", ["xs", "rows(xs)"])
def test_to_map_collection_value_of_requires_review(mapper: str, source: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static List<List<String>> rows(List<List<String>> xs) {{ return xs; }}

            static Map<Integer, ?> run(List<List<String>> xs) {{
                return {source}.stream().collect(Collectors.toMap(k -> 1, {mapper}));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    # Java renders the list as "[a, b]". Joining the characters would silently return "ab".
    with pytest.raises(NotImplementedError, match="toMap"):
        run([["a", "b"]])
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize("mapper", ["String::valueOf", "v -> String.valueOf(v)"])
@pytest.mark.parametrize("error", [AttributeError, LookupError])
@pytest.mark.parametrize("element", ["char[]", "? extends char[]"])
def test_to_map_char_array_overload_rejects_null(
    mapper: str, error: type[Exception], element: str
) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map["java.lang.NullPointerException"] = error.__name__
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<Integer, String> run(List<{element}> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> 1, {mapper}));
            }}
            static Object identity(List<{element}> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> k, {mapper}));
            }}
        }}
        """,
        cfg,
    )
    assert not result.diagnostics.unhandled
    cls = assert_module_executes(result.source)["C"]
    assert cls.run([["a", "b"]]) == {1: "ab"}
    assert cls.run([[]]) == {1: ""}
    with pytest.raises(error):
        cls.identity([None])
    with pytest.raises(error):
        cls.run([[], None])


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        ("collect(Collectors.toMap(k -> 1, (Object v) -> String.valueOf(v)))", {1: "null"}),
        (
            "collect(Collectors.toMap(k -> 1, "
            "(final java.lang.Object v) -> String.valueOf(v).length()))",
            {1: 4},
        ),
        ("collect(Collectors.toMap((Object k) -> String.valueOf(k), v -> 9))", {"null": 9}),
        ("map((Object v) -> String.valueOf(v)).collect(Collectors.toList())", ["null"]),
    ],
)
def test_stream_explicit_object_parameter_chooses_object_value_of(
    pipeline: str, expected: object
) -> None:
    from j2py.validate.checks import validate_source

    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Object run(List<char[]> xs) {{
                return xs.stream().{pipeline};
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([None]) == expected
    # A non-null array passed as Object renders as [C@... with a JVM identity hash.
    with pytest.raises(NotImplementedError):
        run([["o", "k"]])
    assert any("array identity" in gap.reason for gap in result.diagnostics.unhandled)
    validation = validate_source(result.source)
    assert validation.ok, validation.ruff_errors + validation.mypy_errors


@pytest.mark.parametrize("parameter", ["v", "(var v)", "(char[] v)", "(char v[])"])
def test_stream_char_array_parameter_keeps_array_overload(parameter: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Map<Integer, String> run(List<char[]> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> 1,
                        {parameter} -> String.valueOf(v)));
            }}
            static List<String> mapped(List<char[]> xs) {{
                return xs.stream().map({parameter} -> String.valueOf(v))
                        .collect(Collectors.toList());
            }}
        }}
        """
    )
    cls = assert_module_executes(result.source)["C"]
    assert cls.run([["o", "k"]]) == {1: "ok"}
    assert cls.mapped([["o", "k"]]) == ["ok"]
    with pytest.raises(AttributeError):
        cls.run([None])
    with pytest.raises(AttributeError):
        cls.mapped([None])
    assert not result.diagnostics.unhandled


@pytest.mark.parametrize(
    ("parameter", "expected"),
    [("(Object v)", "object"), ("(Integer v)", "integer"), ("(var v)", "integer")],
)
def test_to_map_explicit_parameter_selects_declared_overload(parameter: str, expected: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static String pick(Object x) {{ return "object"; }}
            static String pick(Integer x) {{ return "integer"; }}
            static String pick(Long x) {{ return "long"; }}

            static Map<Integer, String> run(List<Integer> xs) {{
                return xs.stream().collect(Collectors.toMap(k -> 1,
                        {parameter} -> C.pick(v)));
            }}
        }}
        """
    )
    run = assert_module_executes(result.source)["C"].run
    assert run([1]) == {1: expected}
    assert run([None]) == {1: expected}
    assert not any("mapper" in gap.reason for gap in result.diagnostics.unhandled)


@pytest.mark.parametrize("explicit_import", ["", "import java.util.function.Function;"])
def test_to_map_does_not_erase_a_shadowed_identity_factory(explicit_import: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;
        IMPORT

        class C {
            static class Function {
                static java.util.function.Function<Integer, Integer> identity() {
                    return x -> x * 10;
                }
            }

            static Map<Integer, Integer> run(List<Integer> xs) {
                return xs.stream().collect(Collectors.toMap(k -> k, Function.identity()));
            }
        }
        """.replace("IMPORT", explicit_import),
    )
    with pytest.raises(NotImplementedError):
        assert_module_executes(result.source)["C"].run([2])
    assert any("value mapper" in d.reason for d in result.diagnostics.unhandled)


def test_to_map_record_references_read_fields_and_static_references_call_methods() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            record Row(int rowId, String name) {}

            static class Labels {
                static String label(Row row) { return "label"; }
            }

            static Map<Integer, String> run(List<Row> rows) {
                return rows.stream().collect(Collectors.toMap(Row::rowId, Row::name));
            }

            static Map<Integer, String> components(List<Row> rows) {
                return rows.stream().collect(Collectors.toMap(k -> k.rowId() + 1, v -> v.name()));
            }

            static Map<Integer, String> labels(List<Row> rows) {
                return rows.stream().collect(Collectors.toMap(Row::rowId, Labels::label));
            }
        }
        """,
    )
    assert not result.diagnostics.unhandled
    cls = assert_module_executes(result.source)["C"]
    rows = [cls.Row(1, "first"), cls.Row(3, "last")]
    assert cls.run(rows) == {1: "first", 3: "last"}
    assert cls.labels(rows) == {1: "label", 3: "label"}
    assert cls.components(rows) == {2: "first", 4: "last"}


@pytest.mark.parametrize("mapper", ["Row::id", "r -> r.id()"])
def test_to_map_custom_record_accessor_is_a_gap(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            record Row(int id) {
                public int id() { return id + 1; }
            }

            static Object run(List<Row> rows) {
                return rows.stream().collect(Collectors.toMap(MAPPER, v -> v));
            }
        }
        """.replace("MAPPER", mapper),
    )
    assert result.diagnostics.unhandled
    assert_valid_python(result.source)


def test_to_map_value_type_survives_a_nullable_branch() -> None:
    from j2py.validate.checks import validate_source

    source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(List<Integer> xs) {
                return xs.stream().filter(x -> x > 0)
                    .collect(Collectors.toMap(k -> 0, v -> v == 2 ? null : v));
            }
        }
        """,
    )
    assert coverage == 1.0
    run = assert_module_executes(source)["C"].run
    assert run([-1, 1]) == {0: 1}
    with pytest.raises(AttributeError):
        run([1, 2])
    validation = validate_source(source)
    assert validation.ok, validation.ruff_errors + validation.mypy_errors


def test_to_map_honors_exception_mappings_and_allows_a_null_key() -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map["java.lang.NullPointerException"] = "TypeError"
    cfg.exception_map["IllegalStateException"] = "ValueError"
    source, coverage = translate_source(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(List<Integer> keys) {
                return keys.stream().collect(Collectors.toMap(k -> k == 0 ? null : k, v -> v));
            }
        }
        """,
        cfg,
    )
    assert coverage == 1.0
    run = assert_module_executes(source)["C"].run
    assert run([0, 1]) == {None: 0, 1: 1}
    with pytest.raises(ValueError):
        run([0, 0])
    with pytest.raises(TypeError):
        run([None])


@pytest.mark.parametrize("hints", [False, True])
@pytest.mark.parametrize("error", [AttributeError, ValueError])
def test_to_map_binds_each_receiver_before_iteration(hints: bool, error: type[Exception]) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.emit_type_hints = hints
    cfg.exception_map["java.lang.NullPointerException"] = error.__name__
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(List<Integer> rows, Mapper f, Mapper g) {
                return rows.stream().filter(x -> x > 0)
                    .collect(Collectors.toMap(f::key, g::value));
            }
        }
        """,
        cfg,
    )
    run = assert_module_executes(result.source)["C"].run
    assert not result.diagnostics.unhandled
    events: list[str] = []

    class Mapper:
        @property
        def key(self):
            events.append("bind key")
            return lambda x: x

        @property
        def value(self):
            events.append("bind value")
            return lambda x: x * 10

    class Rows(list):
        def __iter__(self):
            events.append("iterate")
            return super().__iter__()

    mapper = Mapper()
    with pytest.raises(error):
        run(Rows(), None, mapper)
    assert events == []
    with pytest.raises(error):
        run(Rows([-1]), mapper, None)
    assert events == ["bind key"]
    events.clear()
    assert run(Rows([-1, 2, 3]), mapper, mapper) == {2: 20, 3: 30}
    assert events == ["bind key", "bind value", "iterate"]


@pytest.mark.parametrize(
    ("element", "mapper", "expected"),
    [
        ("Integer", "Integer::valueOf", -1),
        ("? extends Integer", "java.lang.Integer::valueOf", -1),
        ("Short", "Integer::toString", "-1"),
        ("Integer", "Integer::toHexString", "ffffffff"),
        ("Integer", "Integer::toBinaryString", "1" * 32),
        ("Long", "java.lang.Long::valueOf", -1),
        ("Integer", "Long::valueOf", -1),
        ("Integer", "Long::hashCode", 0),
        ("Integer", "v -> Integer.valueOf(v)", -1),
    ],
)
def test_to_map_unboxes_numeric_jdk_arguments(element: str, mapper: str, expected: object) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map["java.lang.NullPointerException"] = "LookupError"
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<?, ?> run(List<ELEMENT> rows) {
                return rows.stream().collect(Collectors.toMap(k -> k, MAPPER));
            }
        }
        """.replace("ELEMENT", element).replace("MAPPER", mapper),
        cfg,
    )
    run = assert_module_executes(result.source)["C"].run
    assert not result.diagnostics.unhandled
    assert run([-1]) == {-1: expected}
    with pytest.raises(LookupError):
        run([None])


@pytest.mark.parametrize(
    "mapper",
    [
        "Integer::valueOf",
        "Long::valueOf",
        "Double::parseDouble",
        "v -> Integer.valueOf(v)",
        "v -> java.lang.Long.valueOf(v)",
        "v -> Integer.parseInt(v)",
        "v -> Double.parseDouble(v)",
    ],
)
def test_to_map_does_not_treat_string_parsing_as_unboxing(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<?, ?> run(List<String> rows) {
                return rows.stream().collect(Collectors.toMap(k -> k, MAPPER));
            }
        }
        """.replace("MAPPER", mapper),
    )
    with pytest.raises(NotImplementedError):
        assert_module_executes(result.source)["C"].run([" 1"])
    assert any("value mapper" in d.reason for d in result.diagnostics.unhandled)


@pytest.mark.parametrize(
    ("element", "mapper", "value", "expected"),
    [
        ("Character", "f::number", "a", 97),
        ("Character", "v -> f.number(v)", "a", 97),
        ("Character", "(Character v) -> (f.number((v)))", "a", 97),
        ("Integer", "v -> this.constant(v)", 2, 1),
        ("Character", "this::letter", "a", "a"),
        ("Integer", "this::constant", 2, 1),
        ("Integer", "this::choose", 2, "int"),
        ("Long", "f::choose", 2, "long"),
    ],
)
def test_to_map_uses_declared_bound_parameters(
    element: str, mapper: str, value: object, expected: object
) -> None:
    cfg = CFG.model_copy(deep=True)
    cfg.exception_map["java.lang.NullPointerException"] = "ValueError"
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            int number(int x) { return x; }
            char letter(char x) { return x; }
            int constant(int x) { return 1; }
            String choose(int x) { return "int"; }
            String choose(long x) { return "long"; }
            Integer boxed(Integer x) { return x; }

            Map<Object, Integer> run(List<ELEMENT> rows, C f) {
                return rows.stream().collect(
                    Collectors.<ELEMENT, Object, Integer>toMap(MAPPER, v -> 1));
            }

            Map<Integer, Integer> nullable(List<Integer> rows) {
                return rows.stream().collect(Collectors.toMap(this::boxed, v -> 1));
            }
        }
        """.replace("ELEMENT", element).replace("MAPPER", mapper),
        cfg,
    )
    assert not result.diagnostics.unhandled
    cls = assert_module_executes(result.source)["C"]
    assert cls().run([value], cls()) == {expected: 1}
    if "->" in mapper:
        # Lambdas evaluate the receiver when called, including no calls for empty input.
        assert cls().run([], None) == {}
    assert cls().nullable([None]) == {None: 1}
    with pytest.raises(ValueError):
        cls().run([None], cls())


def test_to_map_bound_string_method_requires_a_java_rule() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Character> run(List<Integer> rows, String text) {
                return rows.stream().collect(Collectors.toMap(k -> k, text::charAt));
            }
        }
        """,
    )
    assert any("value mapper" in d.reason for d in result.diagnostics.unhandled)
    with pytest.raises(NotImplementedError):
        assert_module_executes(result.source)["C"].run([0], "abc")


def test_to_map_checks_the_value_before_rejecting_a_duplicate_key() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(List<Integer> xs, Mapper f) {
                return xs.stream().collect(Collectors.toMap(f::key, f::value));
            }
        }
        """,
    )
    assert result.diagnostics.unhandled == []
    run = assert_module_executes(result.source)["C"].run
    calls: list[tuple[str, int]] = []

    class Mapper:
        def key(self, x: int) -> int:
            calls.append(("key", x))
            return x % 2

        def value(self, x: int) -> int | None:
            calls.append(("value", x))
            return None if x == 5 else x

    with pytest.raises(RuntimeError):  # IllegalStateException
        run([1, 3, 4], Mapper())
    assert calls == [("key", 1), ("value", 1), ("key", 3), ("value", 3)]
    with pytest.raises(AttributeError):  # NullPointerException, even on a duplicate key
        run([1, 5], Mapper())


def test_to_map_helper_keeps_captured_variables_and_stream_item_distinct() -> None:
    source, coverage = translate_source(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Map<Integer, Integer> run(
                    List<Integer> results, int source, int key, int value) {
                return results.stream().filter(i -> i > source)
                    .collect(Collectors.toMap(k -> k + key, v -> v * value));
            }
        }
        """,
    )
    assert coverage == 1.0
    run = assert_module_executes(source)["C"].run
    assert run([1, 2, 3], 1, 10, 4) == {12: 8, 13: 12}


@pytest.mark.parametrize(
    ("mappers", "role"),
    [
        ("keyFunction, v -> v", "key"),
        ("k -> k, v -> { return v * 10; }", "value"),
        ("k -> k, v -> a[0] = v", "value"),
        ("k -> k, getMapper()::apply", "value"),
        ("Unknown::encode, v -> v", "key"),
        ("custom.Mappers::encode, v -> v", "key"),
    ],
)
def test_to_map_unsupported_mapper_is_a_gap(mappers: str, role: str) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.function.Function;
        import java.util.stream.Collectors;

        class C {{
            static Object run(List<Integer> xs, Function<Integer, Integer> keyFunction, int[] a) {{
                return xs.stream().collect(Collectors.toMap({mappers}));
            }}
        }}
        """,
    )
    assert result.coverage < 1.0
    assert any(f"Collectors.toMap {role} mapper" in d.reason for d in result.diagnostics.unhandled)
    assert "_j2py_to_map_" not in result.source
    assert_valid_python(result.source)


@pytest.mark.parametrize(
    "mapper", ["String::new", "String::hashCode", "String::toString", "String::trim"]
)
def test_to_map_unsupported_string_reference_is_a_gap(mapper: str) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Object run(List<String> xs) {
                return xs.stream().collect(Collectors.toMap(s -> s, MAPPER));
            }
        }
        """.replace("MAPPER", mapper),
    )
    assert any("toMap value mapper" in gap.reason for gap in result.diagnostics.unhandled)
    assert_valid_python(result.source)


def test_to_map_helper_does_not_shadow_its_input() -> None:
    source, coverage = translate_source(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static Object run(List<Integer> _j2py_to_map_1) {
                return _j2py_to_map_1.stream().collect(Collectors.toMap(k -> k, v -> v));
            }
        }
        """,
    )
    assert coverage == 1.0
    assert assert_module_executes(source)["C"].run([2]) == {2: 2}


def test_to_map_with_merge_function_falls_back() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            public Map<String, Integer> toMap(List<Item> items) {
                return items.stream()
                        .collect(Collectors.toMap(Item::getKey, Item::getValue, (a, b) -> b));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "Collectors.toMap with merge/supplier arguments requires manual translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_stream_flatmap_list_stream_to_list_rewrite() -> None:
    """flatMap(List::stream) rewrites to nested comprehension instead of flat_map chain."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> flat(List<List<String>> nested) {
                return nested.stream()
                        .flatMap(List::stream)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "flat_map" not in python_source
    assert ".stream()" not in python_source
    assert "for nested in nested" in python_source
    assert "for nested_item in nested" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_flatmap_with_map_rewrite() -> None:
    """AdvancedStreams flatMapExample pattern: flatMap then map to upper case."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> nestedUpper(List<List<String>> nested) {
                return nested.stream()
                        .flatMap(List::stream)
                        .map(String::toUpperCase)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "to_upper_case()" in python_source
    assert ".flat_map(" not in python_source
    assert_valid_python(python_source)


def test_stream_flatmap_after_map_uses_mapped_iterable() -> None:
    """flatMap after map must flatten the mapped collection, not the outer item."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            static class Item {
                List<String> getTags() { return null; }
            }

            public List<String> tagNames(List<Item> items) {
                return items.stream()
                        .map(Item::getTags)
                        .flatMap(List::stream)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "for item in items" in python_source
    assert "for item_item in item.get_tags()" in python_source
    assert "for item_item in item]" not in python_source
    assert_valid_python(python_source)


def test_stream_flatmap_bound_instance_ref_falls_back() -> None:
    """Bound instance refs like myList::stream are not rewritten as Type::stream."""
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> flat(List<List<String>> nested, List<String> myList) {
                return nested.stream()
                        .flatMap(myList::stream)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    reasons = [u.reason for u in result.diagnostics.unhandled]
    assert any("unsupported stream intermediate: flatMap" in r for r in reasons)
    assert_valid_python(result.source)


def test_stream_flatmap_lambda_stream_rewrite() -> None:
    """flatMap(list -> list.stream()) rewrites to a nested comprehension."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> flat(List<List<String>> nested) {
                return nested.stream()
                        .flatMap(list -> list.stream())
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "for nested in nested" in python_source
    assert "for nested_item in nested" in python_source
    assert "unsupported stream intermediate: flatMap" not in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_stream_flatmap_lambda_iterable_getter_to_set_rewrite() -> None:
    """flatMap(item -> item.getTags().stream()) flattens the returned iterable."""
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.Set;
        import java.util.stream.Collectors;

        public class Streams {
            static class Item {
                List<String> getTags() { return null; }
            }

            public Set<String> tags(List<Item> items) {
                return items.stream()
                        .flatMap(item -> item.getTags().stream())
                        .collect(Collectors.toSet());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "return {item_item for item in items for item_item in item.get_tags()}" in (
        python_source
    )
    assert ".stream()" not in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_to_list_collector_with_unexpected_arg_records_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> bad(List<String> items) {
                return items.stream()
                        .collect(Collectors.toList("unexpected"));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "collector without arguments received unexpected arguments" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_grouping_by_with_too_many_args_records_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.HashMap;
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            record Item(String category) {}

            public Map<String, List<Item>> byCategory(List<Item> items) {
                return items.stream()
                        .collect(Collectors.groupingBy(
                                Item::category,
                                Collectors.toList(),
                                HashMap::new
                        ));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "Collectors.groupingBy with downstream collector requires manual translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert_valid_python(result.source)


def test_filter_after_sorted_records_order_preserving_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> names(List<String> items) {
                return items.stream()
                        .sorted()
                        .filter(s -> !s.isEmpty())
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "stream filter after sorted/distinct requires order-preserving translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "return [item for item in sorted(items)" not in result.source
    assert_valid_python(result.source)


def test_flatmap_after_sorted_records_order_preserving_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> flattened(List<List<String>> nested) {
                return nested.stream()
                        .sorted()
                        .flatMap(List::stream)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "stream flatMap after sorted/distinct requires order-preserving translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "for nested_item in sorted(nested)" not in result.source
    assert_valid_python(result.source)


def test_sorted_comparator_after_map_records_mapped_value_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> sortedNames(List<Item> items) {
                return items.stream()
                        .map(Item::getName)
                        .sorted(String::compareTo)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "sorted comparator after map requires mapped-value translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "sorted([item.get_name() for item in items], key=" not in result.source
    assert_valid_python(result.source)


def test_unsupported_stream_intermediate_records_operation_name() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        public class Streams {
            public List<String> peeked(List<String> items) {
                return items.stream()
                        .peek(System.out::println)
                        .collect(Collectors.toList());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "unsupported stream intermediate: peek" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "return items.stream().peek(System.out.println).collect(collectors.to_list())" in (
        result.source
    )
    assert_valid_python(result.source)


def test_collector_helper_after_sorted_records_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            record Item(String category) {}

            public Map<String, List<Item>> sortedGroups(List<Item> items) {
                return items.stream()
                        .sorted((first, second) -> 0)
                        .collect(Collectors.groupingBy(Item::category));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "collector helper with sorted/distinct requires order-preserving translation" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "_j2py_groupby_" not in result.source
    assert_valid_python(result.source)


def test_grouping_by_after_map_records_mapped_value_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.function.Function;
        import java.util.stream.Collectors;

        public class Streams {
            public Map<String, List<String>> groupedNames(List<Item> items) {
                return items.stream()
                        .map(Item::getName)
                        .collect(Collectors.groupingBy(Function.identity()));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "Collectors.groupingBy after map requires mapped-value helper" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "_j2py_groupby_" not in result.source
    assert_valid_python(result.source)


def test_to_map_after_map_records_mapped_value_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.function.Function;
        import java.util.stream.Collectors;

        public class Streams {
            public Map<String, String> byName(List<Item> items) {
                return items.stream()
                        .map(Item::getName)
                        .collect(Collectors.toMap(Function.identity(), Function.identity()));
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "Collectors.toMap after map requires mapped-value helper" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "_j2py_to_map_" not in result.source
    assert_valid_python(result.source)


def test_sorted_before_to_set_records_order_discarding_diagnostic() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.Set;
        import java.util.stream.Collectors;

        public class Streams {
            public Set<String> sortedSet(List<String> items) {
                return items.stream()
                        .sorted()
                        .collect(Collectors.toSet());
            }
        }
        """,
    )

    assert result.coverage < 1.0
    assert any(
        "sorted before Collectors.toSet requires order-discarding review" in item.reason
        for item in result.diagnostics.unhandled
    )
    assert "return {item for item in sorted(items)}" not in result.source
    assert_valid_python(result.source)


def test_joining_without_delimiter_uses_empty_separator() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.stream.Collectors;

        public class Streams {
            public String joined(List<String> parts) {
                return parts.stream()
                        .filter(s -> !s.isEmpty())
                        .collect(Collectors.joining());
            }
        }
        """,
    )

    assert coverage == 1.0
    assert 'return "".join(' in python_source
    assert "for part in parts" in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


def test_helper_collectors_record_diagnostic_when_local_scope_is_unavailable() -> None:
    from j2py.parse.java_ast import parse_source
    from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
    from j2py.translate.stream import _translate_stream_pipeline

    parsed = parse_source(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            record Item(String category) {}

            public Map<String, List<Item>> byCategory(List<Item> items) {
                return items.stream()
                        .collect(Collectors.groupingBy(Item::category));
            }

            public Map<String, Item> byCategoryMap(List<Item> items) {
                return items.stream()
                        .collect(Collectors.toMap(Item::category, i -> i));
            }
        }
        """,
    )
    stream_nodes = [
        node
        for node in parsed.root.find_all("method_invocation")
        if ".stream()" in node.text and ".collect(" in node.text
    ]
    assert len(stream_nodes) == 2

    reasons: list[str] = []
    for node in stream_nodes:
        diagnostics = TranslationDiagnostics()
        ctx = TranslationContext(cfg=CFG, diagnostics=diagnostics)
        assert _translate_stream_pipeline(node, ctx) is None
        reasons.extend(item.reason for item in diagnostics.unhandled)

    assert "Collectors.groupingBy requires local helper scope" in reasons
    assert "Collectors.toMap requires local helper scope" in reasons


def test_stream_helper_names_are_stable_with_multiple_collectors() -> None:
    python_source, coverage = translate_source(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;

        public class Streams {
            record Item(String category) {}

            public Map<String, List<Item>> grouped(List<Item> items) {
                return items.stream()
                        .collect(Collectors.groupingBy(Item::category));
            }

            public Map<String, Item> mapped(List<Item> items) {
                return items.stream()
                        .collect(Collectors.toMap(Item::category, i -> i));
            }
        }
        """,
    )

    assert coverage == 1.0
    assert "def _j2py_groupby_1(source):" in python_source
    assert "return _j2py_groupby_1(items)" in python_source
    assert "def _j2py_to_map_1(source: Iterable[Streams.Item])" in python_source
    assert "return _j2py_to_map_1(items)" in python_source
    assert "_j2py_groupby_2" not in python_source
    assert "_j2py_to_map_2" not in python_source
    streams = assert_module_executes(python_source)["Streams"]
    example = streams.Item("x")
    assert streams().mapped([example]) == {"x": example}


def test_stream_item_name_falls_back_for_non_identifier_source() -> None:
    from j2py.translate.diagnostics import TranslationContext, TranslationDiagnostics
    from j2py.translate.stream import _stream_item_name

    ctx = TranslationContext(cfg=CFG, diagnostics=TranslationDiagnostics())

    assert _stream_item_name("x", ctx) == "item"
    assert _stream_item_name("123", ctx) == "item"


def _run_int_stream(pipeline: str, values: list[int | None]) -> tuple[object, list[int]]:
    """Translate one ``xs.stream()`` pipeline, execute it and return its result."""
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static List<Integer> run(List<Integer> xs, Mapper f, int mapped) {{
                return xs.stream(){pipeline};
            }}
        }}
        """,
    )
    assert result.diagnostics.unhandled == []
    assert_valid_python(result.source)
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    calls: list[int] = []

    class Mapper:
        def apply(self, value: int) -> int:
            calls.append(value)
            return value + 1

    output = namespace["C"].run(values, Mapper(), 100)
    return output, calls


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (".filter(x -> x == 1 || x == 2).filter(y -> y > 1)", [2]),
        (".filter(x -> x > 1).filter(y -> y == 2 || y == 1)", [2]),
        (".filter(x -> x == 1 || x == 2).filter(y -> y > 1 || y == 3).filter(z -> z < 3)", [2]),
        (".map(x -> x + 1).filter(y -> y == 2 || y == 3).filter(z -> z > 2)", [3]),
    ],
)
def test_stream_filters_preserve_disjunctions(filters: str, expected: list[int]) -> None:
    output, _ = _run_int_stream(f"{filters}.toList()", [1, 2, 3])
    assert output == expected


def test_stream_filters_short_circuit_in_encounter_order() -> None:
    output, calls = _run_int_stream(
        ".filter(x -> x == 1 || x == 2).filter(y -> f.apply(y) > 2).toList()", [1, 2, 3]
    )
    assert calls == [1, 2]
    assert output == [2]


@pytest.mark.parametrize(
    ("filters", "strict_result", "loose_result"),
    [
        (".filter(x -> strict ? x > 2 : x > 0)", [3, 4], [1, 2, 3, 4]),
        (".filter(x -> strict ? x > 2 : x > 0).filter(y -> y < 4)", [3], [1, 2, 3]),
        (".filter(y -> y < 4).filter(x -> strict ? x > 2 : x > 0)", [3], [1, 2, 3]),
    ],
)
def test_stream_filter_conditional(
    filters: str, strict_result: list[int], loose_result: list[int]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.List;

        class C {{
            static List<Integer> run(List<Integer> xs, boolean strict) {{
                return xs.stream(){filters}.toList();
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([0, 1, 2, 3, 4], True) == strict_result
    assert run([0, 1, 2, 3, 4], False) == loose_result


@pytest.mark.parametrize(
    ("collector", "expected"),
    [
        ("groupingBy(x -> x)", {2: [2]}),
        ("toMap(k -> k, v -> v)", {2: 2}),
        ("toSet()", {2}),
    ],
)
@pytest.mark.parametrize("first", ["x == 1 || x == 2", "x > 0 ? x < 3 : false"])
def test_stream_filters_before_collectors(first: str, collector: str, expected: object) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Object run(List<Integer> xs) {{
                return xs.stream().filter(x -> {first}).filter(y -> y > 1)
                    .collect(Collectors.{collector});
            }}
        }}
        """,
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([1, 2, 3]) == expected


@pytest.mark.parametrize(
    ("element", "maximum"),
    [
        ("Integer", 2**31 - 1),
        ("? extends Integer", 2**31 - 1),
        ("Long", 2**63 - 1),
        ("? extends Long", 2**63 - 1),
    ],
)
def test_stream_conditional_filter_preserves_integer_width(element: str, maximum: int) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.stream.Collectors;

        class C {
            static List<?> run(List<ELEMENT> xs, boolean strict) {
                return xs.stream().filter(x -> strict ? x + 1 < 0 : x == 0)
                        .filter(y -> y > 0).collect(Collectors.toList());
            }
        }
        """.replace("ELEMENT", element),
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([maximum], True) == [maximum]
    assert run([-2, 0, 1, maximum - 1, maximum], True) == [maximum]
    assert run([0, maximum], False) == []


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        (
            ".sorted((a, b) -> toHexString(a).length() - toHexString(b).length())"
            ".collect(Collectors.toList())",
            [16, 1],
        ),
        (
            ".collect(Collectors.toMap(k -> k, v -> toHexString(v + 0L)))",
            {16: "local", 1: "local"},
        ),
    ],
)
def test_local_string_factory_shadows_a_static_import_in_streams(
    pipeline: str, expected: object
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import static java.lang.Long.toHexString;
        import java.util.List;
        import java.util.stream.Collectors;
        class Factories {{
            static String toHexString(long x) {{ return "local"; }}
            static Object apply(List<Long> xs) {{ return xs.stream(){pipeline}; }}
        }}
        """
    )
    cls = assert_module_executes(result.source)["Factories"]
    assert cls.apply([16, 1]) == expected


def test_stream_text_conversion_does_not_call_an_integer_parameter() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;
        import java.util.Map;
        import java.util.stream.Collectors;
        class Factories {
            static Map<Integer,String> apply(List<Integer> xs, int _j2py_int_text) {
                return xs.stream().collect(Collectors.toMap(k -> k, Integer::toHexString));
            }
        }
        """
    )
    cls = assert_module_executes(result.source)["Factories"]
    assert cls.apply([-1], 0) == {-1: "ffffffff"}


def test_stream_filters_keep_simple_predicates_readable() -> None:
    source, coverage = translate_source(
        """
        import java.util.List;

        class C {
            static List<Integer> run(List<Integer> xs) {
                return xs.stream().filter(x -> x > 0).filter(y -> y < 3).toList();
            }

            static List<Integer> either(List<Integer> xs) {
                return xs.stream().filter(x -> x == 1 || x == 2).toList();
            }
        }
        """,
    )
    assert coverage == 1.0
    assert "if item > 0 and item < 3]" in source
    assert "if item == 1 or item == 2]" in source
    cls = assert_module_executes(source)["C"]
    assert cls.run([0, 1, 2, 3]) == [1, 2]
    assert cls.either([0, 1, 2, 3]) == [1, 2]


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        (".map(x -> x + 1).map(y -> y * 2)", [4, 6, 8]),
        (".map(x -> x + 1).map(y -> y * 2).map(z -> z - 1)", [3, 5, 7]),
        (".map(x -> x + 1).map(x -> x * 2).map(x -> x - 1)", [3, 5, 7]),
        (".map(x -> x + 1).filter(y -> y * 2 > 4)", [3, 4]),
        (".map(x -> x + 1).filter(y -> y > 2).map(z -> z * 2)", [6, 8]),
        (".filter(x -> x > 1).map(y -> y + 1).map(z -> z * 2)", [6, 8]),
        (".map(x -> x + 1).map(y -> y > 2 ? y : 0)", [0, 3, 4]),
        (".map(x -> x + 1).map(y -> y * mapped)", [200, 300, 400]),
        (".map(x -> x + 1).map(y -> y % 2).distinct()", [0, 1]),
        (".map(x -> x + 1).filter(y -> y > 2).sorted()", [3, 4]),
    ],
)
def test_stream_steps_after_map_use_the_mapped_value(pipeline: str, expected: list[int]) -> None:
    output, _calls = _run_int_stream(f"{pipeline}.collect(Collectors.toList())", [1, 2, 3])
    assert output == expected


@pytest.mark.parametrize(
    "pipeline",
    [
        ".map(x -> f.apply(x)).map(y -> y * y)",
        ".map(x -> f.apply(x)).filter(y -> y > 0)",
        ".map(x -> f.apply(x)).map(y -> 5)",
    ],
)
def test_stream_mapper_runs_once_per_element(pipeline: str) -> None:
    _output, calls = _run_int_stream(f"{pipeline}.collect(Collectors.toList())", [1, 2, 3])
    assert calls == [1, 2, 3]


@pytest.mark.parametrize(("element", "maximum"), [("Integer", 2**31 - 1), ("Long", 2**63 - 1)])
def test_stream_filter_preserves_arithmetic_width(element: str, maximum: int) -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.List;

        class C {
            static List<?> run(List<ELEMENT> xs) {
                return xs.stream().filter(x -> x + 1 < 0).toList();
            }
        }
        """.replace("ELEMENT", element),
    )
    assert not result.diagnostics.unhandled
    run = assert_module_executes(result.source)["C"].run
    assert run([maximum - 1, maximum]) == [maximum]


def test_stream_filter_runs_before_the_mapper_it_guards() -> None:
    output, calls = _run_int_stream(
        ".filter(x -> x != null).map(x -> f.apply(x)).map(y -> y * 2).collect(Collectors.toList())",
        [1, None, 3],
    )
    assert output == [4, 8]
    assert calls == [1, 3]


_NODE_SOURCE = """
    import java.util.*;
    import java.util.stream.Collectors;

    class C {{
        static List<Object> run(List<Node> nodes) {{
            return nodes.stream(){pipeline}.collect(Collectors.toList());
        }}
    }}
"""


class _Node:
    def __init__(
        self, name: str, parent: "_Node | None" = None, tags: tuple[str, ...] = ()
    ) -> None:
        self.name = name
        self.parent = parent
        self.tags = tags

    def get_name(self) -> str:
        return self.name

    def get_parent(self) -> "_Node | None":
        return self.parent

    def is_root(self) -> bool:
        return self.parent is None

    def get_tags(self) -> tuple[str, ...]:
        return self.tags


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        (".map(Node::getParent).map(Node::getName)", ["root", "mid"]),
        (".map(n -> n.getParent()).map(Node::getName)", ["root", "mid"]),
        (".map(Node::getParent).filter(Node::isRoot).map(Node::getName)", ["root"]),
        (".map(n -> n.getParent()).flatMap(p -> p.getTags().stream())", ["r", "m"]),
        (
            ".filter(n -> !n.isRoot()).map(n -> n.getParent()).flatMap(p -> p.getTags().stream())",
            ["r", "m"],
        ),
    ],
)
def test_stream_references_after_map_use_the_mapped_value(
    pipeline: str, expected: list[str]
) -> None:
    result = translate_source_with_diagnostics(_NODE_SOURCE.format(pipeline=pipeline))
    assert result.diagnostics.unhandled == []
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    root = _Node("root", tags=("r",))
    mid = _Node("mid", root, ("m",))
    nodes = [mid, _Node("leaf", mid)]
    if pipeline.startswith(".filter"):
        nodes.append(root)
    assert namespace["C"].run(nodes) == expected


def test_stream_filter_guards_a_following_flatmap() -> None:
    result = translate_source_with_diagnostics(
        _NODE_SOURCE.format(pipeline=".filter(n -> n != null).flatMap(n -> n.getTags().stream())"),
    )
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    assert namespace["C"].run([None, _Node("a", tags=("x",))]) == ["x"]


@pytest.mark.parametrize(
    ("steps", "reason"),
    [
        (
            ".map(x -> x + 1).filter(y -> y > 2).collect(Collectors.groupingBy(z -> z % 2))",
            "Collectors.groupingBy after map requires mapped-value helper",
        ),
        (
            ".map(x -> x + 1).filter(y -> y > 2).collect(Collectors.toMap(k -> k, v -> v))",
            "Collectors.toMap after map requires mapped-value helper",
        ),
        (
            ".flatMap(x -> x.parts().stream()).collect(Collectors.groupingBy(z -> z % 2))",
            "Collectors.groupingBy after flatMap requires flattened-value helper",
        ),
        (
            ".flatMap(x -> x.parts().stream()).collect(Collectors.toMap(k -> k, v -> v))",
            "Collectors.toMap after flatMap requires flattened-value helper",
        ),
        (
            ".map(x -> x + 1).filter(y -> y > 2).sorted((a, b) -> b - a)"
            ".collect(Collectors.toList())",
            "sorted comparator after map requires mapped-value translation",
        ),
    ],
)
def test_stream_helpers_do_not_lose_earlier_steps(steps: str, reason: str) -> None:
    """These helpers loop over the source only, so an earlier step must stay a gap."""
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Object run(List<Integer> xs) {{
                return xs.stream(){steps};
            }}
        }}
        """,
    )
    assert reason in [item.reason for item in result.diagnostics.unhandled]


def test_stream_mapped_value_keeps_the_java_parameter_name() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Integer> run(List<Integer> xs) {
                return xs.stream().map(x -> x + 1).map(total -> total * 2)
                    .collect(Collectors.toList());
            }
        }
        """,
    )
    assert "return [total * 2 for item in xs for total in [item + 1]]" in result.source


def test_stream_generated_name_does_not_hide_a_captured_value() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<String> run(List<Node> nodes, String mapped) {
                return nodes.stream().map(Node::getParent).map(Node::getName)
                    .filter(name -> name.equals(mapped)).collect(Collectors.toList());
            }
        }
        """,
    )
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    root = _Node("root")
    nodes = [_Node("mid", root), _Node("leaf", _Node("mid", root))]
    assert namespace["C"].run(nodes, "root") == ["root"]


def test_nested_stream_generated_name_does_not_hide_the_outer_value() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Object> run(List<Node> nodes, List<Node> others) {
                return nodes.stream().map(Node::getParent).filter(Node::isRoot)
                    .map(outer -> others.stream().map(Node::getParent).filter(Node::isRoot)
                        .filter(inner -> inner != outer).collect(Collectors.toList()))
                    .collect(Collectors.toList());
            }
        }
        """,
    )
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    first, second = _Node("first"), _Node("second")
    nodes = [_Node("a", first)]
    others = [_Node("b", first), _Node("c", second)]
    assert namespace["C"].run(nodes, others) == [[second]]


def test_stream_renamed_parameter_does_not_hide_a_captured_value() -> None:
    result = translate_source_with_diagnostics(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<Integer> run(List<Integer> xs, int item_2) {
                return xs.stream().map(x -> x + 1).filter(item -> item > item_2)
                    .collect(Collectors.toList());
            }
        }
        """,
    )
    namespace: dict[str, object] = {}
    exec(compile(result.source, "<translated>", "exec"), namespace)
    assert namespace["C"].run([1, 2, 3], 2) == [3, 4]


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        ("filter(self -> self > this.threshold)", [3, 4]),
        ("filter(math -> Math.sqrt(math) > threshold - 0.5)", [3, 4]),
        ("map(cast -> (Integer) cast)", [2, 3, 4]),
        (
            'filter(_j2py_string_value -> String.valueOf(_j2py_string_value).equals("3"))',
            [3],
        ),
    ],
)
def test_stream_parameter_does_not_hide_a_name_the_translation_adds(
    step: str, expected: list[int]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            int threshold = 2;
            List<Object> run(List<Integer> xs) {{
                return xs.stream().map(x -> x + 1).{step}.collect(Collectors.toList());
            }}
        }}
        """,
    )
    namespace = assert_module_executes(result.source)
    assert namespace["C"]().run([1, 2, 3]) == expected, result.source


@pytest.mark.parametrize(
    ("params", "pipeline", "args", "expected"),
    [
        pytest.param(
            "List<Node> nodes, String group_item",
            "nodes.stream().map(n -> n.getParent()).flatMap(group -> group.getTags().stream())"
            ".filter(tag -> !tag.equals(group_item))",
            ([_Node("a", _Node("p", tags=("x", "y")))], "x"),
            ["y"],
            id="flatmap-after-map",
        ),
        pytest.param(
            "List<Node> nodes, String node_item",
            "nodes.stream().flatMap(n -> n.getTags().stream())"
            ".filter(tag -> !tag.equals(node_item))",
            ([_Node("a", tags=("x", "y"))], "x"),
            ["y"],
            id="flatmap",
        ),
        pytest.param(
            "List<Integer> xs, int item",
            "xs.stream().filter(x -> x > item)",
            ([1, 2, 3], 2),
            [3],
            id="source-item",
        ),
        pytest.param(
            "List<Integer> xs, int Limit",
            "xs.stream().map(x -> x + 1).filter(limit -> limit > Limit)",
            ([1, 2, 3], 2),
            [3, 4],
            id="capitalised-parameter",
        ),
        pytest.param(
            "List<Integer> xs, List<Integer> ys",
            "xs.stream().map(x -> ys.stream().map(y -> x * 10 + y).collect(Collectors.toList()))",
            ([1, 2], [3, 4]),
            [[13, 14], [23, 24]],
            id="nested-stream",
        ),
    ],
)
def test_stream_loop_names_do_not_hide_values_in_scope(
    params: str, pipeline: str, args: tuple[object, ...], expected: list[object]
) -> None:
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static List<Object> run({params}) {{
                return {pipeline}.collect(Collectors.toList());
            }}
        }}
        """,
    )
    namespace = assert_module_executes(result.source)
    assert namespace["C"].run(*args) == expected, result.source


def test_stream_loop_names_ignore_member_names_and_lambda_parameters() -> None:
    python_source, _coverage = translate_source(
        """
        import java.util.*;
        import java.util.stream.Collectors;

        class C {
            static List<String> run(List<Row> labels) {
                return labels.stream().filter(label -> label.label().isEmpty())
                    .map(row -> row.label()).collect(Collectors.toList());
            }
        }
        """,
    )
    assert "for label in labels" in python_source


def test_stream_parameter_that_is_not_a_python_name_gets_a_generated_one() -> None:
    output, _calls = _run_int_stream(
        ".map(x -> x + 1).filter($value -> $value > 2).collect(Collectors.toList())", [1, 2, 3]
    )
    assert output == [3, 4]


@pytest.mark.parametrize(
    "step", ["map(b -> b.length)", "filter(b -> b != null)", "flatMap(b -> b.stream())"]
)
@pytest.mark.parametrize("mapper", ["Arrays.copyOf(x.data(), 4)", "x = x.next()"])
def test_stream_mapped_value_that_cannot_be_bound_is_a_gap(mapper: str, step: str) -> None:
    """Python has no assignment expression inside a loop's iterable."""
    result = translate_source_with_diagnostics(
        f"""
        import java.util.*;
        import java.util.stream.Collectors;

        class C {{
            static Object run(List<Node> xs) {{
                return xs.stream().map(x -> {mapper}).{step}.collect(Collectors.toList());
            }}
        }}
        """,
    )
    assert "mapped value with an assignment cannot be reused by a later stream step" in [
        item.reason for item in result.diagnostics.unhandled
    ]
