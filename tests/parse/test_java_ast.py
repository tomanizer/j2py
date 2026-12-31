"""Tests for the Java AST parser wrapper."""

import hashlib
from pathlib import Path

from j2py.parse.java_ast import parse_source

FIXTURES = Path(__file__).parent.parent / "fixtures" / "java"


def test_parse_hello_world():
    source = (FIXTURES / "HelloWorld.java").read_bytes()
    result = parse_source(source)
    assert not result.has_errors
    assert result.root.type == "program"


def test_find_class_declaration():
    source = b"public class Foo { }"
    result = parse_source(source)
    classes = list(result.root.find_all("class_declaration"))
    assert len(classes) == 1
    assert classes[0].child_by_field("name").text == "Foo"


def test_location_is_one_based():
    source = b"public class Foo { }"
    result = parse_source(source)
    classes = list(result.root.find_all("class_declaration"))
    assert classes[0].location.line == 1


def test_malformed_source_sets_has_errors() -> None:
    result = parse_source(b"public class Broken { void foo( { }")

    assert result.has_errors
    assert result.errors


def test_nullable_varargs_type_use_annotation_parses_cleanly() -> None:
    """Guava parse failures: JSpecify type-use annotation before varargs ellipsis (#407)."""
    source = b"""class Platform {
  static String lenientFormat(String template, @Nullable Object @Nullable ... args) {
    return template;
  }
}"""
    result = parse_source(source)

    assert not result.has_errors
    assert result.source != source
    assert result.source_sha256 == hashlib.sha256(source).hexdigest()
    methods = list(result.root.find_all("method_declaration"))
    assert len(methods) == 1
    assert "@Nullable Object" in methods[0].text
    assert "... args" in methods[0].text


def test_missing_punctuation_is_a_parse_error_with_a_location() -> None:
    result = parse_source("class Broken {\n static int f() { return 1 } }")
    assert result.has_errors
    (error,) = result.errors
    assert error.node.is_missing and error.type == ";" and error.location.line == 2
