"""Implementation for the ``j2py verify`` command."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import typer
from rich.markup import escape
from rich.table import Table

from j2py.cli.config import load_config
from j2py.cli.output import console

_STYLES = {"verified": "green", "divergent": "red", "blocked": "yellow", "untested": "dim"}
_SHOWN_CHANGES = 5


def _check_output(path: Path, *, html: bool) -> None:
    """Only replace a report produced by this command, never a linked file."""
    from j2py.equivalence.methods import SUMMARY_SCHEMA

    if path.is_symlink():
        raise ValueError(f"Refusing to write through a link: {path}")
    if not path.exists():
        for parent in path.parents:
            if parent.exists():
                if not parent.is_dir():
                    raise ValueError(f"Expected an output directory: {parent}")
                break
        return
    if path.is_file() and path.stat().st_nlink == 1:
        with path.open("rb") as stream:
            header = stream.read(512).replace(b"\r\n", b"\n")
        if html:
            if (
                header.startswith(b"<!doctype html>")
                and b"<title>j2py method verification</title>" in header
            ):
                return
        elif header.startswith(f'{{\n  "schema": "{SUMMARY_SCHEMA}",\n  "executed": '.encode()):
            return
    raise ValueError(f"Refusing to overwrite a file that is not a verification report: {path}")


def _output_paths(
    export: Path | None,
    summary: Path | None,
    report: Path | None,
    inputs: list[Path],
    retained: list[Path],
) -> dict[Path, bool]:
    """Resolve aliases and reserve the JSON and HTML paths before execution."""
    outputs: dict[Path, bool] = {}
    default = export / "verification.json" if export is not None else None
    for path, html in ((default, False), (summary, False), (report, True)):
        if path is None:
            continue
        _check_output(path, html=html)
        dest = path.resolve()
        if dest in outputs and not html:
            continue  # Explicit --json may name the default summary.
        if any(dest == src.resolve() for src in inputs) or any(
            dest.is_relative_to(other) or other.is_relative_to(dest)
            for other in (*outputs, *(folder.resolve() for folder in retained))
        ):
            raise ValueError(f"Conflicting verification output: {path}")
        outputs[dest] = html
    return outputs


def comparison_sources(source: Path, retained: list[Path]) -> list[Path]:
    """Keep exports below the source root out of both comparison inventories."""
    if not source.is_dir():
        return [source]
    if not retained:
        return sorted(source.rglob("*.java"))
    root = source.resolve()
    excluded = {
        source / path.relative_to(root)
        for folder in retained
        if (path := folder.resolve()).is_relative_to(root) and path != root
    }
    files: list[Path] = []
    for current, folders, names in os.walk(source):
        directory = Path(current)
        folders[:] = [name for name in folders if directory / name not in excluded]
        files.extend(directory / name for name in names if name.endswith(".java"))
    return sorted(files)


def print_comparison(summary: dict[str, Any], *, details: bool = False) -> None:
    """Show each changed Java expectation beside the state of both translations."""
    from j2py.equivalence.methods import show_counts, show_inputs, show_side

    comparison = summary["comparison"]
    for error in comparison.get("file_errors", []):
        console.print(
            f"Blocked {error['side']}: {escape(error['file'])} ({escape(error['reason'])})",
            emoji=False,
            soft_wrap=True,
        )
    table = Table(title="Retained evidence comparison")
    for column in ("Method", "Comparison", "Before", "After", "Inputs", "Evidence", "Reason"):
        table.add_column(column, overflow="fold")
    for row in comparison["methods"]:
        table.add_row(
            escape(row["method"]),
            row["status"],
            *(row[side]["state"] if row[side] else "-" for side in ("before", "after")),
            show_counts(row),
            escape(", ".join([row["freshness"] or "-", *row["stale_reasons"]])),
            escape(row["reason"] or ""),
        )
    console.print(table)
    for row in comparison["methods"]:
        if details:
            signature = escape(row["signature"] or row["method"])
            console.print(f"[bold]{signature}[/bold] {show_counts(row)}")
        for change in row["changes"][:_SHOWN_CHANGES]:
            points = f" ({change['count']} inputs)" if change["count"] > 1 else ""
            console.print(
                f"[yellow]{change['kind']}[/yellow] {escape(row['method'])} with "
                f"({escape(show_inputs(change['inputs']))}){points}\n"
                f"  Before: {escape(show_side(change['before']))}"
                f"  [dim]{change['before']['state']}[/dim]\n"
                f"  After:  {escape(show_side(change['after']))}"
                f"  [dim]{change['after']['state']}[/dim]",
                emoji=False,
                soft_wrap=True,
            )
            if details:
                for side in ("before", "after"):
                    origins = change[side]["origins"]
                    if origins:
                        shown = " / ".join(origins[0])
                        if len(origins) > 1:
                            shown += f" (+{len(origins) - 1} more in --json)"
                        console.print(
                            f"  Origin {side}: {escape(shown)}", emoji=False, soft_wrap=True
                        )
        if len(row["changes"]) > _SHOWN_CHANGES:
            console.print(
                f"  {len(row['changes']) - _SHOWN_CHANGES} more input differences for "
                f"{escape(row['method'])}. Use --json for all of them."
            )
        if row["causes"]:
            console.print(f"  Possible causes: {escape(', '.join(row['causes']))}")
        if row["policy"] and row["policy"]["changed"]:
            console.print(
                f"  Comparison policy changed for {escape(row['method'])}: "
                f"{', '.join(row['policy']['reasons'])}"
            )
        if row["changes"] or details:
            for side, folder in (("before", "baseline"), ("after", "evidence")):
                if row[side] and row[side].get("runner"):
                    replay = Path(comparison[folder]) / row[side]["bundle"] / "replay.py"
                    if details:
                        identity = escape(row[side]["implementation"][:12])
                        console.print(f"  Implementation {side}: {identity}")
                    console.print(
                        f"  Test {side}: pytest {escape(str(replay))}", emoji=False, soft_wrap=True
                    )
    console.print(
        f"Expected outcomes changed: {comparison['changed_inputs']}. "
        f"Methods affected: {sum(bool(r['inputs']['changed']) for r in comparison['methods'])}. "
        "A person decides which Java rule is intended."
    )


def verify(
    source: Path = typer.Argument(..., help="Java file or directory to verify."),
    execute: bool = typer.Option(
        False,
        "--execute",
        help="Run the translated static methods in isolated child processes. "
        "Without this flag nothing is run.",
    ),
    export_tests: Path | None = typer.Option(
        None,
        "--export-tests",
        help="New or empty directory for one standalone pytest bundle per method.",
    ),
    jvm_reference: bool = typer.Option(
        False,
        "--jvm-reference",
        help="Run trusted Java with your permissions to capture expected outcomes in a local JVM.",
    ),
    jvm_sourcepath: str | None = typer.Option(
        None, "--jvm-sourcepath", help="Java source path for --jvm-reference."
    ),
    jvm_classpath: str | None = typer.Option(
        None, "--jvm-classpath", help="Class path for --jvm-reference."
    ),
    dependency: list[Path] = typer.Option(
        [], "--dependency", help="Java source of a class the methods use. Repeatable."
    ),
    cases_dir: Path | None = typer.Option(
        None,
        "--cases-dir",
        help="Directory of reviewed case files named <Class>.<method>.json.",
    ),
    baseline: Path | None = typer.Option(
        None,
        "--baseline",
        help="Earlier --export-tests directory to compare with --evidence. Runs nothing.",
    ),
    evidence: Path | None = typer.Option(
        None,
        "--evidence",
        help="Later --export-tests directory, checked against SOURCE for freshness.",
    ),
    config: list[Path] = typer.Option(
        [], "--config", "-c", help="Config file(s) to layer on top of defaults."
    ),
    json_path: Path | None = typer.Option(None, "--json", help="Write the summary as JSON."),
    report: Path | None = typer.Option(None, "--report", help="Write the summary as HTML."),
) -> None:
    """Show which static methods are verified, divergent, blocked or untested.

    These states are behavioural evidence. They never change translation confidence or
    a review decision.
    """
    from j2py.equivalence.methods import (
        compare_evidence,
        show,
        show_divergence_summary,
        verify_files,
    )
    from j2py.reporting.report import write_verification_report

    if not source.exists():
        console.print(f"[red]Error:[/red] source path not found: {source}")
        raise typer.Exit(code=2)
    if execute != (export_tests is not None):
        console.print("[red]Error:[/red] --execute and --export-tests must be given together")
        raise typer.Exit(code=2)
    if (jvm_reference or cases_dir) and not execute:
        console.print("[red]Error:[/red] --jvm-reference and --cases-dir need --execute")
        raise typer.Exit(code=2)
    if (baseline is None) != (evidence is None):
        console.print("[red]Error:[/red] --baseline and --evidence must be given together")
        raise typer.Exit(code=2)
    if baseline is not None and execute:
        console.print("[red]Error:[/red] --baseline cannot be combined with --execute")
        raise typer.Exit(code=2)
    if (jvm_sourcepath is not None or jvm_classpath is not None) and not (
        jvm_reference or evidence is not None
    ):
        console.print(
            "[red]Error:[/red] --jvm-sourcepath and --jvm-classpath need --jvm-reference "
            "or --evidence"
        )
        raise typer.Exit(code=2)
    try:
        if not execute and any(path.suffix.lower() == ".py" for path in config):
            raise ValueError("Static verification needs a TOML or YAML config.")
        if (
            export_tests is not None
            and export_tests.exists()
            and (not export_tests.is_dir() or any(export_tests.iterdir()))
        ):
            raise ValueError(f"{export_tests} must be new or an empty directory")
        for path in dependency:
            if not path.is_file():
                raise ValueError(f"dependency not found: {path}")
        if cases_dir is not None and not cases_dir.is_dir():
            raise ValueError(f"--cases-dir must be a directory: {cases_dir}")

        retained = [path for path in (baseline, evidence) if path is not None]
        java_files = comparison_sources(source, retained)
        input_paths = [source, *java_files, *dependency, *config]
        if cases_dir is not None:
            input_paths.append(cases_dir)
        for search_path in (jvm_classpath, jvm_sourcepath):
            if search_path:
                input_paths.extend(Path(entry) for entry in search_path.split(os.pathsep) if entry)
        outputs = _output_paths(export_tests, json_path, report, input_paths, retained)
        cfg = load_config(config, source if source.is_dir() else source.parent)
        if baseline is not None and evidence is not None:
            summary = compare_evidence(
                java_files,
                baseline=baseline,
                evidence=evidence,
                cfg=cfg,
                dependencies=dependency,
                classpath=jvm_classpath,
                sourcepath=jvm_sourcepath,
            )
        else:
            summary = verify_files(
                java_files,
                cfg=cfg,
                export=export_tests,
                dependencies=dependency,
                cases_dir=cases_dir,
                reserved=frozenset(outputs),
                jvm={"classpath": jvm_classpath, "sourcepath": jvm_sourcepath}
                if jvm_reference
                else None,
            )
        for path, html in outputs.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            # Stage beside the destination. A failed write cannot truncate a prior report.
            with tempfile.TemporaryDirectory(dir=path.parent) as folder:
                staged = Path(folder) / path.name
                if html:
                    write_verification_report(staged, summary, bundles=export_tests or evidence)
                else:
                    staged.write_text(json.dumps(summary, indent=2), encoding="utf-8")
                _check_output(path, html=html)
                if path.exists():
                    staged.chmod(path.stat().st_mode & 0o777)
                staged.replace(path)
    except typer.Exit:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        console.print(f"[red]Error:[/red] {escape(str(exc))}")
        raise typer.Exit(code=2) from exc

    for error in summary["file_errors"]:
        console.print(f"[yellow]blocked[/yellow] {escape(error['file'])} ({error['reason']})")
    table = Table(title="Method verification")
    for column in ("Method", "State", "Distinct inputs", "Reason"):
        table.add_column(column, overflow="fold")
    for row in summary["methods"]:
        style = _STYLES[row["state"]]
        counts = ", ".join(f"{count} {state}" for state, count in sorted(row["inputs"].items()))
        if row["sampled"]:
            counts += " (sampled)"
        table.add_row(
            escape(row["method"]),
            f"[{style}]{row['state']}[/{style}]",
            counts,
            escape(row["reason"] or ""),
        )
    console.print(table)
    bundles = export_tests or evidence or Path()
    for row in summary["methods"]:
        if not (sample := row.get("divergence_summary")):
            continue
        console.print(
            f"{escape(row['method'])} — {show_divergence_summary(row)}\n"
            f"  Retained evidence: {escape(str(bundles / sample['attempts']))}\n"
            f"  Test: pytest {escape(str(bundles / sample['replay']))}",
            emoji=False,
            soft_wrap=True,
        )
        for difference in row["divergences"]:
            inputs = ", ".join(show(value) for value in difference["inputs"])
            console.print(
                f"[red]divergent[/red] {escape(row['method'])} with ({escape(inputs)})\n"
                f"  Java:   {escape(show(difference['expected']))}\n"
                f"  Python: {escape(show(difference['observed']))}"
                f"  [dim]{escape(difference['reason'])}[/dim]",
                emoji=False,
                soft_wrap=True,
            )
    comparison = summary.get("comparison")
    if comparison:
        print_comparison(summary)
    totals = summary["totals"]
    console.print(
        ", ".join(f"{totals[state]} {state}" for state in _STYLES)
        + ". Behavioural evidence only: confidence and review decisions are unchanged."
    )
    if comparison:
        console.print("Nothing was run. Both evidence directories are unchanged.")
    elif not execute:
        console.print("Nothing was run. Add --execute --export-tests DIR to run the methods.")
    for result_path, label in ((export_tests, "Tests"), (json_path, "JSON"), (report, "Report")):
        if result_path is not None:
            console.print(f"[green]{label}:[/green] {escape(str(result_path))}")
    # Changed, damaged or stale evidence must not look like an unattended success.
    if totals["divergent"] or (
        comparison
        and any(
            row["status"] in ("changed", "inconsistent") or row["freshness"] == "stale"
            for row in comparison["methods"]
        )
    ):
        raise typer.Exit(code=1)
