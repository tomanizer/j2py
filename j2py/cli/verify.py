"""Implementation for the ``j2py verify`` command."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import typer
from rich.markup import escape
from rich.table import Table

from j2py.cli.config import load_config
from j2py.cli.output import console

_STYLES = {"verified": "green", "divergent": "red", "blocked": "yellow", "untested": "dim"}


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
    export: Path | None, summary: Path | None, report: Path | None, inputs: list[Path]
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
            dest.is_relative_to(other) or other.is_relative_to(dest) for other in outputs
        ):
            raise ValueError(f"Conflicting verification output: {path}")
        outputs[dest] = html
    return outputs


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
    if (jvm_sourcepath is not None or jvm_classpath is not None) and not jvm_reference:
        console.print("[red]Error:[/red] --jvm-sourcepath and --jvm-classpath need --jvm-reference")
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

        java_files = sorted(source.rglob("*.java")) if source.is_dir() else [source]
        input_paths = [source, *java_files, *dependency, *config]
        if cases_dir is not None:
            input_paths.append(cases_dir)
        for search_path in (jvm_classpath, jvm_sourcepath):
            if search_path:
                input_paths.extend(Path(entry) for entry in search_path.split(os.pathsep) if entry)
        outputs = _output_paths(export_tests, json_path, report, input_paths)
        cfg = load_config(config, source if source.is_dir() else source.parent)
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
                    write_verification_report(staged, summary, bundles=export_tests)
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
    for result_path, label in ((export_tests, "Tests"), (json_path, "JSON"), (report, "Report")):
        if result_path is not None:
            console.print(f"[green]{label}:[/green] {escape(str(result_path))}")
    if totals["divergent"]:
        raise typer.Exit(code=1)
