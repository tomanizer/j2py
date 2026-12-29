"""Tests for Java type → Python type translation."""

import pytest

from j2py.config.loader import ConfigLoader
from j2py.translate.annotation_types import split_top_level_annotation
from j2py.translate.rules.types import (
    element_type_from_container,
    element_type_from_java_container,
    is_api_get_receiver_type,
    is_indexed_predicate_get_receiver_java_type,
    is_indexed_predicate_get_receiver_type,
    is_list_like_java_type,
    is_map_like_type,
    is_var_type,
    java_element_type_from_java_container,
    return_type_from_function,
    static_factory_return_type,
    translate_type,
)

cfg = ConfigLoader().add_defaults().build()


@pytest.mark.parametrize(
    "java, expected",
    [
        ("int", "int"),
        ("boolean", "bool"),
        ("String", "str"),
        ("java.lang.String", "str"),
        ("void", "None"),
        ("double", "float"),
        ("long", "int"),
        ("Object", "object"),
        ("Class<?>", "type[Any]"),
        ("java.lang.Class<?>", "type[Any]"),
        ("Function<TypeName, @Nullable CodeBlock>", "Function[TypeName, CodeBlock]"),
        ("List<String>", "list[str]"),
        ("Map<String, Integer>", "dict[str, int]"),
        ("Optional<String>", "str | None"),
        ("int[]", "list[int]"),
        ("java.lang.String[]", "list[str]"),
        ("List<Map<String, Integer>>", "list[dict[str, int]]"),
        ("MultiValueMap<String, String>", "dict[str, str]"),
        ("Properties", "dict"),
        ("?", "Any"),
    ],
)
def test_translate_type(java: str, expected: str):
    assert translate_type(java, cfg) == expected


@pytest.mark.parametrize(
    ("text", "delimiter", "expected"),
    [
        (
            "str | Callable[[int | None], str] | None",
            "|",
            ["str", "Callable[[int | None], str]", "None"],
        ),
        (
            "K, Callable[[K], tuple[V, None]], dict[str, list[V]]",
            ",",
            ["K", "Callable[[K], tuple[V, None]]", "dict[str, list[V]]"],
        ),
        (
            "tuple[(str, int), Callable[[str, int], None]], T",
            ",",
            ["tuple[(str, int), Callable[[str, int], None]]", "T"],
        ),
        (
            "A] | B",
            "|",
            ["A]", "B"],
        ),
    ],
)
def test_split_top_level_annotation_respects_nested_type_groups(
    text: str,
    delimiter: str,
    expected: list[str],
) -> None:
    assert split_top_level_annotation(text, delimiter=delimiter) == expected


def test_split_top_level_annotation_rejects_multi_character_delimiter() -> None:
    with pytest.raises(ValueError, match="single character"):
        split_top_level_annotation("a | b", delimiter=" | ")


@pytest.mark.parametrize(
    ("java_type", "expected"),
    [
        ("var", True),
        ("  var  ", True),
        ("List<String>", False),
    ],
)
def test_is_var_type(java_type: str, expected: bool) -> None:
    assert is_var_type(java_type) is expected


@pytest.mark.parametrize(
    ("container", "expected"),
    [
        ("list[str]", "str"),
        ("list[dict[str, object]]", "dict[str, object]"),
        ("dict[str, int]", "str"),
        ("str", None),
    ],
)
def test_element_type_from_container(container: str, expected: str | None) -> None:
    assert element_type_from_container(container) == expected


@pytest.mark.parametrize(
    ("function_type", "expected"),
    [
        ("Function[str, int]", "int"),
        ("Callable[[str], int]", "int"),
        ("Callable[[set[K]], dict[K, V]]", "dict[K, V]"),
        ("Callable[[], tuple[str, list[int]]]", "tuple[str, list[int]]"),
        ("dict[str, int]", None),
    ],
)
def test_return_type_from_function_supports_function_and_callable(
    function_type: str,
    expected: str | None,
) -> None:
    assert return_type_from_function(function_type) == expected


def test_java_container_element_type_preserves_java_type_text() -> None:
    assert java_element_type_from_java_container("List<List<String>>") == "List<String>"
    assert java_element_type_from_java_container("List<? extends Integer>") == "Integer"
    assert java_element_type_from_java_container("List<? super Integer>") == "? super Integer"
    assert java_element_type_from_java_container("List<? extends\n @Nullable Long>") == "Long"
    assert java_element_type_from_java_container("List<List<? extends String>>") == (
        "List<? extends String>"
    )
    assert element_type_from_java_container("List<List<String>>", cfg) == "list[str]"


@pytest.mark.parametrize(
    ("py_type", "expected"),
    [
        ("dict[str, int]", True),
        ("MultiValueMap[str, str]", True),
        ("ListMultimap[str, str]", True),
        ("Multimap[str, str]", True),
        ("AnnotationAttributes", True),
        ("AnnotationAttributes | None", True),
        ("list[str]", False),
        ("object", False),
    ],
)
def test_is_map_like_type(py_type: str, expected: bool) -> None:
    assert is_map_like_type(py_type) is expected


@pytest.mark.parametrize(
    ("py_type", "expected"),
    [
        ("list[str]", True),
        ("ImmutableList[str]", True),
        ("ArrayList[str]", True),
        ("dict[str, int]", False),
    ],
)
def test_is_list_like_type(py_type: str, expected: bool) -> None:
    from j2py.translate.rules.types import is_list_like_type

    assert is_list_like_type(py_type) is expected


@pytest.mark.parametrize(
    ("java_type", "expected"),
    [
        ("List<String>", True),
        ("ImmutableList<String>", True),
        ("ArrayList<String>", True),
        ("java.util.LinkedList<String>", True),
        ("Vector<String>", True),
        ("Stack<String>", True),
        ("ArrayDeque<String>", False),
        ("ListMultimap<String, String>", False),
    ],
)
def test_is_list_like_java_type(java_type: str, expected: bool) -> None:
    assert is_list_like_java_type(java_type) is expected


@pytest.mark.parametrize(
    ("py_type", "expected"),
    [
        ("ByteBuffer", True),
        ("java.nio.ByteBuffer", True),
        ("AtomicLongArray", True),
        ("java.util.concurrent.atomic.AtomicReferenceArray[object]", True),
        ("CustomizerRegistry", True),
        ("MergedAnnotations", True),
        ("Field", True),
        ("BeanPropertyWriter", True),
        ("Calendar", True),
        ("java.lang.reflect.Field", True),
        ("ScheduledFuture", True),
        ("Future", True),
        ("ScheduledFuture | None", True),
        ("dict[str, int]", False),
        ("HashMap", False),
    ],
)
def test_is_api_get_receiver_type(py_type: str, expected: bool) -> None:
    assert is_api_get_receiver_type(py_type) is expected


@pytest.mark.parametrize(
    ("py_type", "expected"),
    [
        ("BitSet", True),
        ("java.util.BitSet", True),
        ("BitSet | None", True),
        ("BitSet|None", True),
        ("SparseBitSet", True),
        ("list[str]", False),
        ("dict[str, int]", False),
        ("ByteBuffer", False),
    ],
)
def test_is_indexed_predicate_get_receiver_type(py_type: str, expected: bool) -> None:
    assert is_indexed_predicate_get_receiver_type(py_type) is expected


@pytest.mark.parametrize(
    ("java_type", "expected"),
    [
        ("java.util.BitSet", True),
        ("BitSet", True),
        ("org.apache.commons.lang3.util.SparseBitSet", True),
        ("java.util.List<String>", False),
        ("Map<String, Object>", False),
    ],
)
def test_is_indexed_predicate_get_receiver_java_type(java_type: str, expected: bool) -> None:
    assert is_indexed_predicate_get_receiver_java_type(java_type) is expected


@pytest.mark.parametrize(
    ("receiver_name", "method_name", "expected"),
    [
        ("MergedAnnotations", "from", "MergedAnnotations"),
        ("org.springframework.core.annotation.MergedAnnotations", "from", "MergedAnnotations"),
        ("UnknownFactory", "from", None),
        ("MergedAnnotations", "of", None),
    ],
)
def test_static_factory_return_type(
    receiver_name: str,
    method_name: str,
    expected: str | None,
) -> None:
    assert static_factory_return_type(receiver_name, method_name) == expected
