"""Implementation for the ``j2py verify`` command."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.markup import escape
from rich.table import Table

from j2py.cli.config import load_config
from j2py.cli.output import console

_STYLES = {"verified": "green", "divergent": "red", "blocked": "yellow", "untested": "dim"}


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
        help="Take expected outcomes from the original Java in a local JVM.",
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
    from j2py.equivalence.methods import show, verify_files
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
    if (jvm_sourcepath or jvm_classpath) and not jvm_reference:
        console.print("[red]Error:[/red] --jvm-sourcepath and --jvm-classpath need --jvm-reference")
        raise typer.Exit(code=2)
    if (
        export_tests is not None
        and export_tests.exists()
        and (not export_tests.is_dir() or any(export_tests.iterdir()))
    ):
        console.print(f"[red]Error:[/red] {export_tests} must be new or an empty directory")
        raise typer.Exit(code=2)
    missing = [path for path in dependency if not path.is_file()]
    if missing:
        console.print(f"[red]Error:[/red] dependency not found: {missing[0]}")
        raise typer.Exit(code=2)

    java_files = sorted(source.rglob("*.java")) if source.is_dir() else [source]
    cfg = load_config(config, source if source.is_dir() else source.parent)
    if export_tests is not None:
        export_tests.mkdir(parents=True, exist_ok=True)
    summary = verify_files(
        java_files,
        cfg=cfg,
        export=export_tests,
        dependencies=dependency,
        cases_dir=cases_dir,
        jvm={"classpath": jvm_classpath, "sourcepath": jvm_sourcepath} if jvm_reference else None,
    )
    if export_tests is not None:
        (export_tests / "verification.json").write_text(json.dumps(summary, indent=2))
    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(summary, indent=2))
    if report is not None:
        write_verification_report(report, summary, bundles=export_tests)

    table = Table(title="Method verification")
    for column in ("Method", "State", "Inputs", "Reason"):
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
    for row in summary["methods"]:
        for difference in row["divergences"]:
            inputs = ", ".join(show(value) for value in difference["inputs"])
            console.print(
                f"[red]divergent[/red] {escape(row['method'])} with ({escape(inputs)})\n"
                f"  Java:   {escape(show(difference['expected']))}\n"
                f"  Python: {escape(show(difference['observed']))}"
                f"  [dim]{escape(difference['reason'])}[/dim]\n"
                f"  Test:   pytest {escape(str(export_tests / row['bundle'] / 'replay.py'))}"
            )
    totals = summary["totals"]
    console.print(
        ", ".join(f"{totals[state]} {state}" for state in _STYLES)
        + ". Behavioural evidence only: confidence and review decisions are unchanged."
    )
    if not execute:
        console.print("Nothing was run. Add --execute --export-tests DIR to run the methods.")
    for path, label in ((export_tests, "Tests"), (json_path, "JSON"), (report, "Report")):
        if path is not None:
            console.print(f"[green]{label}:[/green] {path}")
    if totals["divergent"]:
        raise typer.Exit(code=1)
