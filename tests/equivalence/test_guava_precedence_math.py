"""Equivalence gate for the Guava-style arithmetic precedence regression.

Literal-oracle assertions exercise the Phase-1 exit criterion from
docs/EQUIVALENCE_TESTING.md: the gate must catch a translation that drops grouping from
``(a + b) * c`` to ``a + b * c``. The rule-layer parenthesis fix already landed, so this
test is expected to pass and guards against regression.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from tests.equivalence.harness import FIXTURES, load_translated_module, translate_rule_layer

JAVA_CLASS = "GuavaPrecedenceMath.java"
surface = pytest.mark.equivalence_surface

pytestmark = pytest.mark.equivalence


@pytest.fixture(scope="module")
def guava_precedence_source() -> str:
    return translate_rule_layer(JAVA_CLASS)


@pytest.fixture(scope="module")
def guava_precedence_math(guava_precedence_source: str):
    module = load_translated_module(
        guava_precedence_source,
        "_GuavaPrecedenceMath",
    )
    return module.GuavaPrecedenceMath


def test_parenthesized_additive_operand_remains_grouped(
    guava_precedence_source: str,
) -> None:
    """Structural guard for the prior rule-layer fix."""
    assert (
        "return _j2py_signed((_j2py_signed(old_capacity + 1, 32)) * 2, 32)"
        in guava_precedence_source
    )
    assert (
        "return _j2py_signed((_j2py_signed(left + right, 32)) * scale, 32)"
        in guava_precedence_source
    )


@surface(JAVA_CLASS, "GuavaPrecedenceMath.expandedCapacity(int)")
def test_expanded_capacity_literal_oracles(guava_precedence_math) -> None:
    # A buggy ``old_capacity + 1 * 2`` translation would return 12 for the first case.
    assert guava_precedence_math.expanded_capacity(10) == 22
    assert guava_precedence_math.expanded_capacity(5) == 12


@surface(JAVA_CLASS, "GuavaPrecedenceMath.scaledSum(int,int,int)")
def test_scaled_sum_literal_oracles(guava_precedence_math) -> None:
    # A buggy ``left + right * scale`` translation would return 17 for the first case.
    assert guava_precedence_math.scaled_sum(5, 6, 2) == 22
    assert guava_precedence_math.scaled_sum(-4, 9, 3) == 15


def _fingerprint(kind: str, value: object) -> str:
    """Executable v1 test vector for docs/EQUIVALENCE_TESTING.md."""
    encoded = json.dumps(
        ["j2py.method.v1", kind, value], ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


@pytest.mark.parametrize(
    "kind,value,expected",
    [
        (
            "signature",
            "com.google.common.math.GuavaPrecedenceMath#expandedCapacity(I)I",
            "5e312f25f705934f39feecf53fdabc0adc09ed28e9f20303bae166f14676b9b3",
        ),
        (
            "inputs",
            [["int", "10"]],
            "d7213f93830a526c50464d03ea4679d972cb9d90138c34c482a47629e1a92eb2",
        ),
        (
            "outcome",
            ["return", "int", "22"],
            "2deacbbcb31a43256608149d04167f562c2c6088aff21a0614b57aa3d2df889b",
        ),
        (
            "outcome",
            ["throw", "java.lang.ArithmeticException"],
            "b4826c3d36ffb96b0e109888b760f64c7552e7247b2c4e5653f9ac089eb5ca6d",
        ),
    ],
)
def test_method_evidence_vectors(kind, value, expected) -> None:
    assert _fingerprint(kind, value) == expected


def test_literal_replay_invalidates_old_match(guava_precedence_source, guava_precedence_math):
    """Only the checked-in fixture runs. Policy and manifest IDs stand in for pilot data."""
    java = (FIXTURES / JAVA_CLASS).read_bytes()
    python = guava_precedence_source.encode("utf-8")
    signature = "com.google.common.math.GuavaPrecedenceMath#expandedCapacity(I)I"

    def key(
        source=java,
        output=python,
        method=signature,
        argument="10",
        expected="22",
        dependencies="fixture-runtime",
        policy="fixture-policy",
    ):
        case = _fingerprint(
            "case",
            [
                _fingerprint("signature", method),
                _fingerprint("inputs", [["int", argument]]),
                _fingerprint("outcome", ["return", "int", expected]),
            ],
        )
        implementation = _fingerprint(
            "implementation",
            [
                hashlib.sha256(source).hexdigest(),
                hashlib.sha256(output).hexdigest(),
                dependencies,
            ],
        )
        return _fingerprint("run", [case, implementation, policy])

    observed = guava_precedence_math.expanded_capacity(10)
    assert observed == 22
    history = {key(): "match"}
    broken = python.replace(
        b"return _j2py_signed((_j2py_signed(old_capacity + 1, 32)) * 2, 32)",
        b"return old_capacity + 1 * 2",
    )
    for changed in (
        key(source=java + b"\n"),
        key(output=broken),
        key(method=signature.replace("(I)", "(J)")),
        key(argument="11"),
        key(expected="12"),
        key(dependencies="new-runtime"),
        key(policy="new-policy"),
    ):
        assert history.get(changed, "untested") == "untested"

    replay = load_translated_module(broken.decode("utf-8"), "_RegressedPrecedence")
    actual = replay.GuavaPrecedenceMath.expanded_capacity(10)
    assert actual == 12
    history[key(output=broken)] = "match" if actual == 22 else "divergent"
    assert history[key(output=broken)] == "divergent"
    assert history[key()] == "match"
