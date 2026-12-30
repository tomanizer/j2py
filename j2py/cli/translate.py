"""Implementation for the ``j2py translate`` command."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Never, cast

import typer
from rich.progress import Progress, SpinnerColumn, TextColumn

from j2py.cli.config import (
    LLMProvider,
    LlmReviewScope,
    load_config,
    normalize_llm_review_scope,
    resolve_llm_options,
)
from j2py.cli.output import (
    console,
    directory_payload,
    print_result_summary,
    print_structural_verification,
    print_validation,
    result_has_blocking_issues,
    result_payload,
)
from j2py.llm.client import MODEL_HELP
from j2py.validate.checks import ValidationTier

if TYPE_CHECKING:
    from j2py.config.loader import TranslationConfig
    from j2py.pipeline import DirectoryTranslationResult, TranslationResult


def translate(
    source: Path = typer.Argument(..., help="Java file or directory to translate."),
    output: Path | None = typer.Option(None, "--output", "-o", help="Output file or directory."),
    config: list[Path] = typer.Option(
        [], "--config", "-c", help="Extra config file(s) to layer on top of defaults."
    ),
    llm: bool = typer.Option(
        True,
        "--llm/--no-llm",
        help="Use LLM completion for unresolved logic (requires the configured LLM API key).",
    ),
    llm_provider: str | None = typer.Option(
        None,
        "--llm-provider",
        help="LLM provider to use for completion: anthropic, gemini, or openai. Overrides config.",
    ),
    llm_base_url: str | None = typer.Option(
        None,
        "--llm-base-url",
        help="Base URL for OpenAI-compatible providers. Overrides config and OPENAI_BASE_URL.",
    ),
    llm_review: bool = typer.Option(
        False,
        "--llm-review",
        help="Run an opt-in, non-mutating LLM review pass after translation.",
    ),
    llm_review_scope: str = typer.Option(
        "all",
        "--llm-review-scope",
        help="Files to review when --llm-review is enabled: all, warnings, or low-confidence.",
    ),
    review_report: Path | None = typer.Option(
        None,
        "--review-report",
        help="Write machine-readable LLM review findings JSON.",
    ),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        help=MODEL_HELP,
    ),
    validate: bool = typer.Option(
        True, "--validate/--no-validate", help="Run mypy + ruff on output."
    ),
    validation_tier: str | None = typer.Option(
        None,
        "--validation-tier",
        help="Validation tier when --validate is enabled: syntax, lint, or full.",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print translated output, do not write files."
    ),
    report: Path | None = typer.Option(
        None,
        "--report",
        help="Write a self-contained HTML side-by-side review report.",
    ),
    dashboard: Path | None = typer.Option(
        None,
        "--dashboard",
        help="Write a self-contained directory translation dashboard.",
    ),
    incremental: bool = typer.Option(
        False,
        "--incremental",
        help="Skip unchanged directory files using .j2py-state.json.",
    ),
    remove_stale: str | None = typer.Option(
        None, "--remove-stale", help="Remove one unchanged stale Python output by relative path."
    ),
    overwrite_edits: bool = typer.Option(
        False,
        "--overwrite-edits",
        help="Allow discarding edits in every file scheduled for incremental regeneration.",
    ),
    workers: int | None = typer.Option(
        None,
        "--workers",
        min=1,
        help="Directory translation worker threads. Defaults to config workers.",
    ),
    llm_concurrency: int | None = typer.Option(
        None,
        "--llm-concurrency",
        min=1,
        help="Maximum concurrent LLM calls during directory translation.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit machine-readable translation result JSON.",
    ),
) -> None:
    """Translate a Java file or directory tree to Python."""
    if remove_stale is not None and not (incremental and source.is_dir()):
        raise typer.BadParameter("--remove-stale requires an incremental directory run")
    if not source.exists():
        console.print(f"[red]Error:[/red] source path not found: {source}")
        raise typer.Exit(code=1)

    cfg = load_config(config, source if source.is_dir() else source.parent)
    if llm_base_url is not None:
        cfg = cfg.model_copy(update={"llm_base_url": llm_base_url})
    provider, effective_model = resolve_llm_options(cfg, llm_provider, model)
    effective_review_scope = normalize_llm_review_scope(llm_review_scope)
    effective_validation_tier = resolve_validation_tier(validation_tier, cfg, default="full")

    if source.is_dir():
        _translate_dir(
            source,
            output or source.parent / (source.name + "_py"),
            cfg,
            llm,
            effective_model,
            provider,
            llm_review,
            effective_review_scope,
            validate,
            effective_validation_tier,
            dry_run,
            report,
            dashboard,
            review_report,
            incremental,
            overwrite_edits,
            remove_stale,
            workers,
            llm_concurrency,
            json_output,
        )
    else:
        _translate_single(
            source,
            output,
            cfg,
            llm,
            effective_model,
            provider,
            llm_review,
            effective_review_scope,
            validate,
            effective_validation_tier,
            dry_run,
            report,
            review_report,
            json_output,
        )


def resolve_validation_tier(
    value: str | None,
    cfg: TranslationConfig,
    *,
    default: ValidationTier,
) -> ValidationTier:
    raw = value or cfg.validation_tier or default
    normalized = raw.lower().replace("_", "-")
    if normalized not in {"syntax", "lint", "full"}:
        raise typer.BadParameter("validation tier must be one of: syntax, lint, full")
    return cast("ValidationTier", normalized)


def _translate_single(
    source: Path,
    output: Path | None,
    cfg: TranslationConfig,
    llm: bool,
    model: str | None,
    llm_provider: LLMProvider,
    llm_review: bool,
    llm_review_scope: LlmReviewScope,
    validate: bool,
    validation_tier: ValidationTier,
    dry_run: bool,
    report: Path | None,
    review_report: Path | None,
    json_output: bool,
) -> None:
    from j2py.pipeline import translate_file

    if not json_output:
        console.print(f"[bold]Translating[/bold] {source}")
    result = translate_file(
        source,
        cfg=cfg,
        use_llm=llm,
        model=model,
        llm_provider=llm_provider,
        llm_review=llm_review,
        llm_review_scope=llm_review_scope,
        validate=validate,
        validation_tier=validation_tier,
        validation_use_mypy_daemon=True if cfg.validation_use_mypy_daemon else None,
    )
    if json_output:
        typer.echo(json.dumps(result_payload(result), indent=2, sort_keys=True))
    else:
        print_result_summary(result)

    if dry_run:
        if review_report is not None:
            write_review_report(review_report, [result])
        if not json_output:
            console.print(result.python_source)
        if result_has_blocking_issues(result, validate=validate):
            raise typer.Exit(code=1)
        return

    dest = output or source.with_suffix(".py")
    write_translation_result(result, dest, cfg)
    if not json_output:
        console.print(f"[green]Written:[/green] {dest}")
    emit_runtime_module(dest.parent, [result.python_source], quiet=json_output)
    if report is not None:
        from j2py.reporting.report import write_translation_report

        write_translation_report(report, [result])
        if not json_output:
            console.print(f"[green]Report:[/green] {report}")
    if review_report is not None:
        write_review_report(review_report, [result])
        if not json_output:
            console.print(f"[green]Review report:[/green] {review_report}")

    if validate and result.validation is not None and not json_output:
        print_validation(result.validation)
    if result.structural_verification is not None and not json_output:
        print_structural_verification(result.structural_verification)
    if result_has_blocking_issues(result, validate=validate):
        raise typer.Exit(code=1)


@dataclass(frozen=True)
class _RuntimeUpdate:
    """A generation to write, or just the trusted digest of an unchanged helper."""

    content: bytes | None = None
    digest: str | None = None

    def write(self, output_root: Path, *, quiet: bool = False) -> None:
        from j2py.state import RUNTIME_FILE_NAME, replace_generated_file

        if self.content is None:
            return
        path = output_root / RUNTIME_FILE_NAME
        replace_generated_file(path, self.content)
        if not quiet:
            console.print(f"[green]Written:[/green] {path} (j2py runtime helpers)")


def _runtime_update(sources: Iterable[tuple[str, int]]) -> _RuntimeUpdate:
    from j2py.translate.runtime import imports_runtime, runtime_module_source

    if not any(imports_runtime(source, depth=depth) for source, depth in sources):
        return _RuntimeUpdate()
    content = runtime_module_source().encode("utf-8")
    return _RuntimeUpdate(content, hashlib.sha256(content).hexdigest())


def emit_runtime_module(output_root: Path, sources: list[str], *, quiet: bool = False) -> None:
    """Vendor j2py_runtime.py next to translated output when runtime helpers are used."""
    _runtime_update((source, 0) for source in sources).write(output_root, quiet=quiet)


def write_translation_result(
    result: TranslationResult,
    output_path: Path,
    cfg: TranslationConfig,
) -> None:
    from j2py.pipeline import write_wiring_metadata_sidecar

    result.output_path = output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(result.python_source, encoding="utf-8", newline="")
    if cfg.emit_wiring_metadata:
        write_wiring_metadata_sidecar(result)


def _check_incremental_reports(
    output: Path,
    active: set[Path],
    reports: Iterable[Path | None],
    *,
    dry_run: bool,
    json_output: bool,
) -> None:
    """Reserve generated paths even for skipped classes and review-only previews."""
    from j2py.state import (
        RUNTIME_FILE_NAME,
        STATE_FILE_NAME,
        output_key,
        read_state_manifest,
        safe_output,
    )

    if dry_run and read_state_manifest(output) is None:
        _stop_directory_write(
            "Invalid or linked translation state.", [STATE_FILE_NAME], json_output
        )
    destinations = [path for path in reports if path is not None]
    if not destinations:
        return

    # Compare canonical names too. A new caller or helper may have no inode yet.
    root = Path(os.path.abspath(output))
    canonical = output.resolve()
    names = {STATE_FILE_NAME, RUNTIME_FILE_NAME, *(output_key(p, output) for p in active)}
    protected = {Path(str(canonical / name).casefold()) for name in names}
    conflicts = []
    for report in destinations:
        path = Path(os.path.abspath(report))
        # Outside the output tree check each directory below the top-level
        # location (e.g. /tmp is itself a system link on macOS).
        base = root if path.is_relative_to(root) else Path(*path.parent.parts[:2])
        try:
            if safe_output(path, base):
                resolved = path.resolve()
                target = Path(str(resolved).casefold())
                if report.resolve() == resolved and not any(
                    target.is_relative_to(item) or item.is_relative_to(target) for item in protected
                ):
                    continue
        except (OSError, RuntimeError):
            pass  # An unresolved alias cannot establish a separate destination.
        conflicts.append(output_key(path, root))
    if conflicts:
        _stop_directory_write(
            "Choose separate, unlinked report files away from generated Python and state.",
            sorted(conflicts),
            json_output,
        )


def _stop_directory_write(message: str, paths: list[str], json_output: bool) -> Never:
    if json_output:
        typer.echo(json.dumps({"error": message, "conflicts": paths}))
    else:
        typer.echo(message)
        for conflict in paths:
            typer.echo(f"  {conflict}")
    raise typer.Exit(code=1)


def check_incremental_outputs(
    batch: DirectoryTranslationResult,
    source_root: Path,
    output_root: Path,
    *,
    protect_edits: bool = True,
    emit_wiring_metadata: bool = False,
    json_output: bool = False,
) -> _RuntimeUpdate:
    """Check the entire write set before replacing any translated file or state."""
    from j2py.pipeline import wiring_metadata_sidecar_path
    from j2py.state import (
        RUNTIME_FILE_NAME,
        STATE_FILE_NAME,
        load_state,
        output_key,
        runtime_digest,
        safe_output,
        sha256_file,
        source_key,
    )

    unsafe: set[str] = set()
    conflicts: set[str] = set()
    try:
        previous = runtime_digest(output_root)
    except ValueError:
        unsafe.add(STATE_FILE_NAME)
        previous = None
    runtime = _runtime_update(
        (result.python_source, len(result.output_path.parent.relative_to(output_root).parts))
        for result in batch.files
        if result.output_path is not None
    )
    entries = load_state(output_root) if protect_edits else {}
    for result in batch.files:
        path = result.output_path
        if path is None:
            continue
        key = output_key(path, output_root)
        if key.casefold() == RUNTIME_FILE_NAME and (
            runtime.content is not None or previous is not None
        ):
            unsafe.add(key)
        if result.skipped:
            continue
        if not safe_output(path, output_root):
            unsafe.add(key)
            continue
        if emit_wiring_metadata:
            # A sidecar write must not follow an alias into a skipped caller or helper.
            sidecar = wiring_metadata_sidecar_path(path)
            if not safe_output(sidecar, output_root):
                unsafe.add(output_key(sidecar, output_root))
        if not protect_edits or not path.exists():
            continue
        entry = entries.get(source_key(result.source_path, source_root))
        if entry is None or entry.output_path != key or entry.output_sha256 != sha256_file(path):
            conflicts.add(key)

    helper = output_root / RUNTIME_FILE_NAME
    if not safe_output(helper, output_root):
        if runtime.content is not None:
            unsafe.add(helper.name)
    elif helper.exists() and (runtime.content is not None or previous is not None):
        current = sha256_file(helper)
        # Unused helpers stay on disk. A skipped run must never promote local edits
        # to a new generation, even when they happen to match the packaged helper.
        if runtime.content is None or (protect_edits and current == runtime.digest):
            runtime = _RuntimeUpdate(digest=previous if current == previous else None)
        elif protect_edits and current != previous:
            conflicts.add(helper.name)

    if not unsafe and not conflicts:
        return runtime
    paths = sorted(unsafe | conflicts)
    message = (
        "Directory write stopped. Translate into a fresh output directory, compare both "
        "trees, carry over reviewed edits and test the callers with the new runtime. "
    )
    if STATE_FILE_NAME in unsafe:
        message += "Invalid or linked translation state. Check the state file before retrying."
    elif unsafe:
        message += "Resolve unsafe or conflicting paths before retrying."
    else:
        message += (
            "Back up edits. First run translate --incremental without --overwrite-edits "
            "with the same options and --validation-tier (watch defaults to lint, translate "
            "to full). Adding --overwrite-edits can discard edits in every file scheduled "
            "for regeneration on that run, including files missing from this list."
        )
    _stop_directory_write(message, paths, json_output)


def write_directory_translation_results(
    batch: DirectoryTranslationResult,
    cfg: TranslationConfig,
) -> None:
    for result in batch.files:
        if result.output_path is not None and not result.skipped:
            write_translation_result(result, result.output_path, cfg)


def refresh_directory_state(
    batch: DirectoryTranslationResult,
    *,
    source_root: Path,
    output_root: Path,
    runtime_sha256: str | None,
) -> None:
    from j2py.state import entry_from_result, load_state, save_state, source_key, stale_outputs

    previous_entries = load_state(output_root)
    entries = {}
    for result in batch.files:
        key = source_key(result.source_path, source_root)
        if result.skipped and key in previous_entries:
            entries[key] = previous_entries[key]
        else:
            entries[key] = entry_from_result(
                result,
                source_root=source_root,
                output_root=output_root,
            )
    active = {output_root / entry.output_path for entry in entries.values()}
    save_state(
        output_root,
        entries,
        stale=stale_outputs(output_root, active),
        runtime_sha256=runtime_sha256,
    )


def write_review_report(path: Path, results: list[TranslationResult]) -> None:
    from j2py.cli.output import result_payload

    file_payloads = [result_payload(result) for result in results]
    payload = {
        "files": [
            {
                "file": item["file"],
                "output": item["output"],
                "llm_review_ran": item["llm_review_ran"],
                "llm_review_findings": item["llm_review_findings"],
                "llm_review_error": item["llm_review_error"],
            }
            for item in file_payloads
        ]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _translate_dir(
    source: Path,
    output: Path,
    cfg: TranslationConfig,
    llm: bool,
    model: str | None,
    llm_provider: LLMProvider,
    llm_review: bool,
    llm_review_scope: LlmReviewScope,
    validate: bool,
    validation_tier: ValidationTier,
    dry_run: bool,
    report: Path | None,
    dashboard: Path | None,
    review_report: Path | None,
    incremental: bool,
    overwrite_edits: bool,
    remove_stale: str | None,
    workers: int | None,
    llm_concurrency: int | None,
    json_output: bool,
) -> None:
    from j2py.pipeline import translate_directory

    java_files = sorted(source.rglob("*.java"))
    if not java_files and not incremental:
        console.print("[yellow]No .java files found.[/yellow]")
        return

    batch = translate_directory(
        source,
        output,
        cfg=cfg,
        use_llm=llm,
        model=model,
        llm_provider=llm_provider,
        llm_review=llm_review,
        llm_review_scope=llm_review_scope,
        validate=validate,
        validation_tier=validation_tier,
        validation_use_mypy_daemon=True if cfg.validation_use_mypy_daemon else None,
        workers=workers or cfg.workers,
        llm_concurrency=llm_concurrency or cfg.llm_concurrency,
        incremental=incremental,
    )
    from j2py.state import stale_outputs, stale_status

    active = {r.output_path for r in batch.files if r.output_path is not None}
    stale = stale_outputs(output, active) if incremental else {}
    statuses = {key: stale_status(output, key, digest) for key, digest in stale.items()}
    if incremental:
        _check_incremental_reports(
            output,
            active | {output / key for key in stale},
            (review_report,) if dry_run else (report, dashboard, review_report),
            dry_run=dry_run,
            json_output=json_output,
        )
    if remove_stale is not None and statuses.get(remove_stale) != "clean":
        message = "Removal requires a clean, previously generated stale Python path."
        typer.echo(
            json.dumps({"error": message, "stale_outputs": statuses}) if json_output else message
        )
        raise typer.Exit(code=1)
    if not dry_run:
        runtime = check_incremental_outputs(
            batch,
            source,
            output,
            protect_edits=incremental and not overwrite_edits,
            emit_wiring_metadata=cfg.emit_wiring_metadata,
            json_output=json_output,
        )
    if json_output:
        payload = directory_payload(batch)
        if incremental:
            payload["stale_outputs"] = statuses
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for key, status in statuses.items():
            typer.echo(f"Stale output ({status}): {key}")
        console.print("[bold]Translation order:[/bold]")
        for index, path in enumerate(batch.order, start=1):
            console.print(f"  {index}. {path.relative_to(source)}")
        for warning in batch.warnings:
            console.print(f"[yellow]Warning:[/yellow] {warning}")
        if incremental:
            console.print(
                f"[dim]{batch.skipped_count} files skipped, "
                f"{batch.translated_count} re-translated[/dim]",
            )

    if not dry_run:
        output.mkdir(parents=True, exist_ok=True)
        runtime.write(output, quiet=json_output)

    if json_output:
        if not dry_run:
            write_directory_translation_results(batch, cfg)
    else:
        with Progress(
            SpinnerColumn(), TextColumn("{task.description}"), console=console
        ) as progress:
            task = progress.add_task("Writing...", total=len(batch.files))
            for result in batch.files:
                progress.update(task, description=f"[cyan]{result.source_path.name}[/cyan]")
                print_result_summary(result)
                if dry_run:
                    console.print(f"\n[bold]{result.source_path}[/bold]")
                    console.print(result.python_source)
                elif result.output_path is not None and not result.skipped:
                    write_translation_result(result, result.output_path, cfg)
                progress.advance(task)

    if not dry_run:
        if remove_stale is not None and not any(
            result_has_blocking_issues(r, validate=validate) for r in batch.files
        ):
            if stale_status(output, remove_stale, stale[remove_stale]) != "clean":
                typer.echo("Stale file changed during translation. Removal cancelled.", err=True)
                raise typer.Exit(code=1)
            (output / remove_stale).unlink()
        refresh_directory_state(
            batch, source_root=source, output_root=output, runtime_sha256=runtime.digest
        )
        if report is not None:
            from j2py.reporting.report import write_translation_report

            write_translation_report(report, batch.files)
            if not json_output:
                console.print(f"[green]Report:[/green] {report}")
        if dashboard is not None:
            from j2py.reporting.report import write_dashboard_for_results

            write_dashboard_for_results(
                dashboard,
                batch.files,
                source_root=source,
                output_root=output,
            )
            if not json_output:
                console.print(f"[green]Dashboard:[/green] {dashboard}")
        if review_report is not None:
            write_review_report(review_report, batch.files)
            if not json_output:
                console.print(f"[green]Review report:[/green] {review_report}")
    elif review_report is not None:
        write_review_report(review_report, batch.files)

    if not json_output:
        console.print(f"[green]Done.[/green] {len(batch.files)} files → {output}")
    failures = [
        result for result in batch.files if result_has_blocking_issues(result, validate=validate)
    ]
    if failures:
        console.print("[yellow]Translation verification failures:[/yellow]")
        for result in failures:
            console.print(f"  {result.source_path}")
            if result.validation is not None:
                print_validation(result.validation)
            if result.structural_verification is not None:
                print_structural_verification(result.structural_verification)
        raise typer.Exit(code=1)
