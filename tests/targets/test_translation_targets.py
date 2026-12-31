"""Roadmap and graduated target tests for Java-to-Python translation features."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from j2py.analyze.symbols import extract_symbols
from j2py.config.loader import ConfigLoader
from j2py.parse.java_ast import parse_file
from j2py.translate.skeleton import translate_skeleton_with_diagnostics
from tests.conftest import (
    CORPUS_CONSTRUCT_FIXTURES,
    JAVA_FIXTURES,
    LLM_FIXTURES,
    PYTHON_FIXTURES,
    TARGET_FIXTURES,
)
from tests.equivalence.comparator import assert_equivalent
from tests.equivalence.harness import load_translated_module

CFG = ConfigLoader().add_defaults().build()


@dataclass(frozen=True)
class TranslationTarget:
    fixture: str
    tracking: str
    reason: str
    expected_fragments: tuple[str, ...] = ()
    forbidden_fragments: tuple[str, ...] = (
        "TODO(j2py): unsupported",
        "__j2py_todo__",
    )
    fixture_root: Path = field(default=TARGET_FIXTURES)
    # Reviewed static fixtures only. Each entry gives the Python method, arguments and Java result.
    calls: tuple[tuple[str, tuple[object, ...], object], ...] = ()
    raises: type[Exception] | None = None

    @property
    def path(self) -> Path:
        return self.fixture_root / self.fixture


# `FUTURE_TARGETS` is intentionally manual. When triage finds a concrete Java construct
# gap that will not be fixed immediately, the triaging agent/developer must add a strict
# xfail contract here before leaving the gap as backlog.
#
# Template:
# TranslationTarget(
#     fixture="ExampleGap.java",
#     fixture_root=TARGET_FIXTURES,
#     tracking="issue-123",
#     reason="Example construct is not fully supported",
#     expected_fragments=("expected_python_fragment()",),
# )
FUTURE_TARGETS: tuple[TranslationTarget, ...] = (
    TranslationTarget(
        fixture="NullableOverloadProbe.java",
        tracking="issue-912-character",
        raises=TypeError,
        reason="The typed Character call must reach the Java null check",
        expected_fragments=("def rejects_character(",),
        calls=(("rejects_character", ("a",), False), ("rejects_character", (None,), True)),
    ),
    TranslationTarget(
        fixture="NullableOverloadProbe.java",
        tracking="issue-912-string",
        raises=TypeError,
        reason="The typed String call must reach the Java null check",
        expected_fragments=("def rejects_string(",),
        calls=(("rejects_string", ("",), False), ("rejects_string", (None,), True)),
    ),
    TranslationTarget(
        fixture="BoxedFlagProbe.java",
        tracking="issue-914-unboxing",
        raises=AttributeError,
        reason="Unbox java.lang.Boolean before negation and preserve null",
        expected_fragments=("def negate(",),
        calls=(("negate", (None,), None), ("negate", (False,), True), ("negate", (True,), False)),
    ),
    TranslationTarget(
        fixture="BoxedFlagProbe.java",
        tracking="issue-914-constants",
        raises=NameError,
        reason="Resolve Boolean.FALSE and Boolean.TRUE in the boxed array",
        expected_fragments=("def flags(",),
        calls=(("flags", (), [False, True]),),
    ),
    TranslationTarget(
        fixture="JavadocEscapesProbe.java",
        tracking="issue-918",
        raises=AssertionError,
        reason="Keep regex escapes literal when emitting a Python docstring",
        expected_fragments=(r"The whitespace pattern [\\t\\n] uses two escapes.",),
    ),
)
GRADUATED_LLM_FIXTURES = ("MultiDimArray.java",)
GRADUATED_TARGET_FIXTURES = tuple(
    path.name
    for path in sorted(TARGET_FIXTURES.glob("*.java"))
    if path.name not in {target.fixture for target in FUTURE_TARGETS}
)
CORPUS_GRADUATED_FIXTURES = tuple(
    path.name
    for path in sorted(CORPUS_CONSTRUCT_FIXTURES.glob("*.java"))
    if path.name not in {target.fixture for target in FUTURE_TARGETS}
)


def test_target_java_fixtures_parse_without_errors() -> None:
    """Target fixtures must be valid Java even when their translation target is xfail."""
    for path in sorted(TARGET_FIXTURES.glob("*.java")):
        parsed = parse_file(path)
        assert not parsed.has_errors, path


@pytest.mark.parametrize(
    "fixture_name",
    GRADUATED_TARGET_FIXTURES,
)
def test_graduated_target_fixture_translates_cleanly(fixture_name: str) -> None:
    """Previously-targeted fixtures now translate deterministically and stay green."""
    parsed = parse_file(TARGET_FIXTURES / fixture_name)
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "TODO(j2py): unsupported" not in result.source
    assert "__j2py_todo__" not in result.source


@pytest.mark.parametrize(
    "fixture_name",
    GRADUATED_LLM_FIXTURES,
)
def test_graduated_llm_fixture_translates_cleanly(fixture_name: str) -> None:
    """Harvest fixtures promoted from future targets stay deterministic."""
    parsed = parse_file(LLM_FIXTURES / fixture_name)
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "TODO(j2py): unsupported" not in result.source
    assert "__j2py_todo__" not in result.source


def test_graduated_string_hash_and_exact_classes() -> None:
    parsed = parse_file(TARGET_FIXTURES / "VersionQualifierProbe.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    probe = load_translated_module(result.source, "_ValueProbe").VersionQualifierProbe
    assert probe.hash_of(None) == 0
    assert probe.hash_of("a") == 97
    assert probe.hash_of("😀") == 1772899
    assert probe.hash_of("\ud83d") == 55357
    assert probe.same_type("", "a") is True
    assert probe.same_type(None, "a") is False
    assert probe.same_type("a", None) is False


def test_corpus_construct_fixtures_parse_without_errors() -> None:
    """Corpus construct fixtures must be valid Java even when their translation is xfail."""
    for path in sorted(CORPUS_CONSTRUCT_FIXTURES.glob("*.java")):
        parsed = parse_file(path)
        assert not parsed.has_errors, path


def test_future_targets_empty_state_is_explicitly_documented() -> None:
    """An empty future-target lane must be intentional, not an accidental omission."""
    if not FUTURE_TARGETS:
        doc_path = Path(__file__).parents[2] / "docs" / "TRANSLATION_TARGETS.md"
        assert doc_path.exists()
        doc_content = doc_path.read_text(encoding="utf-8")
        assert (
            "intentional while no deferred concrete construct gap has been selected" in doc_content
        )
        assert "strict `TranslationTarget`" in doc_content


def test_graduated_snapshot_flag_is_boolean() -> None:
    parsed = parse_file(TARGET_FIXTURES / "VersionQualifierProbe.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    probe = load_translated_module(result.source, "_SnapshotProbe").VersionQualifierProbe
    assert probe.is_snapshot(None) is False
    assert probe.is_snapshot("") is False
    assert probe.is_snapshot("a") is True


def test_future_targets_have_actionable_contract_metadata() -> None:
    """Future xfail targets should be specific enough for an agent to implement later."""
    for target in FUTURE_TARGETS:
        assert target.tracking, target
        assert target.reason, target
        assert target.path.exists(), target
        assert target.expected_fragments or target.forbidden_fragments, target


@pytest.mark.parametrize(
    "fixture_name",
    CORPUS_GRADUATED_FIXTURES,
)
def test_graduated_corpus_construct_translates_cleanly(fixture_name: str) -> None:
    """Corpus mini-corpus constructs that now translate deterministically stay green."""
    parsed = parse_file(CORPUS_CONSTRUCT_FIXTURES / fixture_name)
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

    ast.parse(result.source)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    assert "TODO(j2py): unsupported" not in result.source
    assert "__j2py_todo__" not in result.source


if FUTURE_TARGETS:

    @pytest.mark.target_translation
    @pytest.mark.parametrize(
        "target",
        [
            pytest.param(
                target,
                id=f"{target.path.stem}-{target.tracking}",
                marks=pytest.mark.xfail(reason=target.reason, strict=True, raises=target.raises),
            )
            for target in FUTURE_TARGETS
        ],
    )
    def test_future_translation_target_output(target: TranslationTarget) -> None:
        """Future translation contracts for roadmap issues.

        These are strict xfail targets. When one starts passing, graduate the behavior into
        the normal fixture suite and remove or update the target.
        """
        parsed = parse_file(target.path)
        result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)

        ast.parse(result.source)
        assert result.coverage == 1.0
        for fragment in target.expected_fragments:
            assert fragment in result.source
        for fragment in target.forbidden_fragments:
            assert fragment not in result.source
        if target.calls:
            module = load_translated_module(result.source, f"_Target{target.path.stem}")
            subject = getattr(module, target.path.stem)
            for method, args, expected in target.calls:
                actual = getattr(subject, method)(*args)
                assert type(actual) is type(expected)
                assert_equivalent(expected, actual)


def test_graduated_version_qualifier_compare() -> None:
    """Keep the null-guarded #922 contract while the other probe methods remain targets."""
    parsed = parse_file(TARGET_FIXTURES / "VersionQualifierProbe.java")
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), CFG)
    assert result.coverage == 1.0
    assert not result.diagnostics.unhandled
    probe = load_translated_module(result.source, "_VersionQualifierProbe").VersionQualifierProbe
    for left, right, expected in [
        ("", "//0.0.0", -7),
        ("😀", "\ue000", -1987),
        ("alpha", "zeta", -25),
        (None, "zeta", 0),
        ("alpha", None, 0),
    ]:
        actual = probe.compare(left, right)
        assert type(actual) is int
        assert_equivalent(expected, actual)


@pytest.fixture(scope="module")
def audit_probe():
    from j2py.pipeline import translate_file

    result = translate_file(JAVA_FIXTURES / "Probe.java", cfg=CFG, use_llm=False, validate=False)
    assert result.python_source == (PYTHON_FIXTURES / "Probe.py").read_text()
    return load_translated_module(result.python_source, "_AuditProbe").Probe


@pytest.mark.parametrize(
    "method,args",
    [("length", (None,)), ("lookup", (None, -1)), ("lookup", (None, 0))],
)
def test_audit_null_receivers(audit_probe, method, args) -> None:
    # Java throws NullPointerException before the index can fail a bounds check.
    with pytest.raises(AttributeError):
        getattr(audit_probe, method)(*args)


def test_audit_probe_control(audit_probe) -> None:
    assert audit_probe.half(6) == 3
    assert audit_probe.lookup([10, 20], 0) == 10


@pytest.mark.parametrize(
    "method,args,expected",
    [
        pytest.param("bump", (2147483647,), -2147483648),
        pytest.param("remainder", (-5,), -2),
        pytest.param("half", (-5,), -2),
        pytest.param("length", ("😀",), 2),
        pytest.param("length", ("你好",), 2),
        pytest.param("length", ("a😀b",), 4),
        pytest.param("length", ("",), 0),
        pytest.param("length", ("\ud800",), 1),
        pytest.param("label", (None,), "value=null"),
        pytest.param("lookup", ([10, 20], -1), IndexError),
    ],
)
def test_audit_boundary(audit_probe, method, args, expected) -> None:
    # Java ArrayIndexOutOfBoundsException maps to Python IndexError.
    try:
        actual = getattr(audit_probe, method)(*args)
    except IndexError:
        if expected is not IndexError:
            raise
        actual = IndexError
    assert actual == expected
