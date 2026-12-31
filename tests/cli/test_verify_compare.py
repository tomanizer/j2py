"""Tests for comparing retained method evidence across two Java revisions (#932)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from rich.text import Text
from typer.testing import CliRunner

from j2py.cli.main import app
from j2py.equivalence import method_replay, methods

_BEFORE = """public class Gate {
    public static boolean canWrite(boolean enabled, boolean locked) {
        return enabled && !locked;
    }
}
"""
_AFTER = _BEFORE.replace("!locked", "locked")
_SIGNATURE = "Gate#canWrite(ZZ)Z"
_BOOLEANS = ("false", "true")
_needs_jdk = pytest.mark.skipif(
    not (shutil.which("java") and shutil.which("javac")), reason="needs a local JDK"
)


def _run(*args: object, command: str = "verify"):
    # A dumb terminal forces Rich to 80 columns even when COLUMNS is set.
    return CliRunner().invoke(
        app, [command, *map(str, args)], env={"COLUMNS": "600", "TERM": "xterm-256color"}
    )


def _visible(output: str) -> str:
    # Rich may style the two dashes of one CLI option separately in a terminal.
    return " ".join(Text.from_ansi(output).plain.split())


def _preview(source: Path, before: Path, after: Path, *args: object):
    return _run(
        source.parent,
        "--incremental",
        "--dry-run",
        "--baseline",
        before,
        "--evidence",
        after,
        *args,
        command="translate",
    )


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _case(inputs: list[Any], expected: list[Any], *, key: str = "inputs", why: str = "review"):
    return {"origin": ["synthetic", "java-source-review", why], key: inputs, "expected": expected}


def _export(
    folder: Path, java: str, cases: dict[str, list[dict[str, Any]]], *, name: str = "Gate"
) -> tuple[Path, Path]:
    """Verify one revision against reviewed expectations. Return its source and evidence."""
    source = folder / f"{name}.java"
    folder.mkdir()
    source.write_text(java)
    reviewed = folder / "cases"
    reviewed.mkdir()
    for signature, rows in cases.items():
        method = signature.partition("#")[2].partition("(")[0]
        (reviewed / f"{name}.{method}.json").write_text(
            json.dumps(
                {
                    "signature": signature,
                    "java_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "cases": rows,
                }
            )
        )
    export = folder / "evidence"
    result = _run(source, "--execute", "--export-tests", export, "--cases-dir", reviewed)
    assert result.exit_code in (0, 1), result.output
    return source, export


def _gate(folder: Path, java: str, rule) -> tuple[Path, Path]:
    rows = [
        _case(
            [["boolean", a], ["boolean", b]],
            ["return", "boolean", str(rule(a == "true", b == "true")).lower()],
        )
        for a in _BOOLEANS
        for b in _BOOLEANS
    ]
    return _export(folder, java, {_SIGNATURE: rows})


def _revisions(tmp_path: Path) -> tuple[Path, Path, Path]:
    _, before = _gate(tmp_path / "old", _BEFORE, lambda a, b: a and not b)
    source, after = _gate(tmp_path / "new", _AFTER, lambda a, b: a and b)
    return source, before, after


def _compare(source: Path, before: Path, after: Path, *args: object) -> tuple[Any, dict[str, Any]]:
    path = source.parent / "comparison.json"
    result = _run(source, "--baseline", before, "--evidence", after, "--json", path, *args)
    assert result.exit_code in (0, 1), result.output
    assert path.is_file(), result.exception
    return result, json.loads(path.read_text())


def _only(summary: dict[str, Any]) -> dict[str, Any]:
    (row,) = summary["comparison"]["methods"]
    return row


def _reseal(bundle: Path, change) -> None:
    """Change attempts and recompute their digests, as a deliberate editor could."""
    record = json.loads((bundle / "cases.json").read_text())
    attempts = json.loads((bundle / "attempts.json").read_text())
    change(attempts)
    for row, digest in method_replay.attempt_digests(record, attempts):
        row["attempt_digest"] = digest
    (bundle / "attempts.json").write_text(json.dumps(attempts))


def _different_policy(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        row["policy"] = "0" * 64
        row["run_key"] = method_replay.fingerprint(
            "run", [row["case_id"], row["implementation"], row["policy"]]
        )


def test_two_matching_revisions_show_two_changed_expectations(tmp_path: Path, monkeypatch) -> None:
    source, before, after = _revisions(tmp_path)
    originals = _tree(before), _tree(after)
    monkeypatch.setattr(method_replay, "_execute", lambda *_: pytest.fail("unexpected execution"))
    monkeypatch.setattr(method_replay, "replay", lambda *_: pytest.fail("unexpected replay"))
    report = source.parent / "comparison.html"
    result, summary = _compare(source, before, after, "--report", report)
    assert result.exit_code == 1
    assert (_tree(before), _tree(after)) == originals

    assert summary["schema"] == methods.SUMMARY_SCHEMA
    assert summary["totals"] == {"verified": 1, "divergent": 0, "blocked": 0, "untested": 0}
    row = _only(summary)
    assert (row["signature"], row["status"], row["freshness"]) == (_SIGNATURE, "changed", "current")
    assert row["inputs"] == {
        "changed": 2,
        "contradictory": 0,
        "unreferenced": 0,
        "added": 0,
        "removed": 0,
        "unchanged": 2,
    }
    assert row["causes"] == ["java-source", "reviewed-cases"]
    assert row["policy"] == {"changed": False, "reasons": []}
    for side, java in (("before", _BEFORE), ("after", _AFTER)):
        assert row[side]["state"] == "verified"
        assert row[side]["java_sha256"] == hashlib.sha256(java.encode()).hexdigest()
    assert row["before"]["implementation"] != row["after"]["implementation"]
    shown = [
        (
            [value[1] for value in change["inputs"]],
            change["before"]["expected"][0][2],
            change["after"]["expected"][0][2],
            change["before"]["state"],
            change["after"]["state"],
        )
        for change in row["changes"]
    ]
    assert shown == [
        (["true", "false"], "true", "false", "match", "match"),
        (["true", "true"], "false", "true", "match", "match"),
    ]
    assert row["changes"][0]["before"]["origins"] == [
        ["synthetic", "java-source-review", "review"],
        *[c["origin"] for c in method_replay.boundaries(_SIGNATURE)[0][:1]],
    ]

    output = _visible(result.output)
    assert "2 of 4 expected outcomes changed" in output
    assert "changed Gate.canWrite(boolean,boolean) with (true, false)" in output
    assert "Before: true" in output and "After: false" in output
    assert "Nothing was run" in output and "0 divergent" in output
    html = report.read_text()
    for text in ("2 of 4 expected outcomes changed", "true, false", "java-source", _SIGNATURE):
        assert text in html
    for export in (before, after):
        assert f"pytest {export / 'Gate.canWrite' / 'replay.py'}" in html
    # The report can be refreshed like any other verification report.
    assert _compare(source, before, after, "--report", report)[0].exit_code == 1


@_needs_jdk
def test_jvm_references_show_the_changed_rule(tmp_path: Path) -> None:
    exports = []
    for name, java in (("old", _BEFORE), ("new", _AFTER)):
        source = tmp_path / name / "Gate.java"
        source.parent.mkdir()
        source.write_text(java)
        exports.append(source.parent / "evidence")
        args = ["--execute", "--jvm-reference", "--export-tests", exports[-1]]
        assert _run(source, *args).exit_code == 0
    row = _only(_compare(source, *exports)[1])
    assert row["inputs"]["changed"] == 2 and row["inputs"]["unchanged"] == 2
    assert row["causes"] == ["java-source"] and row["freshness"] == "current"


def test_identical_evidence_needs_no_review(tmp_path: Path) -> None:
    source, _, after = _revisions(tmp_path)
    result, summary = _compare(source, after, after)
    row = _only(summary)
    assert result.exit_code == 0 and row["status"] == "unchanged"
    assert row["changes"] == [] and row["causes"] == []


def test_translation_defect_is_separate_from_a_changed_expectation(
    tmp_path: Path, monkeypatch
) -> None:
    java = "class Sum { static int grow(int n) { n += 1; return n; } }"
    signature, top = "Sum#grow(I)I", [["int", "2147483647"]]
    good = _case([["int", "1"]], ["return", "int", "2"])
    source, export = _export(
        tmp_path / "a",
        java,
        {signature: [good, _case(top, ["return", "int", "-2147483648"])]},
        name="Sum",
    )
    original = _tree(export)
    fresh = json.loads((export / "verification.json").read_text())["methods"][0]
    monkeypatch.setattr(method_replay, "replay", lambda *_: pytest.fail("unexpected replay"))
    report = tmp_path / "report.html"
    result, summary = _compare(source, export, export, "--report", report)
    assert _tree(export) == original
    (current,) = summary["methods"]
    assert current["divergences"] == fresh["divergences"]
    assert current["divergence_summary"] == fresh["divergence_summary"]
    displayed = Text.from_ansi(result.output).plain
    for text in (displayed, report.read_text()):
        assert str(export / current["bundle"] / "attempts.json") in text
        assert str(export / current["bundle"] / "replay.py") in text
    row = _only(summary)
    assert result.exit_code == 1 and row["status"] == "unchanged"
    assert row["inputs"]["changed"] == 0 and row["after"]["state"] == "divergent"
    assert summary["totals"]["divergent"] == 1
    assert "Expected outcomes changed: 0. Methods affected: 0." in _visible(result.output)


@pytest.mark.parametrize("side", ["before", "after"])
def test_verified_method_cannot_claim_divergent_inputs(tmp_path: Path, side: str) -> None:
    source, export = _gate(tmp_path / "good", _BEFORE, lambda a, b: a and not b)
    copy = tmp_path / "damaged"
    shutil.copytree(export, copy)
    path = copy / "verification.json"
    report = json.loads(path.read_bytes())
    (row,) = report["methods"]
    assert row["state"] == "verified"
    row["inputs"]["divergent"] = 1
    path.write_text(json.dumps(report))
    before, after = (copy, export) if side == "before" else (export, copy)
    originals = _tree(before), _tree(after)
    result, summary = _compare(source, before, after)
    assert (_tree(before), _tree(after)) == originals
    assert result.exit_code == 1
    assert _only(summary)["status"] == "inconsistent"
    assert _only(summary)["reason"] == f"{side}:summary-changed"
    assert "divergence_summary" not in summary["methods"][0]


@pytest.mark.parametrize(
    "damage",
    [
        "exception",
        "result",
        "count",
        "outside",
        "integer",
        "width",
        "size",
        "state",
        "duplicate",
        "matched",
    ],
)
def test_divergence_sample_rejects_contradictory_attempt_details(
    tmp_path: Path, damage: str
) -> None:
    java = "class Same { static int of(int n) { return n; } }"
    case = _case([["int", "0", "4"]], ["return", "int", "0"], key="domain")
    source, export = _export(tmp_path / "original", java, {"Same#of(I)I": [case]}, name="Same")
    damaged = tmp_path / "damaged"
    shutil.copytree(export, damaged)

    def change(rows: list[dict[str, Any]]) -> None:
        domain = next(row for row in rows if "domain" in row)
        if damage in ("count", "size"):
            domain["states"]["match"] += 1
            if damage == "size":
                domain["count"] += 1
            return
        if damage == "state":
            domain["states"]["typo"] = domain["states"].pop("match")
            return
        sample = domain["counterexamples"][0]
        if damage == "duplicate":
            domain["counterexamples"][1] = sample
            return
        if damage == "matched":
            sample["state"] = "match"
            return
        if damage == "outside":
            sample["inputs"] = [["int", "23"]]
            ids = method_replay.point_ids(
                domain["signature_id"], sample["inputs"], domain["expected_id"]
            )
            sample.update(ids)
            sample["run_key"] = method_replay.fingerprint(
                "run", [ids["case_id"], domain["implementation"], domain["policy"]]
            )
            return
        if damage in ("integer", "width"):
            if damage == "integer":
                outcome = ["return", "int", 1]  # canonical payload must be a string
                sample["observed"] = outcome
            else:
                outcome = ["value", ["integer", None]]
                sample.pop("observed")
                sample["python_result"] = outcome[1]
            sample["python_outcome"] = outcome
            sample["observed_id"] = method_replay.fingerprint("outcome", outcome)
            return
        assert sample.pop("observed") == sample["python_outcome"]
        if damage == "exception":
            sample["python_exception"] = "builtins.IndexError"
        else:
            sample["python_result"] = ["integer", "-12"]

    _reseal(damaged / "Same.of", change)
    originals = _tree(export), _tree(damaged)
    result, summary = _compare(source, export, damaged)
    assert (_tree(export), _tree(damaged)) == originals
    assert result.exit_code == 1
    assert _only(summary)["status"] == "inconsistent"
    assert "divergence_summary" not in summary["methods"][0]


@pytest.mark.parametrize(
    "value",
    [
        ["integer", "2147483648"],
        ["map", [[["string", "0061"], ["list", [None, ["boolean", "true"]]]]]],
        ["set", [["integer", "-2"], ["string", "d800"]]],
    ],
)
def test_report_preserves_python_values_outside_the_declared_type(value: list[Any]) -> None:
    # Keep the worker's width-free representation when Java int cannot hold the result.
    observed = ["value", value]
    methods._check_observation(observed, "int")
    assert methods.show(observed) == methods.show(value)


def test_distinct_python_keys_can_share_a_java_encoding(tmp_path: Path) -> None:
    # U+1F600 and two Python surrogate characters are different Python strings.
    # Java concatenation yields one key. Retain the actual two-entry Python set.
    java = """import java.util.HashSet;
import java.util.Set;
public class Keys {
    public static Set<String> union(String a, String b, String c) {
        Set<String> keys = new HashSet<>();
        keys.add(a);
        keys.add(b + c);
        return keys;
    }
}"""
    signature = "Keys#union(" + "Ljava/lang/String;" * 3 + ")Ljava/util/Set;"
    key = ["String", "d83dde00"]
    inputs = [key, ["String", "d83d"], ["String", "de00"]]
    case = _case(inputs, ["return", "set", [key]])
    source, export = _export(tmp_path / "a", java, {signature: [case]}, name="Keys")
    original = _tree(export)
    (row,) = json.loads((export / "verification.json").read_bytes())["methods"]
    saved = next(d for d in row["divergences"] if d["inputs"] == inputs)
    assert saved["observed"] == ["return", "set", [key, key]]
    result, summary = _compare(source, export, export)
    assert _tree(export) == original
    assert result.exit_code == 1  # Python differs, the Java expectation is unchanged.
    assert _only(summary)["status"] == "unchanged"
    assert summary["methods"][0]["divergences"] == row["divergences"]


def test_map_observation_preserves_keys_that_encode_to_the_same_utf16_units() -> None:
    key = ["string", "d83dde00"]
    entries = [[key, ["integer", str(n)]] for n in (1, 2)]
    worker_row = ["return", ["map", entries], "dict"]
    case = {"expected": ["return", "map", [[["String", "d83dde00"], ["int", "2"]]]]}
    result = method_replay._compare(worker_row, "Map", case, {})
    assert result["state"] == "divergent"
    methods._check_observation(result["python_outcome"], "Map")


@pytest.mark.parametrize("domain", [False, True])
def test_impossible_divergence_counts_do_not_reach_the_sample(tmp_path: Path, domain: bool) -> None:
    java = "class Same { static int of(int n) { return n; } }"
    expected = ["return", "int", "0"]
    if domain:
        # Five saved examples. The shorter overlapping domain adds no new input.
        cases = [_case([["int", "1", end]], expected, key="domain") for end in ("8", "2")]
    else:
        cases = [_case([["int", str(n)]], expected) for n in (1, 2, 1)]
    source, export = _export(tmp_path / "a", java, {"Same#of(I)I": cases}, name="Same")
    path = export / "verification.json"
    original = json.loads(path.read_bytes())
    counts = original["methods"][0]["inputs"]
    actual = counts["divergent"]
    assert actual == (8 if domain else 2)
    assert _only(_compare(source, export, export)[1])["status"] == "unchanged"
    for wrong in (1000, actual + 1, actual - 1):
        counts["divergent"] = wrong
        path.write_text(json.dumps(original))
        result, summary = _compare(source, export, export)
        assert result.exit_code == 1
        assert _only(summary)["status"] == "inconsistent"
        assert summary["methods"][0]["divergences"] == []
        assert "divergence_summary" not in summary["methods"][0]


@pytest.mark.parametrize(
    ("start", "expected", "actual", "impossible"),
    [
        (10, "-1", 16, (10, 15)),  # disjoint, all divergent
        (10, "0", 14, (10, 13)),  # disjoint, seven of eight divergent in each
        (1, "-1", 8, (7, 9)),  # identical, all divergent
        (1, "0", 7, (6, 9)),  # identical, seven divergent in each
        (4, "0", 10, (8, 12)),  # partially overlapping mixed domains
    ],
)
def test_compressed_domain_bounds(
    tmp_path: Path, monkeypatch, start: int, expected: str, actual: int, impossible: tuple[int, int]
) -> None:
    java = "class Same { static int of(int n) { return n % 8; } }"
    cases = [
        _case([["int", str(n), str(n + 7)]], ["return", "int", expected], key="domain")
        for n in (1, start)
    ]
    source, export = _export(tmp_path / "a", java, {"Same#of(I)I": cases}, name="Same")
    monkeypatch.setattr(method_replay, "replay", lambda *_: pytest.fail("unexpected replay"))
    path = export / "verification.json"
    original = json.loads(path.read_bytes())
    counts = original["methods"][0]["inputs"]
    assert counts["divergent"] == actual
    _, summary = _compare(source, export, export)
    assert _only(summary)["status"] == "unchanged"
    assert summary["methods"][0]["divergence_summary"]["omitted"] == actual - 5
    for wrong in impossible:
        counts["divergent"] = wrong
        path.write_text(json.dumps(original))
        _, summary = _compare(source, export, export)
        assert _only(summary)["status"] == "inconsistent"
        assert "divergence_summary" not in summary["methods"][0]


def test_compressed_domain_bounds_cover_all_positions_of_one_match() -> None:
    # Only five of the seven divergent inputs in each domain survive compression.
    def domain(start: int, match: int):
        failures = set(range(start, start + 8)) - {match}
        return {
            "domain": [["int", str(start), str(start + 7)]],
            "count": 8,
            "states": {"divergent": 7, "match": 1},
            "counterexamples": [
                {"state": "divergent", "input_id": str(n), "inputs": [["int", str(n)]]}
                for n in sorted(failures)[:5]
            ],
        }, failures

    for start in (0, 3, 8):
        for left_match in range(8):
            left, first = domain(0, left_match)
            for right_match in range(start, start + 8):
                right, second = domain(start, right_match)
                low, high = methods._divergence_bounds([left, right], ["int"])
                assert low <= len(first | second) <= high
                assert high <= min(8 + start, 14)
                if start == 8:
                    assert low == high == 14


def test_compressed_count_check_obeys_the_comparison_limit(tmp_path: Path, monkeypatch) -> None:
    java = "class Same { static int of(int n) { return n; } }"
    cases = [_case([["int", "1", "8"]], ["return", "int", "0"], key="domain")]
    source, export = _export(tmp_path / "a", java, {"Same#of(I)I": cases}, name="Same")
    monkeypatch.setattr(method_replay, "replay", lambda *_: pytest.fail("unexpected replay"))
    monkeypatch.setattr(methods, "MAX_COMPARISON_WORK", 1)
    _, summary = _compare(source, export, export)
    assert _only(summary)["status"] == "blocked"
    assert _only(summary)["reason"] == "comparison-limit"
    assert "divergence_summary" not in summary["methods"][0]


def test_changed_exceptions_and_input_sets(tmp_path: Path) -> None:
    java = "class Div { static int by(int n) { return 6 / n; } }"
    signature = "Div#by(I)I"

    def export(name: str, rows: list[dict[str, Any]]) -> tuple[Path, Path]:
        return _export(tmp_path / name, java, {signature: rows}, name="Div")

    def one(value: str, expected: list[Any]) -> dict[str, Any]:
        return _case([["int", value]], expected)

    thrown = ["throw", "java.lang.ArithmeticException"]
    _, before = export("old", [one("0", thrown), one("40", ["return", "int", "0"])])
    source, after = export(
        "new", [one("0", ["return", "int", "0"]), one("50", ["return", "int", "0"])]
    )
    row = _only(_compare(source, before, after)[1])
    assert row["inputs"] == {
        "changed": 1,
        "contradictory": 0,
        "unreferenced": 6,
        "added": 1,
        "removed": 1,
        "unchanged": 0,
    }
    assert [(c["kind"], c["inputs"]) for c in row["changes"]] == [
        ("changed", [["int", "0"]]),
        ("added", [["int", "50"]]),
        ("removed", [["int", "40"]]),
    ]
    change = row["changes"][0]
    assert change["before"]["expected"] == [thrown] and change["before"]["state"] == "match"
    assert change["after"]["state"] == "divergent"
    # The Java did not change, so only the reviewed expectation can explain this.
    assert row["causes"] == ["reviewed-cases"]


def test_overloads_added_and_removed_methods_stay_distinct(tmp_path: Path) -> None:
    old = """class Pick {
        static int of(int a) { return a; }
        static int of(long a) { return 1; }
        static int gone(int a) { return a; }
        static double half(double a) { return a; }
    }"""
    new = old.replace("return 1;", "return 2;").replace("gone", "fresh")
    signature = "Pick#of(J)I"
    exports = [
        _export(
            tmp_path / name,
            java,
            {signature: [_case([["long", "7"]], ["return", "int", value])]},
            name="Pick",
        )
        for name, java, value in (("old", old, "1"), ("new", new, "2"))
    ]
    (_, before), (source, after) = exports
    result, summary = _compare(source, before, after)
    rows = {r["method"]: r for r in summary["comparison"]["methods"]}
    assert {name: row["status"] for name, row in rows.items()} == {
        "Pick.of(int)": "untested",
        "Pick.of(long)": "changed",
        "Pick.fresh(int)": "added",
        "Pick.gone(int)": "removed",
        "Pick.half(double)": "blocked",
    }
    assert rows["Pick.of(long)"]["signature"] == signature
    assert rows["Pick.half(double)"]["reason"] == "unsupported-type:double"
    assert result.exit_code == 1


def test_domains_are_compared_exactly_without_expansion(tmp_path: Path, monkeypatch) -> None:
    java = "class Low { static boolean is(char c) { return c < 'a'; } }"
    signature = "Low#is(C)Z"

    def domain(low: str, high: str, value: str) -> dict[str, Any]:
        return _case([["char", low, high]], ["return", "boolean", value], key="domain")

    _, before = _export(
        tmp_path / "old",
        java,
        {signature: [domain("0000", "0060", "true"), domain("0061", "ffff", "false")]},
        name="Low",
    )
    source, after = _export(
        tmp_path / "new",
        java.replace("'a'", "'c'"),
        {signature: [domain("0000", "0062", "true"), domain("0063", "ffff", "false")]},
        name="Low",
    )
    row = _only(_compare(source, before, after)[1])
    assert row["inputs"]["changed"] == 2 and row["inputs"]["unchanged"] == 65534
    # U+0061 is also a generated input, so it keeps its own provenance.
    assert [(c["inputs"], c["count"]) for c in row["changes"]] == [
        ([["char", "0061"]], 1),
        ([["char", "0062"]], 1),
    ]
    for side in ("before", "after"):
        # A saved generated point has its own case ID. An unsaved point in a
        # domain keeps the attempt's provenance without an invented case ID.
        point, domain = [change[side] for change in row["changes"]]
        assert len(point["case_ids"]) == len(point["attempt_ids"]) == 2
        assert point["case_ids"][0] is None and point["case_ids"][1]
        assert domain["case_ids"] == [None]
    monkeypatch.setattr(methods, "MAX_COMPARISON_WORK", 5)
    result, summary = _compare(source, before, after)
    row = _only(summary)
    assert (row["status"], row["reason"]) == ("blocked", "comparison-limit")
    assert result.exit_code == 0


def test_regions_agree_with_brute_force_on_overlapping_domains() -> None:
    boxes = [
        [((0, 5), (0, 5)), ((2, 3), (1, 8)), ((4, 4), (4, 4)), ((4, 4), (4, 4))],
        [((1, 6), (3, 4)), ((0, 9), (0, 0)), ((2, 2), (2, 2))],
    ]
    regions = methods._regions(boxes)
    seen = {}
    for box, owners in regions.items():
        for x in range(box[0][0], box[0][1] + 1):
            for y in range(box[1][0], box[1][1] + 1):
                assert (x, y) not in seen
                seen[x, y] = [sorted(side) for side in owners]
    wanted = {
        (x, y): owners
        for x in range(10)
        for y in range(10)
        if any(
            owners := [
                [n for n, ((a, b), (c, d)) in enumerate(side) if a <= x <= b and c <= y <= d]
                for side in boxes
            ]
        )
    }
    assert seen == wanted


def test_contradictory_expectations_are_kept_for_diagnosis(tmp_path: Path) -> None:
    java = "class Same { static int of(int n) { return n; } }"
    one = [["int", "1"]]
    rows = [_case(one, ["return", "int", value], why=value) for value in ("1", "2")]
    source, export = _export(tmp_path / "a", java, {"Same#of(I)I": rows}, name="Same")
    result, summary = _compare(source, export, export)
    row = _only(summary)
    assert result.exit_code == 1 and row["status"] == "inconsistent"
    assert row["inputs"]["contradictory"] == 1
    (change,) = row["changes"]
    assert [e[2] for e in change["before"]["expected"]] == ["1", "2"]


@pytest.mark.parametrize("damage", ["digest", "json", "missing", "python", "link", "escape"])
@pytest.mark.parametrize("side", ["before", "after"])
def test_damaged_evidence_is_never_compared(tmp_path: Path, damage: str, side: str) -> None:
    source, before, after = _revisions(tmp_path)
    export = before if side == "before" else after
    bundle = export / "Gate.canWrite"
    attempts = bundle / "attempts.json"
    if damage == "digest":
        rows = json.loads(attempts.read_text())
        rows[0]["limits"] = ["edited"]
        attempts.write_text(json.dumps(rows))
    elif damage == "json":
        attempts.write_text("[{]")
    elif damage == "missing":
        attempts.unlink()
    elif damage == "python":
        (bundle / "translated.py").write_text("# edited\n")
    elif damage == "link":
        moved = tmp_path / "moved"
        bundle.rename(moved)
        bundle.symlink_to(moved)
    else:
        summary = json.loads((export / "verification.json").read_text())
        summary["methods"][0]["bundle"] = "../evidence/Gate.canWrite"
        (export / "verification.json").write_text(json.dumps(summary))
    result, summary = _compare(source, before, after)
    row = _only(summary)
    assert result.exit_code == 1 and row["status"] == "inconsistent"
    assert row["reason"].startswith(f"{side}:") and row["changes"] == []
    assert summary["totals"]["verified"] == (1 if side == "before" else 0)


def test_policy_change_is_reported_apart_from_expectations(tmp_path: Path) -> None:
    source, before, after = _revisions(tmp_path)
    shutil.copytree(after, tmp_path / "other")
    _reseal(tmp_path / "other" / "Gate.canWrite", _different_policy)
    row = _only(_compare(source, tmp_path / "other", after)[1])
    assert row["status"] == "unchanged"
    assert row["policy"] == {"changed": True, "reasons": ["not-recorded"]}
    # A different runner is a cause that both bundles do record.
    (tmp_path / "other" / "Gate.canWrite" / "replay.py").write_text("# another runner\n")
    row = _only(_compare(source, tmp_path / "other", after)[1])
    assert row["policy"] == {"changed": True, "reasons": ["runner"]}


def test_stale_evidence_says_nothing_about_the_current_source(tmp_path: Path) -> None:
    source, before, after = _revisions(tmp_path)
    source.write_text(_AFTER + "// edited\n")
    result, summary = _compare(source, before, after)
    row = _only(summary)
    assert result.exit_code == 1 and row["freshness"] == "stale"
    assert "java-changed" in row["stale_reasons"]
    # The historical comparison still stands, but the method is no longer verified.
    assert row["inputs"]["changed"] == 2 and row["after"]["state"] == "verified"
    assert summary["totals"] == {"verified": 0, "divergent": 0, "blocked": 0, "untested": 1}


def test_current_method_without_evidence_counts_as_untested(tmp_path: Path) -> None:
    source, before, after = _revisions(tmp_path)
    source.write_text(
        _AFTER.rstrip()[:-1] + "public static int extra(int a) { return a; }"
        "public static double half(double a) { return a; } }"
    )
    summary = _compare(source, before, after)[1]
    assert {r["method"]: r["status"] for r in summary["comparison"]["methods"]} == {
        "Gate.canWrite(boolean,boolean)": "changed",
        "Gate.extra(int)": "missing",
        "Gate.half(double)": "blocked",
    }
    # The headline totals describe the whole current source, not only the later export.
    assert summary["totals"] == {"verified": 0, "divergent": 0, "blocked": 1, "untested": 2}
    assert [(r["method"], r["state"], r["reason"]) for r in summary["methods"]] == [
        ("Gate.canWrite(boolean,boolean)", "untested", "stale:java-changed"),
        ("Gate.extra(int)", "untested", "no-evidence"),
        ("Gate.half(double)", "blocked", "unsupported-type:double"),
    ]


def test_comparison_rejects_conflicting_options_and_outputs(tmp_path: Path) -> None:
    source, before, after = _revisions(tmp_path)
    originals = _tree(before), _tree(after)
    both = ["--baseline", before, "--evidence", after]
    for args, message in (
        (["--baseline", before], "--baseline and --evidence must be given together"),
        ([*both, "--execute", "--export-tests", tmp_path / "x"], "cannot be combined"),
        (["--baseline", source.parent, "--evidence", after], "verification.json"),
        ([*both, "--json", after / "verification.json"], "Conflicting verification output"),
        ([*both, "--report", before / "new.html"], "Conflicting verification output"),
    ):
        result = _run(source, *args)
        assert result.exit_code == 2 and message in " ".join(result.output.split()), result.output
    assert (_tree(before), _tree(after)) == originals
    (before / "verification.json").write_text('{"schema": "j2py.verification.v1", "methods": [1]}')
    assert _run(source, *both).exit_code == 2


def test_collection_expectations_ignore_number_width(tmp_path: Path) -> None:
    java = """import java.util.List;
    class Ids { static List<Object> of(List<Object> a) { return a; } }"""
    signature = "Ids#of(Ljava/util/List;)Ljava/util/List;"
    exports = [
        _export(
            tmp_path / name,
            java,
            {
                signature: [
                    _case([["list", [["int", "1"]]]], ["return", "list", [[width, "1"]]]),
                ]
            },
            name="Ids",
        )
        for name, width in (("old", "int"), ("new", "long"))
    ]
    row = _only(_compare(exports[1][0], exports[0][1], exports[1][1])[1])
    assert row["inputs"]["changed"] == 0 and row["inputs"]["unchanged"] == 1


def test_incremental_preview_shares_gate_record_without_writing_or_running(
    tmp_path: Path, monkeypatch
) -> None:
    from j2py import pipeline
    from j2py.equivalence import method_reference

    source, before, after = _revisions(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    (output / "Gate.py").write_text("raise AssertionError('reviewed Python was run')\n")
    (output / "Old.py").write_text("# retained\n")
    state = {
        "files": {
            "Gate.java": {"output_path": "Gate.py", "output_sha256": "0" * 64},
            "Old.java": {"output_path": "Old.py", "output_sha256": "0" * 64},
        }
    }
    (output / ".j2py-state.json").write_text(json.dumps(state))
    _, verified = _compare(source.parent, before, after)
    original = _tree(tmp_path)

    def unexpected(*args, **kwargs):
        pytest.fail("preview tried to translate the directory, validate, capture or run evidence")

    monkeypatch.setattr(pipeline, "translate_directory", unexpected)
    monkeypatch.setattr(pipeline, "_call_llm", unexpected)
    monkeypatch.setattr(pipeline, "validate_source", unexpected)
    monkeypatch.setattr(pipeline, "validate_directory", unexpected)
    monkeypatch.setattr(method_replay, "replay", unexpected)
    monkeypatch.setattr(method_replay, "_execute", unexpected)
    monkeypatch.setattr(method_reference, "capture", unexpected)
    monkeypatch.setattr(method_reference, "_jdk", unexpected)
    result = _preview(source, before, after, "-o", output, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert {key: summary[key] for key in verified} == verified
    assert summary["executed"] is False and summary["review_required"] is True
    assert set(summary["review_reasons"]) == {"changed", "edited-output", "stale-output"}
    assert summary["files"] == [
        {"file": str(source), "output": str(output / "Gate.py"), "output_status": "edited"}
    ]
    assert summary["stale_outputs"] == {"Old.py": "edited"}
    row = _only(summary)
    assert row["inputs"]["changed"] == row["inputs"]["unchanged"] == 2
    assert row["before"]["implementation"] != row["after"]["implementation"]
    for side in ("before", "after"):
        change = row["changes"][0][side]
        assert change["attempt_ids"] and change["origins"] and change["case_ids"]
        assert row[side]["state"] == "verified"

    result = _preview(source, before, after, "-o", output, "--no-llm", "--no-validate")
    assert result.exit_code == 1, result.output
    text = _visible(result.output)
    for item in (
        _SIGNATURE,
        "2 of 4 expected outcomes changed",
        "changed Gate.canWrite(boolean,boolean) with (true, false)",
        "Before: true",
        "After: false",
        "java-source-review",
        "0 divergent",
        "Nothing was run",
        "edited",
        "Old.py",
        str(before / "Gate.canWrite" / "replay.py"),
        str(after / "Gate.canWrite" / "replay.py"),
    ):
        assert item in text
    assert "reviewed Python was run" not in text
    assert _tree(tmp_path) == original


def test_incremental_preview_accepts_unchanged_evidence_but_flags_stale_and_blocked(
    tmp_path: Path,
) -> None:
    source, _, after = _revisions(tmp_path)
    output = tmp_path / "no-output"
    original = _tree(after)
    result = _preview(source, after, after, "-o", output, "--json")
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert not summary["review_required"] and summary["review_reasons"] == []
    assert not summary["executed"] and _only(summary)["status"] == "unchanged"
    assert summary["files"][0]["output_status"] == "missing"
    source.write_text(_BEFORE)
    (source.parent / "Extra.java").write_text(
        "class Extra { static int id(int n) {return n;} static double f(double x) {return x;} }"
    )
    result = _preview(source, after, after, "-o", output, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert summary["totals"] == {"verified": 0, "divergent": 0, "untested": 2, "blocked": 1}
    assert {"stale", "blocked", "missing"} <= set(summary["review_reasons"])
    assert summary["comparison"]["methods"][0]["freshness"] == "stale"
    assert _tree(after) == original and not output.exists()


def test_incremental_preview_flags_policy_changes_with_unchanged_expectations(
    tmp_path: Path,
) -> None:
    source, _, after = _revisions(tmp_path)
    previous = tmp_path / "previous"
    shutil.copytree(after, previous)

    _reseal(previous / "Gate.canWrite", _different_policy)
    result = _preview(source, previous, after, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert summary["review_reasons"] == ["policy-changed"]
    assert _only(summary)["status"] == "unchanged"
    assert _only(summary)["policy"]["changed"]
    assert summary["comparison"]["changed_inputs"] == 0


def test_incremental_preview_flags_partial_references_and_bounded_domains(
    tmp_path: Path, monkeypatch
) -> None:
    java = "class Same { static int of(int n) { return n; } }"
    signature = "Same#of(I)I"
    point = _case([["int", "1"]], ["return", "int", "1"])
    source, after = _export(tmp_path / "point", java, {signature: [point]}, name="Same")
    result = _preview(source, after, after, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert _only(summary)["inputs"]["unreferenced"] and summary["review_reasons"] == ["partial"]
    domain = _case([["int", "1", "12"]], ["return", "int", "0"], key="domain")
    source, later = _export(tmp_path / "domain", java, {signature: [domain]}, name="Same")
    result = _preview(source, later, later, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert "divergent" in summary["review_reasons"] and summary["totals"]["divergent"] == 1
    assert _only(summary)["inputs"]["changed"] == 0
    monkeypatch.setattr(methods, "MAX_COMPARISON_WORK", 1)
    result = _preview(source, after, later, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert "blocked" in summary["review_reasons"]
    assert _only(summary)["reason"] == "comparison-limit"


@pytest.mark.parametrize("force_color", [False, True])
def test_incremental_preview_rejects_incompatible_options_before_loading_or_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, force_color: bool
) -> None:
    from j2py import pipeline

    if force_color:
        monkeypatch.setenv("FORCE_COLOR", "1")
        monkeypatch.setenv("TERM", "xterm-256color")

    def unexpected(*args, **kwargs):
        pytest.fail("invalid options reached config execution, comparison or translation")

    monkeypatch.setattr(pipeline, "translate_directory", unexpected)
    monkeypatch.setattr(methods, "compare_evidence", unexpected)
    monkeypatch.setattr("j2py.config.loader._load_python", unexpected)
    source = tmp_path / "Gate.java"
    source.write_text(_AFTER)
    python = tmp_path / "config.py"
    python.write_text("raise AssertionError('executed config')\n")
    original = _tree(tmp_path)
    both = ["--baseline", tmp_path, "--evidence", tmp_path]
    preview = ["--incremental", "--dry-run"]
    for args, message in (
        ([tmp_path, *preview, "--baseline", tmp_path], "--evidence"),
        ([tmp_path, *preview, "--evidence", tmp_path], "--baseline"),
        ([source, *preview, *both], "directory"),
        ([tmp_path, "--dry-run", *both], "--incremental"),
        ([tmp_path, "--incremental", *both], "--dry-run"),
        ([tmp_path, *preview, "--dependency", source], "--baseline"),
        ([tmp_path, *preview, *both, "-c", python], "TOML"),
        ([tmp_path, *preview, *both, "--dependency", tmp_path / "gone.java"], "dependency"),
        ([tmp_path, *preview, *both, "-o", source], "output"),
    ):
        result = _run(*args, command="translate")
        assert result.exit_code == 2 and message in _visible(result.output), result.output
    for options in (
        ("--llm",),
        ("--llm-provider", "gemini"),
        ("--llm-review",),
        ("--validate",),
        ("--overwrite-edits",),
        ("--remove-stale", "Old.py"),
        ("--report", source),
        ("--dashboard", source),
        ("--review-report", source),
    ):
        result = _run(tmp_path, *preview, *both, *options, command="translate")
        assert result.exit_code == 2 and options[0] in _visible(result.output), result.output
    assert _tree(tmp_path) == original


@pytest.mark.parametrize("where", ["caller", "runtime", "state"])
@pytest.mark.parametrize("linked", ["symlink", "hardlink"])
def test_incremental_preview_refuses_linked_outputs_without_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str, linked: str
) -> None:
    source, _, after = _revisions(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    state = {"files": {"Gate.java": {"output_path": "Gate.py", "output_sha256": "0" * 64}}}
    state_path = output / ".j2py-state.json"
    if where != "state":
        state_path.write_text(json.dumps(state))
    original = tmp_path / "unrelated"
    original.write_text(json.dumps(state))
    target = {
        "caller": output / "Gate.py",
        "runtime": output / "j2py_runtime.py",
        "state": state_path,
    }[where]
    if linked == "symlink":
        target.symlink_to(original)
    else:
        target.hardlink_to(original)
    contents = _tree(tmp_path)
    original_open = Path.open

    def deny_read(path: Path, *args, **kwargs):
        if path in (original, target):
            pytest.fail("preview followed the linked output")
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", deny_read)
        result = _preview(source, after, after, "-o", output, "--json")
    assert _tree(tmp_path) == contents
    if where == "state":
        assert result.exit_code == 2, result.output
        assert "state" in json.loads(result.output)["error"]
    else:
        assert result.exit_code == 1, result.output
        reason = "unsafe-output" if where == "caller" else "unsafe-runtime"
        assert reason in json.loads(result.output)["review_reasons"]


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("from .j2py_runtime import _j2py_idiv", True),
        ("from . import j2py_runtime as helpers", True),
        ("from .vendor import j2py_runtime", False),
        ("from ..j2py_runtime import _j2py_idiv", False),
        ("from .. import j2py_runtime", False),
    ],
)
def test_incremental_preview_resolves_relative_runtime_imports(
    tmp_path: Path, statement: str, expected: bool
) -> None:
    source, _, after = _revisions(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    (output / "__init__.py").touch()
    caller = output / "Gate.py"
    caller.write_text(statement + "\nraise AssertionError('do not load the caller')\n")
    digest = hashlib.sha256(caller.read_bytes()).hexdigest()
    state = {"files": {"Gate.java": {"output_path": "Gate.py", "output_sha256": digest}}}
    (output / ".j2py-state.json").write_text(json.dumps(state))
    original = _tree(tmp_path)
    result = _preview(source, after, after, "-o", output, "--json")
    assert result.exit_code == int(expected), result.output
    summary = json.loads(result.output)
    assert summary["runtime"]["required"] is expected
    assert summary["review_reasons"] == (["missing-runtime"] if expected else [])
    assert _tree(tmp_path) == original


def test_incremental_preview_checks_runtime_without_importing_it(tmp_path: Path) -> None:
    from j2py.translate.runtime import runtime_module_source

    source, _, after = _revisions(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    helper = output / "j2py_runtime.py"
    caller = output / "Gate.py"
    caller.write_text("import j2py_runtime\n")
    digest = hashlib.sha256(caller.read_bytes()).hexdigest()
    state = {"files": {"Gate.java": {"output_path": "Gate.py", "output_sha256": digest}}}
    (output / ".j2py-state.json").write_text(json.dumps(state))
    for status, content in (
        ("missing", None),
        ("current", runtime_module_source()),
        ("different", "raise AssertionError('preview ran the runtime')\n"),
    ):
        if content is not None:
            helper.write_bytes(content.encode("utf-8"))
        original = _tree(tmp_path)
        result = _preview(source, after, after, "-o", output, "--json")
        assert result.exit_code == (0 if status == "current" else 1), result.output
        summary = json.loads(result.output)
        assert summary["runtime"] == {"output": str(helper), "status": status, "required": True}
        assert summary["review_reasons"] == ([] if status == "current" else [f"{status}-runtime"])
        result = _preview(source, after, after, "-o", output)
        assert f"Python runtime ({status})" in _visible(result.output)
        assert _tree(tmp_path) == original


def test_incremental_preview_distinguishes_missing_from_malformed_state(tmp_path: Path) -> None:
    source, _, after = _revisions(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    state = output / ".j2py-state.json"
    for bad in (
        [],
        {"files": []},
        {"files": {"Gate.java": {"output_path": []}}},
        {"files": {"Gate.java": {"output_path": "Gate.py", "evidence": {"parse_ok": True}}}},
    ):
        state.write_text(json.dumps(bad))
        original = _tree(tmp_path)
        result = _preview(source, after, after, "-o", output, "--json")
        assert result.exit_code == 2, result.output
        assert "state" in json.loads(result.output)["error"]
        assert _tree(tmp_path) == original


def test_incremental_preview_preserves_unsafe_outputs_and_parse_failures(tmp_path: Path) -> None:
    source, _, after = _revisions(tmp_path)
    output = tmp_path / "out"
    output.mkdir()
    (output / "Gate.py").symlink_to(source)
    result = _preview(source, after, after, "-o", output, "--json")
    assert result.exit_code == 1, result.output
    assert json.loads(result.output)["review_reasons"] == ["unsafe-output"]
    (source.parent / "Broken.java").write_bytes(b"\xff")
    original = _tree(tmp_path)
    result = _preview(source, after, after, "-o", output, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert summary["file_errors"][0]["reason"] == "invalid-utf8"
    assert "blocked" in summary["review_reasons"] and summary["stale_outputs"] is None
    assert _tree(tmp_path) == original and (output / "Gate.py").is_symlink()


def test_incremental_preview_reports_invalid_inputs_without_tracebacks(tmp_path: Path) -> None:
    source, _, after = _revisions(tmp_path)
    config = tmp_path / "invalid.toml"
    config.write_text("[incomplete")
    output = tmp_path / "out"
    output.mkdir()
    (output / ".j2py-state.json").write_text("[]")
    original = _tree(tmp_path)
    for args, expected in ((("-o", output), "state"), (("-c", config), "invalid.toml")):
        result = _preview(source, after, after, *args, "--json")
        assert result.exit_code == 2, result.output
        assert expected in json.loads(result.output)["error"]
    result = _preview(source, tmp_path, after, "--json")
    assert result.exit_code == 2 and "verification.json" in json.loads(result.output)["error"]
    assert _tree(tmp_path) == original


def test_incremental_preview_checks_later_export_against_supplied_inputs(tmp_path: Path) -> None:
    source, _, after = _revisions(tmp_path)
    config = tmp_path / "other.toml"
    config.write_text("emit_docstrings = false")
    helper = tmp_path / "Helper.java"
    helper.write_text("final class Helper {}")
    original = _tree(tmp_path)
    result = _preview(
        source,
        after,
        after,
        "--config",
        config,
        "--dependency",
        helper,
        "--jvm-classpath",
        tmp_path,
        "--jvm-sourcepath",
        helper.parent,
        "--json",
    )
    assert result.exit_code == 1, result.output
    row = _only(json.loads(result.output))
    assert row["status"] == "unchanged" and row["freshness"] == "stale"
    assert {"dependency-added:Helper", "translation-changed", "reference-missing"} <= set(
        row["stale_reasons"]
    )
    assert _tree(tmp_path) == original


@pytest.fixture(scope="module")
def gate_export(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # Build one synthetic export. The corruption tests only inspect private copies.
    _, export = _gate(tmp_path_factory.mktemp("gate") / "new", _AFTER, lambda a, b: a and b)
    return export


@pytest.fixture
def preview_gate(tmp_path: Path, gate_export: Path) -> tuple[Path, Path]:
    folder = shutil.copytree(gate_export.parent, tmp_path / "new")
    return folder / "Gate.java", folder / "evidence"


def test_preview_distinguishes_the_root_runtime_from_an_edited_stale_class(
    tmp_path: Path, preview_gate
) -> None:
    source, export = preview_gate
    output = tmp_path / "out"
    previous = "pkg/j2py_runtime.py"
    nested = output / previous
    nested.parent.mkdir(parents=True)
    nested.write_text("# reviewed class from a removed source\n")
    state = {"stale_outputs": {previous: "0" * 64, "j2py_runtime.py": "0" * 64}}
    (output / ".j2py-state.json").write_text(json.dumps(state))
    (output / "j2py_runtime.py").write_text("# unused root helper\n")
    original = _tree(tmp_path)
    result = _preview(source, export, export, "-o", output, "--json")
    assert _tree(tmp_path) == original
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert summary["stale_outputs"] == {previous: "edited"}
    assert summary["review_reasons"] == ["stale-output"]


def test_preview_keeps_literal_provenance_in_narrow_terminals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rich.console import Console

    note = "Decision :wave: [1] / " + "retained-origin" * 4
    row = _case(
        [["boolean", "true"], ["boolean", "true"]], ["return", "boolean", "false"], why=note
    )
    _, before = _export(tmp_path / "old", _BEFORE, {_SIGNATURE: [row]})
    source, after = _gate(tmp_path / "new", _AFTER, lambda a, b: a and b)
    monkeypatch.setattr("j2py.cli.verify.console", Console(width=42))
    result = _preview(source, before, after)
    assert result.exit_code == 1
    assert note in Text.from_ansi(result.output).plain


def test_preview_identifies_changed_historical_runner_without_a_new_policy_id(
    tmp_path: Path, preview_gate
) -> None:
    source, after = preview_gate
    before = shutil.copytree(after, tmp_path / "old")
    (before / "Gate.canWrite" / "replay.py").write_text("# a different runner\n")
    result = _preview(source, before, after, "--json")
    assert result.exit_code == 1, result.output
    summary = json.loads(result.output)
    assert summary["review_reasons"] == ["policy-changed"]
    assert _only(summary)["policy"] == {"changed": True, "reasons": ["runner"]}


@pytest.mark.parametrize("domain", [False, True])
def test_preview_rejects_claimed_matches_with_a_saved_divergence(
    tmp_path: Path, domain: bool
) -> None:
    java = "class Gate { static boolean id(boolean x) { return x; } }"
    expected = ["return", "boolean", "false"]
    if domain:
        cases = [_case([["boolean", "false", "true"]], expected, key="domain")]
    else:
        cases = [_case([["boolean", x]], expected) for x in _BOOLEANS]
    source, export = _export(tmp_path / "a", java, {"Gate#id(Z)Z": cases})
    path = export / "verification.json"
    summary = json.loads(path.read_bytes())
    (row,) = summary["methods"]
    assert row["inputs"] == {"divergent": 1, "match": 1}
    row.update(state="verified", inputs={"match": 2}, divergences=[])
    row.pop("divergence_summary")
    summary["totals"].update(verified=1, divergent=0)
    path.write_text(json.dumps(summary))

    def claim_match(attempts: list[dict[str, Any]]) -> None:
        (attempt,) = [a for a in attempts if a["state"] == "divergent"]
        attempt["state"] = "match"
        if domain:
            attempt["states"] = {"match": 2}
        else:
            assert attempt["python_outcome"] == ["return", "boolean", "true"]

    _reseal(export / row["bundle"], claim_match)
    untouched = _tree(export)
    result = _preview(source, export, export, "--json")
    assert _tree(export) == untouched
    assert result.exit_code == 1, result.output
    assert _only(json.loads(result.output))["status"] == "inconsistent"


def test_comparison_does_not_discover_java_in_nested_exports(
    tmp_path: Path, preview_gate, monkeypatch
) -> None:
    source, export = preview_gate
    other = tmp_path / "other.txt"
    other.write_text("class Extra { static int id(int x) { return x; } }")
    (export / "Extra.java").symlink_to(other)
    (export / "Unrelated.java").write_text("class Unrelated { static int code() { return 1; } }")
    original = _tree(export)
    read = Path.read_bytes

    def guarded(path):
        if path.name in ("Extra.java", "Unrelated.java") or path == other:
            pytest.fail("the Java inventory read an export as source")
        return read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", guarded)
        preview = _preview(source, export, export, "--json")
        assert preview.exit_code == 0, preview.output
        result, verified = _compare(source.parent, export, export)
    assert result.exit_code == 0, result.output
    assert _only(verified) == _only(json.loads(preview.output))
    assert _only(verified)["signature"] == _SIGNATURE
    assert _tree(export) == original


@pytest.mark.parametrize("remove_metadata", [True, False])
def test_preview_cannot_hide_sampling_of_a_verified_method(
    tmp_path: Path, monkeypatch, remove_metadata: bool
) -> None:
    from j2py.equivalence import method_reference

    def reference(signature, _sources, inputs, **_options):
        assert signature == "Many#first(ZZZZZZZZZ)Z" and len(inputs) == 256
        return None, [["return", *values[0]] for values in inputs]

    monkeypatch.setattr(method_reference, "capture", reference)
    source = tmp_path / "Many.java"
    args = ", ".join(f"boolean {name}" for name in "abcdefghi")
    source.write_text(f"class Many {{ static boolean first({args}) {{ return a; }} }}")
    export = tmp_path / "export"
    run = _run(source, "--execute", "--jvm-reference", "--export-tests", export)
    assert run.exit_code == 0, run.output
    path = export / "verification.json"
    summary = json.loads(path.read_text())
    row = summary["methods"][0]
    assert row["sampled"] is True and row["inputs"] == {"match": 256}
    preview = _preview(source, export, export, "--json")
    assert preview.exit_code == 1 and json.loads(preview.output)["review_reasons"] == ["partial"]
    for sampled, code in ((False, 1), ("true", 2)):
        row["sampled"] = sampled
        path.write_text(json.dumps(summary))
        preview = _preview(source, export, export, "--json")
        assert preview.exit_code == code, preview.output
        if code == 1:
            assert _only(json.loads(preview.output))["status"] == "inconsistent"
        else:
            assert "verification.json" in json.loads(preview.output)["error"]

    row["sampled"] = False
    path.write_text(json.dumps(summary))
    bundle = export / row["bundle"]
    cases = bundle / "cases.json"
    record = json.loads(cases.read_bytes())
    original = record.pop("generated")
    assert original["space"] == "512"
    if not remove_metadata:
        record["generated"] = original | {"sampled": "false", "space": "256"}
    cases.write_text(json.dumps(record))
    _reseal(bundle, lambda attempts: None)
    untouched = _tree(export)
    preview = _preview(source, export, export, "--json")
    assert _tree(export) == untouched
    assert preview.exit_code == 1, preview.output
    assert _only(json.loads(preview.output))["status"] == "inconsistent"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("executed", False),
        ("totals", {"verified": 2, "blocked": 0, "divergent": 0, "untested": 0}),
        ("inputs", {"match": -1}),
        ("inputs", {"match": 4, "exempt": 0}),
        ("sampled", "true"),
    ],
)
def test_preview_rejects_invalid_export_metadata(preview_gate, field: str, value: Any) -> None:
    source, export = preview_gate
    path = export / "verification.json"
    summary = json.loads(path.read_text())
    target = summary if field in summary else summary["methods"][0]
    target[field] = value
    path.write_text(json.dumps(summary))
    result = _preview(source, export, export, "--json")
    assert result.exit_code == 2, result.output
    assert "verification.json" in json.loads(result.output)["error"]


@pytest.mark.parametrize("counts", [{"match": 8}, {"match": 3, "untested": 1}, {}])
def test_preview_checks_counts_against_distinct_saved_inputs(preview_gate, counts) -> None:
    source, export = preview_gate
    path = export / "verification.json"
    summary = json.loads(path.read_text())
    assert summary["methods"][0]["inputs"] == {"match": 4}
    summary["methods"][0]["inputs"] = counts
    path.write_text(json.dumps(summary))
    result = _preview(source, export, export, "--json")
    assert result.exit_code == 1, result.output
    row = _only(json.loads(result.output))
    assert row["status"] == "inconsistent" and row["reason"].endswith("summary-changed")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("bundle", ""),
        ("bundle", ".."),
        ("bundle", "Gate.other"),
        ("method", "Gate.other(boolean,boolean)"),
        ("method", "Gate.canWrite(boolean,int)"),
        ("method", "Other.canWrite(boolean,boolean)"),
        ("signature", "Gate#other(ZZ)Z"),
        ("signature", None),
        ("alias", "Gate#other(ZZ)Z"),
    ],
)
def test_preview_rejects_invalid_names_before_opening_cases(
    preview_gate, monkeypatch, field: str, value: str | None
) -> None:
    source, export = preview_gate
    path = export / "verification.json"
    summary = json.loads(path.read_text())
    row = summary["methods"][0]
    if field == "alias":
        summary["methods"].append(
            row | {"method": "Gate.other(boolean,boolean)", "signature": value}
        )
        summary["totals"]["verified"] += 1
    else:
        row[field] = value
    path.write_text(json.dumps(summary))
    if field == "bundle":
        assert value is not None
        target = export / value
        target.mkdir(exist_ok=True)
        for name in ("cases.json", "attempts.json", "replay.py"):
            (target / name).write_text("synthetic")
    original = Path.open

    def guarded(path, *args, **kwargs):
        if path.name == "cases.json":
            pytest.fail(f"opened an invalid bundle: {path}")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    result = _preview(source, export, export, "--json")
    assert result.exit_code == 1, result.output
    compared = json.loads(result.output)["comparison"]["methods"]
    assert all(r["status"] == "inconsistent" for r in compared if r["before"])


def test_preview_accepts_an_export_beneath_a_parent_alias(tmp_path: Path, preview_gate) -> None:
    source, export = preview_gate
    alias = tmp_path / "parent-alias"
    alias.symlink_to(export.parent, target_is_directory=True)
    result = _preview(source, alias / export.name, export, "--json")
    assert result.exit_code == 0, result.output
    assert _only(json.loads(result.output))["status"] == "unchanged"


@pytest.mark.parametrize(
    "name",
    ["verification.json", "Gate.canWrite/replay.py", "Gate.canWrite", ".", "hardlink"],
)
def test_preview_does_not_follow_evidence_links(
    tmp_path: Path, preview_gate, monkeypatch, name: str
) -> None:
    source, after = preview_gate
    before = shutil.copytree(after, tmp_path / "old" / "export")
    path = before / name
    if name == "hardlink":
        path = before / "Gate.canWrite" / "replay.py"
        (tmp_path / "copy").hardlink_to(path)
    else:
        target = path.rename(tmp_path / "moved")
        path.symlink_to(target, target_is_directory=target.is_dir())
    original = Path.open

    def guarded(candidate, *args, **kwargs):
        if candidate.is_relative_to(path) or candidate.is_relative_to(tmp_path / "moved"):
            pytest.fail(f"opened a linked file: {candidate}")
        return original(candidate, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    result = _preview(source, before, after, "--json")
    if name in {"verification.json", "."}:
        assert result.exit_code == 2, result.output
        assert "verification.json" in json.loads(result.output)["error"]
    else:
        assert result.exit_code == 1, result.output
        assert _only(json.loads(result.output))["status"] == "inconsistent"


@pytest.mark.parametrize(
    ("field", "value"),
    [("python", []), ("reference", "unsupported"), ("generated", {"sampled": "false"})],
)
def test_preview_rejects_malformed_saved_cases_even_with_matching_digests(
    preview_gate, field: str, value: Any
) -> None:
    source, export = preview_gate
    bundle = export / "Gate.canWrite"
    path = bundle / "cases.json"
    record = json.loads(path.read_text())
    record[field] = value
    path.write_text(json.dumps(record))
    _reseal(bundle, lambda attempts: None)
    result = _preview(source, export, export, "--json")
    assert result.exit_code == 1, result.output
    assert _only(json.loads(result.output))["status"] == "inconsistent"


def test_preview_surfaces_unparsed_files_without_inventing_method_rows(
    tmp_path: Path, preview_gate
) -> None:
    source, after = preview_gate
    before = shutil.copytree(after, tmp_path / "old")
    path = before / "verification.json"
    summary = json.loads(path.read_text())
    error = {"file": "Broken.java", "state": "blocked", "reason": "java-parse-error"}
    summary["file_errors"].append(error)
    path.write_text(json.dumps(summary))
    for side, roots in (("before", (before, after)), ("after", (after, before))):
        result = _preview(source, *roots, "--json")
        assert result.exit_code == 1, result.output
        record = json.loads(result.output)
        assert record["review_reasons"] == ["blocked"]
        assert record["comparison"]["file_errors"] == [error | {"side": side}]
        assert record["file_errors"] == [] and record["totals"] == summary["totals"]
        assert _only(record)["status"] == "unchanged"
        human = _preview(source, *roots)
        assert f"Blocked {side}: Broken.java (java-parse-error)" in _visible(human.output)
