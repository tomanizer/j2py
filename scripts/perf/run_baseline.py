#!/usr/bin/env python3
"""Generate reproducible local performance baseline artifacts."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from j2py.analyze.graph import build_dependency_graph  # noqa: E402
from j2py.analyze.symbols import extract_symbols  # noqa: E402
from j2py.config.loader import ConfigLoader  # noqa: E402
from j2py.parse.java_ast import parse_file  # noqa: E402
from j2py.pipeline import translate_directory, translate_file  # noqa: E402
from j2py.translate.skeleton import translate_skeleton_with_diagnostics  # noqa: E402
from j2py.validate.checks import validate_directory, validate_source  # noqa: E402
from j2py.wire.loader import load_wiring_sidecars  # noqa: E402
from j2py.wire.targets.fastapi import FastAPITarget  # noqa: E402
from j2py.wire.validation import (  # noqa: E402
    ValidationContext,
    validate_fastapi_wiring,
    validation_exit_code,
)

DEFAULT_JSON_OUT = REPO_ROOT / "corpus-reports" / "perf" / "baseline.json"
DEFAULT_MARKDOWN_OUT = REPO_ROOT / "corpus-reports" / "perf" / "PERFORMANCE_BASELINE.md"
HELLO_WORLD = REPO_ROOT / "tests" / "fixtures" / "java" / "HelloWorld.java"
MEDIUM_PACKAGE = REPO_ROOT / "tests" / "fixtures" / "case_study" / "commons_lang_tuple" / "java"
CONSTRUCTS_ROOT = REPO_ROOT / "tests" / "fixtures" / "corpus"
CONSTRUCTS_MODULE = "constructs"
SPRING_CONFIG = REPO_ROOT / "tests" / "fixtures" / "framework" / "spring_wiring_plugin_config.py"
SPRING_FIXTURES = [
    REPO_ROOT / "tests" / "fixtures" / "java" / "SpringWiringController.java",
    REPO_ROOT / "tests" / "fixtures" / "java" / "SpringJdbcConfiguration.java",
    REPO_ROOT / "tests" / "fixtures" / "java" / "JdbcTemplateSqlAlchemyScaffold.java",
]


@dataclass(frozen=True)
class ScenarioMetric:
    name: str
    fixture: str
    rounds: int
    median_seconds: float
    min_seconds: float
    max_seconds: float
    notes: str = ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON_OUT)
    parser.add_argument("--markdown-out", type=Path, default=DEFAULT_MARKDOWN_OUT)
    parser.add_argument("--quick", action="store_true", help="Run one round per scenario.")
    parser.add_argument("--rounds", type=int, default=None, help="Override all scenario rounds.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    cfg = ConfigLoader().add_defaults().build()
    spring_cfg = ConfigLoader().add_defaults().add_file(SPRING_CONFIG).build()
    rounds = _rounds(args)

    with tempfile.TemporaryDirectory(prefix="j2py-perf-") as tmp:
        tmp_root = Path(tmp)
        small_python = _small_rule_translation(cfg)
        medium_validation_sources = _medium_validation_sources(cfg, tmp_root)
        scenarios = [
            _measure(
                "Small parse only",
                _rel(HELLO_WORLD),
                rounds["small_parse"],
                lambda: parse_file(HELLO_WORLD),
            ),
            _measure(
                "Small parse + symbol extraction",
                _rel(HELLO_WORLD),
                rounds["small_symbols"],
                lambda: extract_symbols(parse_file(HELLO_WORLD)),
            ),
            _measure(
                "Small parse + symbols + rule translation",
                _rel(HELLO_WORLD),
                rounds["small_rules"],
                lambda: _small_rule_translation(cfg),
            ),
            _measure(
                "Small validation of translated output",
                _rel(HELLO_WORLD),
                rounds["small_validation"],
                lambda: validate_source(small_python, HELLO_WORLD.with_suffix(".py")),
            ),
            _measure(
                "Small full pipeline, no LLM, with validation",
                _rel(HELLO_WORLD),
                rounds["small_pipeline"],
                lambda: translate_file(HELLO_WORLD, cfg=cfg, use_llm=False, validate=True),
            ),
            _measure(
                "Medium package graph setup",
                _rel(MEDIUM_PACKAGE),
                rounds["medium_graph"],
                _medium_graph_setup,
            ),
            _measure(
                "Medium package translate, no validation",
                _rel(MEDIUM_PACKAGE),
                rounds["medium_translate"],
                lambda: _translate_medium_package(cfg, tmp_root, validate=False),
            ),
            _measure(
                "Medium package validation pass only",
                _rel(MEDIUM_PACKAGE),
                rounds["medium_validation"],
                lambda: validate_directory(medium_validation_sources),
            ),
            _measure(
                "Medium package translate with validation",
                _rel(MEDIUM_PACKAGE),
                rounds["medium_translate_validation"],
                lambda: _translate_medium_package(cfg, tmp_root, validate=True),
            ),
            _measure(
                "Spring fixture translate + wire + validate",
                "Spring/JDBC fixture trio",
                rounds["spring_wire"],
                lambda: _spring_translate_wire_validate(spring_cfg, tmp_root),
            ),
            _measure(
                "Corpus reporting slice",
                f"local {_rel(CONSTRUCTS_ROOT / CONSTRUCTS_MODULE)}, limit 5",
                rounds["corpus_reporting"],
                lambda: _corpus_reporting_slice(tmp_root),
            ),
        ]

    payload = {
        "metadata": {
            "schema_version": 1,
            "repo_root": str(REPO_ROOT),
            "repo_commit": _repo_commit(),
            "llm_calls": "disabled",
        },
        "environment": _environment(),
        "summary": {"scenario_count": len(scenarios)},
        "scenarios": [asdict(scenario) for scenario in scenarios],
    }
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
    args.markdown_out.write_text(_render_markdown(payload), encoding="utf-8")
    print(f"Wrote {args.json_out}")
    print(f"Wrote {args.markdown_out}")
    return 0


def _rounds(args: argparse.Namespace) -> dict[str, int]:
    defaults = {
        "small_parse": 15,
        "small_symbols": 15,
        "small_rules": 15,
        "small_validation": 5,
        "small_pipeline": 5,
        "medium_graph": 7,
        "medium_translate": 5,
        "medium_validation": 5,
        "medium_translate_validation": 5,
        "spring_wire": 3,
        "corpus_reporting": 3,
    }
    if args.quick:
        return {key: 1 for key in defaults}
    if args.rounds is not None:
        return {key: max(1, args.rounds) for key in defaults}
    return defaults


def _measure(name: str, fixture: str, rounds: int, fn: Callable[[], object]) -> ScenarioMetric:
    timings: list[float] = []
    for _ in range(rounds):
        start = time.perf_counter()
        fn()
        timings.append(time.perf_counter() - start)
    return ScenarioMetric(
        name=name,
        fixture=fixture,
        rounds=rounds,
        median_seconds=median(timings),
        min_seconds=min(timings),
        max_seconds=max(timings),
    )


def _small_rule_translation(cfg: Any) -> str:
    parsed = parse_file(HELLO_WORLD)
    result = translate_skeleton_with_diagnostics(parsed, extract_symbols(parsed), cfg)
    return result.source


def _medium_graph_setup() -> object:
    java_files = sorted(MEDIUM_PACKAGE.rglob("*.java"))
    symbols = [extract_symbols(parse_file(path)) for path in java_files]
    return build_dependency_graph(symbols)


def _translate_medium_package(cfg: Any, tmp_root: Path, *, validate: bool) -> object:
    output = tmp_root / f"medium-{'validate' if validate else 'novalidate'}"
    shutil.rmtree(output, ignore_errors=True)
    return translate_directory(MEDIUM_PACKAGE, output, cfg=cfg, use_llm=False, validate=validate)


def _medium_validation_sources(cfg: Any, tmp_root: Path) -> dict[Path, str]:
    result = _translate_medium_package(cfg, tmp_root, validate=False)
    return {
        item.output_path: item.python_source
        for item in result.files
        if item.output_path is not None
    }


def _spring_translate_wire_validate(cfg: Any, tmp_root: Path) -> object:
    output = tmp_root / "spring"
    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True, exist_ok=True)
    for source in SPRING_FIXTURES:
        result = translate_file(source, cfg=cfg, use_llm=False, validate=False)
        result.output_path = output / source.with_suffix(".py").name
        result.output_path.write_text(result.python_source, encoding="utf-8")
        from j2py.pipeline import write_wiring_metadata_sidecar

        write_wiring_metadata_sidecar(result)
    load_result = load_wiring_sidecars(output)
    wiring_dir = output / "wiring"
    FastAPITarget(translated_root=output).generate(load_result.sidecars, wiring_dir)
    findings = validate_fastapi_wiring(ValidationContext(output, wiring_dir, load_result.sidecars))
    return validation_exit_code(findings)


def _corpus_reporting_slice(tmp_root: Path) -> object:
    json_out = tmp_root / "constructs-5.json"
    csv_out = tmp_root / "constructs-5.csv"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "corpus" / "translate_corpus.py"),
            "--repo",
            str(CONSTRUCTS_ROOT),
            "--module",
            CONSTRUCTS_MODULE,
            "--limit",
            "5",
            "--json-out",
            str(json_out),
            "--csv-out",
            str(csv_out),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stdout + proc.stderr)
    return json.loads(json_out.read_text(encoding="utf-8"))


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
    }


def _repo_commit() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return "unknown"
    return proc.stdout.strip() or "unknown"


def _render_markdown(payload: dict[str, Any]) -> str:
    metadata = payload["metadata"]
    environment = payload["environment"]
    scenarios = payload["scenarios"]
    lines = [
        "# Performance baseline",
        "",
        "This baseline is generated by `scripts/perf/run_baseline.py` from committed fixtures.",
        "",
        "## Environment",
        "",
        f"- Repo commit: {metadata['repo_commit']}",
        f"- Python: {environment['python']}",
        f"- Platform: {environment['platform']}",
        f"- Machine: {environment['machine']}",
        f"- CPU count: {environment['cpu_count']}",
        "- LLM calls: disabled",
        "",
        "## Results",
        "",
        "| Scenario | Fixture or path | Rounds | Median | Min | Max |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for scenario in scenarios:
        lines.append(
            "| {name} | `{fixture}` | {rounds} | {median_seconds:.4f}s | "
            "{min_seconds:.4f}s | {max_seconds:.4f}s |".format(**scenario),
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Numbers are local wall-clock measurements and should be compared within the "
            "same environment.",
            "- The quick test mode verifies harness integrity only; CI does not enforce "
            "timing thresholds.",
            "- Validation scenarios include the normal ruff/mypy subprocess startup cost.",
            "- The corpus reporting slice invokes `scripts/corpus/translate_corpus.py`.",
            "",
        ],
    )
    return "\n".join(lines)


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO_ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
