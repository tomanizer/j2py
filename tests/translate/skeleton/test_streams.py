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
    assert "if part" in python_source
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
    """Phase 3: basic toMap produces helper with dict accumulation."""
    python_source, coverage = translate_source(
        """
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

    assert "def _j2py_to_map_" in python_source
    assert "result = {}" in python_source
    assert "result[key] = " in python_source
    assert "__j2py_todo__" not in python_source
    assert_valid_python(python_source)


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
    assert "def _j2py_to_map_1(source):" in python_source
    assert "return _j2py_to_map_1(items)" in python_source
    assert "_j2py_groupby_2" not in python_source
    assert "_j2py_to_map_2" not in python_source
    assert_valid_python(python_source)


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
