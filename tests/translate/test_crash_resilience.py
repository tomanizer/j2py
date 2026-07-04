"""Crash-resilience checks for the deterministic rule-layer translator."""

from __future__ import annotations

import ast
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from j2py.analyze.symbols import extract_symbols
from j2py.parse.java_ast import ParsedFile, parse_source
from j2py.translate.skeleton import SkeletonTranslation, translate_skeleton_with_diagnostics
from tests.translate.skeleton.helpers import CFG

FIXTURE_ROOT = Path(__file__).parent.parent / "fixtures"
DEFAULT_FUZZ_ROUNDS = 20
FUZZ_SEED = 804


@dataclass(frozen=True)
class TranslationRun:
    parsed: ParsedFile
    result: SkeletonTranslation


@dataclass(frozen=True)
class JavaFixture:
    path: Path
    source: str


def _java_fixtures() -> list[JavaFixture]:
    return [
        JavaFixture(path=path, source=path.read_text(encoding="utf-8"))
        for path in sorted(FIXTURE_ROOT.rglob("*.java"))
    ]


def _translate_rule_layer(source: str, *, label: str, path: Path | None = None) -> TranslationRun:
    try:
        parsed = parse_source(source, path=path)
        symbols = extract_symbols(parsed)
        result = translate_skeleton_with_diagnostics(parsed, symbols, CFG)
    except Exception as exc:  # pragma: no cover - exercised only by regression failures
        pytest.fail(f"rule-layer pipeline raised for {label}: {exc!r}")
    return TranslationRun(parsed=parsed, result=result)


def _has_reported_diagnostics(run: TranslationRun) -> bool:
    diagnostics = run.result.diagnostics
    return bool(run.parsed.has_errors or diagnostics.unhandled or diagnostics.warnings)


def _assert_valid_or_reported(run: TranslationRun, *, label: str) -> None:
    try:
        ast.parse(run.result.source)
    except (SyntaxError, UnicodeError, ValueError) as exc:
        if _has_reported_diagnostics(run):
            return
        pytest.fail(f"rule-layer emitted invalid Python without diagnostics for {label}: {exc}")


def test_committed_java_fixtures_do_not_crash() -> None:
    for fixture in _java_fixtures():
        label = fixture.path.relative_to(FIXTURE_ROOT).as_posix()
        run = _translate_rule_layer(fixture.source, label=label, path=fixture.path)
        _assert_valid_or_reported(run, label=label)


def test_seeded_mutation_corpus_does_not_crash() -> None:
    fixtures = _java_fixtures()
    rng = random.Random(FUZZ_SEED)

    for round_index in range(_fuzz_rounds()):
        fixture = rng.choice(fixtures)
        mutation_name, mutated = _mutate_fixture(fixture.source, fixtures, rng)
        fixture_label = fixture.path.relative_to(FIXTURE_ROOT).as_posix()
        label = f"{fixture_label}::{mutation_name}#{round_index}"
        run = _translate_rule_layer(mutated, label=label, path=fixture.path)
        _assert_valid_or_reported(run, label=label)


def _fuzz_rounds() -> int:
    value = os.environ.get("J2PY_FUZZ_ROUNDS")
    if value is None:
        return DEFAULT_FUZZ_ROUNDS
    return max(0, int(value))


def _mutate_fixture(
    source: str,
    fixtures: list[JavaFixture],
    rng: random.Random,
) -> tuple[str, str]:
    mutations = [
        _truncate_at_token_boundary,
        _duplicate_line,
        _swap_identifiers,
        _delete_brace,
        lambda text, local_rng: _splice_fixture(text, fixtures, local_rng),
    ]
    mutator = rng.choice(mutations)
    return mutator(source, rng)


def _truncate_at_token_boundary(source: str, rng: random.Random) -> tuple[str, str]:
    tokens = re.findall(r"\w+|[^\w\s]+|\s+", source)
    if len(tokens) <= 1:
        return "truncate-token", source
    return "truncate-token", "".join(tokens[: rng.randrange(1, len(tokens))])


def _duplicate_line(source: str, rng: random.Random) -> tuple[str, str]:
    lines = source.splitlines()
    if not lines:
        return "duplicate-line", source
    index = rng.randrange(len(lines))
    return "duplicate-line", "\n".join(lines[: index + 1] + [lines[index]] + lines[index + 1 :])


def _swap_identifiers(source: str, rng: random.Random) -> tuple[str, str]:
    identifiers = sorted(set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", source)))
    if len(identifiers) < 2:
        return "swap-identifiers", source
    left, right = rng.sample(identifiers, 2)

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token == left:
            return right
        if token == right:
            return left
        return token

    return "swap-identifiers", re.sub(r"\b[A-Za-z_][A-Za-z0-9_]*\b", replace, source)


def _delete_brace(source: str, rng: random.Random) -> tuple[str, str]:
    brace_indexes = [index for index, char in enumerate(source) if char in "{}"]
    if not brace_indexes:
        return "delete-brace", source
    index = rng.choice(brace_indexes)
    return "delete-brace", source[:index] + source[index + 1 :]


def _splice_fixture(
    source: str,
    fixtures: list[JavaFixture],
    rng: random.Random,
) -> tuple[str, str]:
    other = rng.choice(fixtures).source
    left_lines = source.splitlines()
    right_lines = other.splitlines()
    if not left_lines or not right_lines:
        return "splice-fixture", source + "\n" + other
    left_cut = rng.randrange(len(left_lines))
    right_cut = rng.randrange(len(right_lines))
    return "splice-fixture", "\n".join(left_lines[:left_cut] + right_lines[right_cut:])
