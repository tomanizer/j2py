"""Top-level translation pipeline: Java file → Python source."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import threading
import warnings
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Literal, TypeVar, cast

import networkx as nx

from j2py.analyze.graph import build_dependency_graph, translation_order
from j2py.analyze.symbols import FileSymbols, extract_symbols
from j2py.config.loader import TranslationConfig
from j2py.llm.review import LlmReviewFinding
from j2py.parse.java_ast import ParsedFile, parse_file
from j2py.state import StateEntry, output_key, safe_output, source_key
from j2py.translate.diagnostics import TranslationDiagnostic, TranslationDiagnostics
from j2py.validate.checks import (
    ValidationResult,
    ValidationTier,
    validate_directory,
    validate_source,
)
from j2py.verify.structure import StructuralVerificationResult, verify_structure
from j2py.wiring_contract import (
    WIRING_METADATA_SCHEMA_VERSION,
    WiringElement,
    WiringElementKind,
    WiringSidecar,
)

PARSE_ERROR_LLM_SKIP_MSG = "Java parse errors detected; skipping LLM completion"
LLM_REPAIR_RETRY_LIMIT = 2
LLMProvider = Literal["anthropic", "gemini", "openai"]
LlmReviewScope = Literal["all", "warnings", "low-confidence"]
SEMANTIC_WARNING_CONFIDENCE_CAP = 0.99
REVIEW_REQUIRED_CONFIDENCE_CAP = 0.79
LOW_CONFIDENCE_REVIEW_THRESHOLD = 0.8
_LlmResult = TypeVar("_LlmResult")


@dataclass
class TranslationResult:
    source_path: Path
    python_source: str
    used_llm: bool = False
    confidence: float = 1.0  # user-facing review confidence; raw coverage is diagnostics.coverage
    parse_ok: bool = True
    output_path: Path | None = None
    diagnostics: TranslationDiagnostics | None = None
    validation: ValidationResult | None = None
    structural_verification: StructuralVerificationResult | None = None
    llm_review_ran: bool = False
    llm_review_findings: list[LlmReviewFinding] = field(default_factory=list)
    llm_review_error: str | None = None
    skipped: bool = False
    input_fingerprint: str | None = None
    source_sha256: str | None = None
    source_loc: int | None = None
    validation_context: str | None = None


@dataclass
class DirectoryTranslationResult:
    source_root: Path
    output_root: Path
    files: list[TranslationResult]
    order: list[Path]
    warnings: list[str]
    skipped_count: int = 0
    translated_count: int = 0


def wiring_metadata_sidecar_path(output_path: Path) -> Path:
    return output_path.with_suffix(".wiring.json")


def wiring_metadata_payload(result: TranslationResult) -> dict[str, object] | None:
    if result.output_path is None or result.diagnostics is None:
        return None
    records = result.diagnostics.framework_metadata
    if not records:
        return None
    sidecar = WiringSidecar(
        schema_version=WIRING_METADATA_SCHEMA_VERSION,
        source=str(result.source_path),
        output=str(result.output_path),
        elements=[
            WiringElement(
                plugin=record.plugin,
                kind=cast(WiringElementKind, record.kind),
                java_name=record.java_name,
                python_name=record.python_name,
                annotations=[
                    {
                        "name": annotation.name,
                        "simple_name": annotation.simple_name,
                        "values": dict(annotation.values),
                    }
                    for annotation in record.annotations
                ],
                metadata=dict(record.metadata),
            )
            for record in records
        ],
    )
    return sidecar.model_dump(mode="json")


def write_wiring_metadata_sidecar(result: TranslationResult) -> Path | None:
    payload = wiring_metadata_payload(result)
    if result.output_path is None:
        return None
    sidecar = wiring_metadata_sidecar_path(result.output_path)
    if payload is None:
        if sidecar.exists():
            sidecar.unlink()
        return None
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return sidecar


def translate_file(
    path: Path,
    *,
    cfg: TranslationConfig,
    use_llm: bool = True,
    model: str | None = None,
    llm_provider: LLMProvider | None = None,
    llm_review: bool = False,
    llm_review_scope: LlmReviewScope = "all",
    validate: bool = True,
    validation_tier: ValidationTier = "full",
    validation_use_mypy_daemon: bool | None = None,
) -> TranslationResult:
    """Full pipeline: parse → analyse → rule-translate → (optionally) LLM-complete."""
    parsed = parse_file(path)
    symbols = extract_symbols(parsed)
    effective_model, effective_provider = _resolve_llm_runtime(cfg, model, llm_provider)
    return _translate_parsed_file(
        path,
        parsed=parsed,
        symbols=symbols,
        cfg=cfg,
        use_llm=use_llm,
        model=effective_model,
        llm_provider=effective_provider,
        llm_review=llm_review,
        llm_review_scope=llm_review_scope,
        validate=validate,
        validation_tier=validation_tier,
        validation_use_mypy_daemon=_effective_validation_daemon(
            cfg,
            validation_use_mypy_daemon,
        ),
        validation_path=path.with_suffix(".py"),
    )


def _translate_parsed_file(
    path: Path,
    *,
    parsed: ParsedFile,
    symbols: FileSymbols,
    cfg: TranslationConfig,
    use_llm: bool,
    model: str | None,
    llm_provider: LLMProvider,
    llm_review: bool,
    llm_review_scope: LlmReviewScope,
    validate: bool,
    validation_tier: ValidationTier,
    validation_use_mypy_daemon: bool | None,
    validation_path: Path,
    sibling_signatures: dict[str, str] | None = None,
    llm_semaphore: threading.Semaphore | None = None,
    llm_prevalidation: ValidationTier = "full",
) -> TranslationResult:
    """Translate a file using already-parsed AST and symbols."""
    parse_ok = not parsed.has_errors

    # Layer 1: rule-based skeleton translation
    from j2py.translate.skeleton import translate_skeleton_with_diagnostics

    skeleton_result = translate_skeleton_with_diagnostics(parsed, symbols, cfg)
    skeleton = skeleton_result.source
    coverage = skeleton_result.coverage

    # Layer 2: LLM fires when rule layer is incomplete OR skeleton fails syntax/type checks.
    # Coverage < 1.0 means the rule layer left gaps; coverage == 1.0 means it translated
    # every construct but may still have produced semantically invalid output (e.g. undefined
    # names from Java constructs the rules don't fully understand).  We pre-validate and
    # thread any errors into the LLM call as validation_feedback so the provider can fix them.
    # Ruff lint failures alone do not trigger the LLM — only syntax and type errors do.
    validation_feedback = ""
    should_use_llm = False
    skeleton_pre_validation: ValidationResult | None = None
    if use_llm and parse_ok:
        if coverage < 1.0:
            should_use_llm = True
            skeleton_pre_validation = (
                validate_source(
                    skeleton,
                    path.with_suffix(".py"),
                    tier=llm_prevalidation,
                    use_mypy_daemon=validation_use_mypy_daemon,
                )
                if llm_prevalidation == "full"
                else None
            )
        else:
            if llm_prevalidation == "full":
                pre = validate_source(
                    skeleton,
                    path.with_suffix(".py"),
                    tier=llm_prevalidation,
                    use_mypy_daemon=validation_use_mypy_daemon,
                )
                skeleton_pre_validation = pre
                if not (pre.syntax_ok and pre.mypy_ok):
                    should_use_llm = True
                    validation_feedback = "\n".join(pre.syntax_errors + pre.mypy_errors)
            else:
                syntax_errors = _syntax_errors(skeleton, filename=validation_path.name)
                if syntax_errors:
                    should_use_llm = True
                    validation_feedback = "\n".join(syntax_errors)

    if should_use_llm:
        from j2py.llm.client import resolve_model, translate_with_llm
        from j2py.llm.usage import bind_usage_source_path, reset_usage_source_path

        java_source = path.read_text()
        context = _project_context(symbols, sibling_signatures=sibling_signatures)
        diagnostics_context = _diagnostics_context(skeleton_result.diagnostics)
        config_fingerprint = _config_fingerprint(cfg)

        usage_token = bind_usage_source_path(path)
        try:
            python_source = _call_llm(
                translate_with_llm,
                llm_semaphore=llm_semaphore,
                java_source=java_source,
                partial_python=skeleton,
                context=context,
                diagnostics=diagnostics_context,
                validation_feedback=validation_feedback,
                previous_python="",
                config_fingerprint=config_fingerprint,
                model=model,
                provider=llm_provider,
                base_url=cfg.llm_base_url,
            )
            used_llm = True
            validation = (
                validate_source(
                    python_source,
                    validation_path,
                    tier=validation_tier,
                    use_mypy_daemon=validation_use_mypy_daemon,
                )
                if validate
                else None
            )
            structural_verification = verify_structure(symbols, python_source)
            for _ in range(LLM_REPAIR_RETRY_LIMIT):
                feedback = _post_llm_feedback(validation, structural_verification)
                if not feedback:
                    break
                previous_python = python_source
                python_source = _call_llm(
                    translate_with_llm,
                    llm_semaphore=llm_semaphore,
                    java_source=java_source,
                    partial_python=skeleton,
                    context=context,
                    diagnostics=diagnostics_context,
                    validation_feedback=feedback,
                    previous_python=previous_python,
                    config_fingerprint=config_fingerprint,
                    model=model,
                    provider=llm_provider,
                    base_url=cfg.llm_base_url,
                )
                validation = (
                    validate_source(
                        python_source,
                        validation_path,
                        tier=validation_tier,
                        use_mypy_daemon=validation_use_mypy_daemon,
                    )
                    if validate
                    else None
                )
                structural_verification = verify_structure(symbols, python_source)
        finally:
            reset_usage_source_path(usage_token)
        from j2py.llm.harvest import record_llm_repair

        record_llm_repair(
            source_path=path,
            java_source=java_source,
            skeleton=skeleton,
            final_python=python_source,
            model=resolve_model(llm_provider, model, cfg.llm_base_url),
            coverage=coverage,
            diagnostics=skeleton_result.diagnostics,
            pre_validation=skeleton_pre_validation,
            structural_verification=None,
            repo_root=_repo_root_for_harvest(path),
        )
    else:
        python_source = skeleton
        used_llm = False
        validation = (
            validate_source(
                python_source,
                validation_path,
                tier=validation_tier,
                use_mypy_daemon=validation_use_mypy_daemon,
            )
            if validate
            else None
        )
        structural_verification = None

    confidence = _surface_confidence(
        rule_coverage=coverage,
        parse_ok=parse_ok,
        diagnostics=skeleton_result.diagnostics,
        validation=validation,
        structural_verification=structural_verification,
    )

    result = TranslationResult(
        source_path=path,
        python_source=python_source,
        used_llm=used_llm,
        confidence=confidence,
        parse_ok=parse_ok,
        diagnostics=skeleton_result.diagnostics,
        validation=validation,
        structural_verification=structural_verification,
    )
    if llm_review and _review_scope_matches(result, llm_review_scope):
        _apply_llm_review(
            result,
            symbols=symbols,
            cfg=cfg,
            model=model,
            llm_provider=llm_provider,
            validation_path=validation_path,
            sibling_signatures=sibling_signatures,
            llm_semaphore=llm_semaphore,
        )
    return result


def _call_llm(
    translate_with_llm: Callable[..., _LlmResult],
    *,
    llm_semaphore: threading.Semaphore | None,
    **kwargs: object,
) -> _LlmResult:
    if llm_semaphore is None:
        return translate_with_llm(**kwargs)
    with llm_semaphore:
        return translate_with_llm(**kwargs)


def _apply_llm_review(
    result: TranslationResult,
    *,
    symbols: FileSymbols,
    cfg: TranslationConfig,
    model: str | None,
    llm_provider: LLMProvider,
    validation_path: Path,
    sibling_signatures: dict[str, str] | None,
    llm_semaphore: threading.Semaphore | None,
) -> None:
    from j2py.llm.client import review_translation_with_llm

    result.llm_review_ran = True
    try:
        output_path = result.output_path or validation_path
        result.llm_review_findings = _call_llm(
            review_translation_with_llm,
            llm_semaphore=llm_semaphore,
            java_source=result.source_path.read_text(encoding="utf-8"),
            python_source=result.python_source,
            context=_project_context(symbols, sibling_signatures=sibling_signatures),
            diagnostics=_review_diagnostics_context(result.diagnostics),
            validation_summary=_validation_summary(result.validation),
            structural_summary=_structural_summary(result.structural_verification),
            source_path=_review_path_label(result.source_path),
            output_path=_review_path_label(output_path),
            config_fingerprint=_config_fingerprint(cfg),
            model=model,
            provider=llm_provider,
            base_url=cfg.llm_base_url,
        )
        result.llm_review_error = None
    except Exception as exc:
        result.llm_review_findings = []
        result.llm_review_error = str(exc)


def _review_path_label(path: Path) -> str:
    if not path.is_absolute():
        return str(path)
    cwd = Path.cwd()
    if path.is_relative_to(cwd):
        return str(path.relative_to(cwd))
    return path.name


def _review_scope_matches(result: TranslationResult, scope: LlmReviewScope) -> bool:
    if scope == "all":
        return True
    if scope == "low-confidence":
        return result.confidence < LOW_CONFIDENCE_REVIEW_THRESHOLD
    if scope == "warnings":
        diagnostics = result.diagnostics
        has_diagnostics = diagnostics is not None and (
            bool(diagnostics.unhandled)
            or bool(diagnostics.warnings)
            or bool(diagnostics.framework_metadata)
        )
        validation_failed = result.validation is not None and not result.validation.ok
        structural_failed = (
            result.structural_verification is not None and not result.structural_verification.ok
        )
        has_todos = "TODO(j2py)" in result.python_source or "__j2py_todo__" in result.python_source
        return (
            not result.parse_ok
            or has_diagnostics
            or validation_failed
            or structural_failed
            or has_todos
        )
    return False


def _surface_confidence(
    *,
    rule_coverage: float,
    parse_ok: bool,
    diagnostics: TranslationDiagnostics,
    validation: ValidationResult | None,
    structural_verification: StructuralVerificationResult | None,
) -> float:
    """Return the user-facing trust score, keeping raw node coverage on diagnostics."""
    if not parse_ok:
        return 0.0
    confidence = rule_coverage
    if diagnostics.semantic_warning_count:
        # Semantic warnings preserve raw coverage ordering, but they must never present
        # as perfect trust.
        confidence = min(confidence, SEMANTIC_WARNING_CONFIDENCE_CAP)
    if validation is not None and not validation.syntax_ok:
        # Syntactically invalid Python is never reviewable — confidence must be 0.
        return 0.0
    if validation is not None and validation.skipped_by_tier:
        confidence = min(confidence, REVIEW_REQUIRED_CONFIDENCE_CAP)
    if validation is not None and not validation.ok:
        confidence = min(confidence, REVIEW_REQUIRED_CONFIDENCE_CAP)
    if structural_verification is not None and not structural_verification.ok:
        confidence = min(confidence, REVIEW_REQUIRED_CONFIDENCE_CAP)
    return confidence


def _retained_checker_errors(
    tool: str, current: list[str], previous: list[str], passed: bool, skipped: str | None
) -> list[str]:
    if not previous and not passed and skipped is None:
        previous = [f"{tool} previously failed without usable diagnostics"]
    return [*current, *(error for error in previous if error not in current)]


def _validation_context(outputs: dict[Path, TranslationResult], output_root: Path) -> str:
    """Identify the full set of types visible to mypy, including reviewed edits."""
    from j2py.translate.runtime import runtime_module_source

    modules = sorted(
        (output_key(path, output_root), hashlib.sha256(r.python_source.encode()).hexdigest())
        for path, r in outputs.items()
    )
    runtime = hashlib.sha256(runtime_module_source().encode()).hexdigest()
    return hashlib.sha256(json.dumps((runtime, modules)).encode()).hexdigest()


def _refresh_result_validation(
    result: TranslationResult,
    validation: ValidationResult,
    *,
    previous: StateEntry | None,
    output_root: Path,
) -> None:
    """Update the checks and confidence without clearing failures on a skipped check."""
    old = result.validation if result.skipped else None
    # A translator upgrade can regenerate the very same file. An unavailable
    # checker supplies no evidence that its earlier failure has gone away.
    if (
        not result.skipped
        and validation.skipped_unavailable
        and previous is not None
        and previous.evidence
        and previous.output_path == output_key(validation.path, output_root)
        and previous.output_sha256
        == hashlib.sha256(result.python_source.encode("utf-8")).hexdigest()
        and previous.sha256 == result.source_sha256
    ):
        checks = previous.evidence.get("validation")
        if checks:
            old = ValidationResult(path=validation.path, **checks)
    if old is not None and old.syntax_ok:
        if validation.ruff_skipped_reason == "unavailable":
            validation.ruff_errors = _retained_checker_errors(
                "ruff",
                validation.ruff_errors,
                old.ruff_errors,
                old.ruff_ok,
                old.ruff_skipped_reason,
            )
        if validation.mypy_skipped_reason == "unavailable":
            validation.mypy_errors = _retained_checker_errors(
                "mypy",
                validation.mypy_errors,
                old.mypy_errors,
                old.mypy_ok,
                old.mypy_skipped_reason,
            )
    result.validation = validation
    if result.diagnostics is None:
        return
    confidence = _surface_confidence(
        rule_coverage=result.diagnostics.coverage,
        parse_ok=result.parse_ok,
        diagnostics=result.diagnostics,
        validation=result.validation,
        structural_verification=result.structural_verification,
    )
    # Rechecking a file supplies no new translation or review evidence.
    result.confidence = min(confidence, result.confidence) if result.skipped else confidence


def _syntax_errors(source: str, filename: str = "<string>") -> list[str]:
    try:
        ast.parse(source, filename=filename)
    except SyntaxError as error:
        return [f"SyntaxError: {error}"]
    return []


def _post_llm_feedback(
    validation: ValidationResult | None,
    structural_verification: StructuralVerificationResult,
    *,
    limit: int = 5,
) -> str:
    errors: list[str] = []
    if validation is not None:
        errors.extend(validation.syntax_errors)
        errors.extend(validation.ruff_errors)
        errors.extend(validation.mypy_errors)
    errors.extend(structural_verification.errors)
    selected = errors[:limit]
    if validation is not None:
        selected = _sanitize_feedback_paths(selected, validation.path)
    hints = _llm_repair_hints(selected)
    if hints:
        selected.append("Repair guidance:")
        selected.extend(hints)
    return "\n".join(selected)


def _sanitize_feedback_paths(errors: list[str], path: Path) -> list[str]:
    """Replace environment-specific validation paths before they reach LLM caching."""
    path_str = str(path)
    if not path_str or path_str == path.name:
        return errors
    return [error.replace(path_str, path.name) for error in errors]


def _llm_repair_hints(errors: list[str]) -> list[str]:
    """Return targeted prompt hints for common validation failures."""
    joined = "\n".join(errors)
    hints: list[str] = []
    if "unused-ignore" in joined:
        hints.append(
            "- Remove unused # type: ignore comments; prefer typed placeholders or "
            "direct annotations that pass mypy.",
        )
    if "overload-cannot-match" in joined or "will never be matched" in joined:
        hints.append(
            "- Fix unreachable overloads: do not put an object/Any overload before a "
            "narrower overload. For unresolved Java types, create nominal local "
            "placeholder classes so overload signatures stay distinct, or collapse "
            "to a single implementation signature.",
        )
    if "Missing type arguments for generic type" in joined:
        hints.append(
            "- Add explicit type arguments to bare generic containers, for example "
            "tuple[object, ...], list[object], or dict[str, object].",
        )
    if any(prefix in joined for prefix in ("javax.", "jakarta.", "org.", "com.", "net.")):
        hints.append(
            "- Do not import unresolved Java packages. Replace Java platform/framework "
            "types with local TODO(j2py) placeholder classes or Protocols.",
        )
    return hints


def translate_directory(
    source_root: Path,
    output_root: Path,
    *,
    cfg: TranslationConfig,
    use_llm: bool = True,
    model: str | None = None,
    llm_provider: LLMProvider | None = None,
    llm_review: bool = False,
    llm_review_scope: LlmReviewScope = "all",
    validate: bool = True,
    validation_tier: ValidationTier = "full",
    validation_use_mypy_daemon: bool | None = None,
    workers: int | None = None,
    llm_concurrency: int | None = None,
    incremental: bool = False,
) -> DirectoryTranslationResult:
    """Translate a directory using dependency order and package-relative outputs."""
    effective_model, effective_provider = _resolve_llm_runtime(cfg, model, llm_provider)
    effective_validation_use_mypy_daemon = _effective_validation_daemon(
        cfg,
        validation_use_mypy_daemon,
    )
    from j2py import __version__

    # Only persist a digest. Configuration may include private endpoint details.
    inputs = (
        __version__,
        _translator_fingerprint(Path(__file__).parent),
        _config_fingerprint(cfg),
        WIRING_METADATA_SCHEMA_VERSION if cfg.emit_wiring_metadata else None,
        use_llm,
        effective_model,
        effective_provider,
        os.environ.get("OPENAI_BASE_URL")
        if effective_provider == "openai" and cfg.llm_base_url is None
        else None,
        llm_review,
        llm_review_scope,
        validate,
        validation_tier,
    )
    fingerprint = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    java_files = sorted(source_root.rglob("*.java"))
    effective_workers = workers if workers is not None else min(8, os.cpu_count() or 1)
    effective_workers = max(1, effective_workers)

    with ThreadPoolExecutor(max_workers=effective_workers) as pool:
        parsed_and_symbols = list(pool.map(_parse_and_extract_symbols, java_files))

        parsed_by_path = {path: parsed for path, parsed, _symbols in parsed_and_symbols}
        all_symbols = [symbols for _path, _parsed, symbols in parsed_and_symbols]
        symbols_by_path = {symbols.path: symbols for symbols in all_symbols}
        graph = build_dependency_graph(all_symbols)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            ordered = [Path(path) for path in translation_order(graph)]

        if not ordered:
            ordered = java_files

        effective_llm_concurrency = (
            llm_concurrency if llm_concurrency is not None else min(4, effective_workers)
        )
        llm_semaphore = threading.Semaphore(max(1, effective_llm_concurrency))
        previous_state: dict[str, StateEntry] = {}
        if incremental:
            from j2py.state import load_state

            previous_state = load_state(output_root)
        skip_entries = (
            _incremental_skip_entries(
                java_files,
                source_root=source_root,
                output_root=output_root,
                symbols_by_path=symbols_by_path,
                graph=graph,
                parsed_by_path=parsed_by_path,
                previous=previous_state,
                fingerprint=fingerprint,
            )
            if incremental
            else {}
        )

        results = _translate_dependency_scheduled_paths(
            ordered,
            graph=graph,
            skip_entries=skip_entries,
            source_root=source_root,
            output_root=output_root,
            symbols_by_path=symbols_by_path,
            parsed_by_path=parsed_by_path,
            cfg=cfg,
            use_llm=use_llm,
            model=effective_model,
            llm_provider=effective_provider,
            llm_review=llm_review,
            llm_review_scope=llm_review_scope,
            validate_for_review=validate and llm_review,
            pool=pool,
            validation_use_mypy_daemon=effective_validation_use_mypy_daemon,
            llm_semaphore=llm_semaphore,
        )

    # A watch edit can arrive during translation. Pin the state to the snapshot
    # used for this batch so the next pass still notices the edit.
    for result in results:
        result.input_fingerprint = fingerprint
        snapshot = parsed_by_path[result.source_path]
        result.source_sha256 = snapshot.source_sha256
        result.source_loc = len(snapshot.source.splitlines())

    if validate:
        outputs = {r.output_path: r for r in results if r.output_path is not None}
        # A helper-only update or a reviewed edit can change a caller's type
        # checks without changing the Java or requiring another translation.
        context = _validation_context(outputs, output_root) if validation_tier == "full" else None
        targets = {}
        for path, result in outputs.items():
            result.validation_context = context
            if not result.skipped or (
                result.validation is not None
                and skip_entries[result.source_path].needs_validation_refresh(context)
            ):
                targets[path] = result
        # A full check needs the same import context as a clean translation.
        # With --ignore-missing-imports, an omitted sibling can silently turn
        # its return type into Any. Only targets receive new evidence.
        staged = outputs if targets and validation_tier == "full" else targets
        validation_results = validate_directory(
            {path: r.python_source for path, r in staged.items()},
            output_root=output_root,
            tier=validation_tier,
            use_mypy_daemon=effective_validation_use_mypy_daemon,
        )
        # A syntactically invalid sibling cannot be staged. Don't certify its
        # dependants based on an incomplete set of types.
        blocked: set[str] = set()
        if validation_tier == "full":
            for path, checks in validation_results.items():
                if not checks.syntax_ok:
                    blocked.update(nx.ancestors(graph, str(staged[path].source_path)))
        for path, result in targets.items():
            checks = validation_results[path]
            if checks.syntax_ok and str(result.source_path) in blocked:
                checks.block_dependency()
            _refresh_result_validation(
                result,
                checks,
                previous=previous_state.get(source_key(result.source_path, source_root)),
                output_root=output_root,
            )

    graph_warnings = [str(warning.message) for warning in caught]
    parse_warnings = [
        f"{result.source_path}: {PARSE_ERROR_LLM_SKIP_MSG}"
        for result in results
        if not result.parse_ok
    ]

    return DirectoryTranslationResult(
        source_root=source_root,
        output_root=output_root,
        files=results,
        order=ordered,
        warnings=graph_warnings + parse_warnings,
        skipped_count=sum(1 for result in results if result.skipped),
        translated_count=sum(1 for result in results if not result.skipped),
    )


def _parse_and_extract_symbols(path: Path) -> tuple[Path, ParsedFile, FileSymbols]:
    parsed = parse_file(path)
    return path, parsed, extract_symbols(parsed)


def _resolve_llm_runtime(
    cfg: TranslationConfig,
    model: str | None,
    llm_provider: LLMProvider | None,
) -> tuple[str | None, LLMProvider]:
    provider = llm_provider or cfg.llm_provider or "anthropic"
    effective_model = model if model is not None else cfg.model
    return effective_model, provider


def _effective_validation_daemon(
    cfg: TranslationConfig,
    override: bool | None,
) -> bool | None:
    if override is not None:
        return override
    return True if cfg.validation_use_mypy_daemon else None


def _translate_dependency_scheduled_paths(
    ordered: list[Path],
    *,
    graph: nx.DiGraph,
    skip_entries: dict[Path, StateEntry],
    source_root: Path,
    output_root: Path,
    symbols_by_path: dict[Path, FileSymbols],
    parsed_by_path: dict[Path, ParsedFile],
    cfg: TranslationConfig,
    use_llm: bool,
    model: str | None,
    llm_provider: LLMProvider,
    llm_review: bool,
    llm_review_scope: LlmReviewScope,
    validate_for_review: bool,
    pool: ThreadPoolExecutor,
    validation_use_mypy_daemon: bool | None,
    llm_semaphore: threading.Semaphore,
) -> list[TranslationResult]:
    ordered_index = {path: index for index, path in enumerate(ordered)}
    ordered_set = set(ordered)
    dependencies_by_path = {path: _dependencies_for(path, graph) & ordered_set for path in ordered}
    dependents_by_path: dict[Path, list[Path]] = {path: [] for path in ordered}
    for path, dependencies in dependencies_by_path.items():
        for dependency in dependencies:
            dependents_by_path.setdefault(dependency, []).append(path)
    for dependents in dependents_by_path.values():
        dependents.sort(key=ordered_index.__getitem__)

    unmet_counts = {path: len(dependencies) for path, dependencies in dependencies_by_path.items()}
    pending = set(ordered)
    ready: deque[Path] = deque(path for path in ordered if unmet_counts[path] == 0)
    futures: dict[Future[TranslationResult], Path] = {}
    results_by_path: dict[Path, TranslationResult] = {}
    sibling_signatures: dict[str, dict[str, str]] = {}

    def skipped_result(path: Path) -> TranslationResult:
        symbols = symbols_by_path[path]
        output_path = output_root / _output_relative_path(path, symbols.package, source_root)
        entry = skip_entries[path]
        evidence = entry.evidence
        assert evidence is not None
        output_bytes = output_path.read_bytes()
        # A reviewer may have edited Python without changing Java. Only the
        # rule diagnostics describe the Java source independently of that edit.
        original = entry.output_sha256 == hashlib.sha256(output_bytes).hexdigest()
        checks = evidence["validation"] if original else None
        structure = evidence["structure"] if original else None
        return TranslationResult(
            source_path=path,
            python_source=output_bytes.decode("utf-8"),
            parse_ok=evidence["parse_ok"],
            diagnostics=TranslationDiagnostics(
                cached_handled_count=evidence["handled"],
                warnings=[TranslationDiagnostic(**w) for w in evidence["warnings"]],
                unhandled=[TranslationDiagnostic(**u) for u in evidence["unhandled"]],
            ),
            validation=ValidationResult(path=output_path, **checks) if checks else None,
            structural_verification=StructuralVerificationResult(**structure)
            if structure
            else None,
            llm_review_ran=original and entry.llm_review_ran,
            llm_review_error=entry.llm_review_error if original else None,
            llm_review_findings=[LlmReviewFinding(**f) for f in evidence["findings"]]
            if original
            else [],
            used_llm=entry.used_llm,
            confidence=entry.confidence,
            output_path=output_path,
            skipped=True,
        )

    def translate_one(
        path: Path,
        direct_sibling_signatures: dict[str, str],
    ) -> TranslationResult:
        symbols = symbols_by_path[path]
        output_path = output_root / _output_relative_path(path, symbols.package, source_root)
        result = _translate_parsed_file(
            path,
            parsed=parsed_by_path[path],
            symbols=symbols,
            cfg=cfg,
            use_llm=use_llm,
            model=model,
            llm_provider=llm_provider,
            llm_review=llm_review,
            llm_review_scope=llm_review_scope,
            validate=validate_for_review,
            validation_tier="full",
            validation_use_mypy_daemon=validation_use_mypy_daemon,
            validation_path=output_path,
            sibling_signatures=direct_sibling_signatures,
            llm_semaphore=llm_semaphore,
            llm_prevalidation="syntax",
        )
        result.output_path = output_path
        return result

    def complete(path: Path, result: TranslationResult) -> None:
        results_by_path[path] = result
        symbols = symbols_by_path[path]
        sibling_signatures.setdefault(symbols.package, {}).update(
            _extract_python_signatures(result.python_source)
        )
        for dependent in dependents_by_path.get(path, []):
            if dependent not in pending:
                continue
            unmet_counts[dependent] -= 1
            if unmet_counts[dependent] == 0:
                ready.append(dependent)

    def start(path: Path) -> None:
        pending.remove(path)
        if path in skip_entries:
            complete(path, skipped_result(path))
            return
        symbols = symbols_by_path[path]
        direct_sibling_signatures = _direct_import_signatures(symbols, sibling_signatures)
        futures[pool.submit(translate_one, path, direct_sibling_signatures)] = path

    while pending or futures or ready:
        while ready:
            start(ready.popleft())

        if futures:
            done, _pending_futures = wait(futures, return_when=FIRST_COMPLETED)
            for future in sorted(done, key=lambda item: ordered_index[futures[item]]):
                path = futures.pop(future)
                complete(path, future.result())
            continue

        if pending:
            # Break dependency cycles the same way the old wave scheduler did: release
            # the next path in dependency order when no acyclic work can make progress.
            ready.append(next(path for path in ordered if path in pending))

    return [results_by_path[path] for path in ordered]


def _dependencies_for(path: Path, graph: nx.DiGraph) -> set[Path]:
    if str(path) not in graph:
        return set()
    return {Path(item) for item in graph.successors(str(path))}


def _incremental_skip_entries(
    java_files: list[Path],
    *,
    source_root: Path,
    output_root: Path,
    symbols_by_path: dict[Path, FileSymbols],
    graph: nx.DiGraph,
    parsed_by_path: dict[Path, ParsedFile],
    previous: dict[str, StateEntry],
    fingerprint: str,
) -> dict[Path, StateEntry]:
    unchanged: dict[Path, StateEntry] = {}
    for path in java_files:
        symbols = symbols_by_path[path]
        output_path = output_root / _output_relative_path(path, symbols.package, source_root)
        entry = previous.get(source_key(path, source_root))
        if (
            entry is None
            or not entry.evidence
            or entry.input_fingerprint != fingerprint
            or entry.output_path != output_key(output_path, output_root)
            or not safe_output(output_path, output_root)
            or not output_path.exists()
        ):
            continue
        if entry.sha256 == parsed_by_path[path].source_sha256:
            unchanged[path] = entry
    changed = set(java_files) - set(unchanged)
    invalidated = set(changed)
    for path in changed:
        if str(path) in graph:
            invalidated.update(Path(item) for item in nx.ancestors(graph, str(path)))
    return {path: entry for path, entry in unchanged.items() if path not in invalidated}


def _output_relative_path(path: Path, package: str, source_root: Path) -> Path:
    if package:
        return Path(*package.split(".")) / path.with_suffix(".py").name
    return path.relative_to(source_root).with_suffix(".py")


def _project_context(
    symbols: FileSymbols,
    *,
    sibling_signatures: dict[str, str] | None = None,
) -> str:
    imports = "\n".join(f"- {item}" for item in symbols.imports) or "- <none>"
    classes = "\n".join(f"- {item.name}" for item in symbols.classes) or "- <none>"
    parts = [
        f"package: {symbols.package or '<default>'}",
        f"imports:\n{imports}",
        f"classes:\n{classes}",
    ]
    if sibling_signatures:
        sibling_context = "\n".join(
            f"- {name}: {signature}" for name, signature in sorted(sibling_signatures.items())
        )
        parts.append(f"Already-translated sibling classes:\n{sibling_context}")
    return "\n".join(parts)


def _direct_import_signatures(
    symbols: FileSymbols,
    sibling_signatures: dict[str, dict[str, str]],
) -> dict[str, str]:
    result = dict(sibling_signatures.get(symbols.package, {}))
    for item in symbols.imports:
        if item in sibling_signatures:
            result.update(sibling_signatures[item])
            continue
        package, _, class_name = item.rpartition(".")
        if package and class_name in sibling_signatures.get(package, {}):
            result[class_name] = sibling_signatures[package][class_name]
    return result


def _extract_python_signatures(python_source: str) -> dict[str, str]:
    try:
        tree = ast.parse(python_source)
    except SyntaxError:
        return {}
    return {
        node.name: _class_signature(node) for node in tree.body if isinstance(node, ast.ClassDef)
    }


def _class_signature(node: ast.ClassDef) -> str:
    fields = [
        item.target.id
        for item in node.body
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
    ]
    methods = [
        _function_signature(item)
        for item in node.body
        if isinstance(item, (ast.AsyncFunctionDef, ast.FunctionDef))
    ]
    parts = [f"class {node.name}"]
    if fields:
        parts.append(f"fields={fields}")
    if methods:
        parts.append(f"methods={methods}")
    return "; ".join(parts)


def _function_signature(node: ast.AsyncFunctionDef | ast.FunctionDef) -> str:
    arg_list: list[str] = []
    arg_list.extend(_argument_signature(arg) for arg in node.args.posonlyargs)
    arg_list.extend(_argument_signature(arg) for arg in node.args.args)
    if node.args.vararg:
        arg_list.append(f"*{_argument_signature(node.args.vararg)}")
    elif node.args.kwonlyargs:
        arg_list.append("*")
    arg_list.extend(_argument_signature(arg) for arg in node.args.kwonlyargs)
    if node.args.kwarg:
        arg_list.append(f"**{_argument_signature(node.args.kwarg)}")
    args = ", ".join(arg_list)
    signature = f"{node.name}({args})"
    if node.returns is not None:
        signature += f" -> {ast.unparse(node.returns)}"
    return signature


def _argument_signature(arg: ast.arg) -> str:
    if arg.annotation is None:
        return arg.arg
    return f"{arg.arg}: {ast.unparse(arg.annotation)}"


def _repo_root_for_harvest(source_path: Path) -> Path:
    for candidate in (source_path, *source_path.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return Path.cwd()


def _diagnostics_context(diagnostics: TranslationDiagnostics) -> str:
    if not diagnostics.unhandled:
        return "No unresolved rule-layer diagnostics."
    return "\n".join(
        f"- line {item.line}: {item.node_type}: {item.reason}: {item.text}"
        for item in diagnostics.unhandled
    )


def _review_diagnostics_context(diagnostics: TranslationDiagnostics | None) -> str:
    if diagnostics is None:
        return "No rule-layer diagnostics available."
    rows: list[str] = []
    rows.extend(
        f"- unhandled line {item.line}: {item.node_type}: {item.reason}: {item.text}"
        for item in diagnostics.unhandled
    )
    rows.extend(
        f"- semantic warning line {item.line}: {item.node_type}: {item.reason}: {item.text}"
        for item in diagnostics.warnings
    )
    rows.extend(
        f"- framework metadata {item.kind} {item.java_name}: plugin={item.plugin}"
        for item in diagnostics.framework_metadata
    )
    return "\n".join(rows) if rows else "No unresolved or warning diagnostics."


def _validation_summary(validation: ValidationResult | None) -> str:
    if validation is None:
        return "Validation was not run."
    if validation.ok:
        return "Validation passed."
    errors = validation.syntax_errors + validation.ruff_errors + validation.mypy_errors
    return "\n".join(errors) if errors else "Validation failed without captured errors."


def _structural_summary(verification: StructuralVerificationResult | None) -> str:
    if verification is None:
        return "Structural verification was not run."
    if verification.ok:
        return "Structural verification passed."
    return "\n".join(verification.errors)


@cache
def _translator_fingerprint(root: Path) -> str:
    """Identify the loaded build's rules once per process, including editable installs."""
    from j2py.state import sha256_file

    sources = [root / "pipeline.py", root / "framework.py"]
    for package in ("analyze", "config", "framework_plugins", "parse", "translate"):
        sources.extend((root / package).rglob("*.py"))
    # Only the copied implementation has a separate digest. The package
    # initializer also defines import lines that get written into callers.
    helper = root / "translate" / "runtime" / "j2py_runtime.py"
    entries = sorted(
        (source.relative_to(root).as_posix(), sha256_file(source))
        for source in sources
        if source != helper and not source.is_symlink() and source.is_file()
    )
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


def _config_fingerprint(cfg: TranslationConfig) -> str:
    payload_data = cfg.model_dump(mode="json", exclude={"framework_plugins"})
    # JSON serialisation of sets otherwise varies with the process hash seed.
    for name in ("drop_imports", "drop_annotations", "strip_modifiers"):
        payload_data[name] = sorted(payload_data[name])
    payload_data["framework_plugins"] = [plugin.name for plugin in cfg.framework_plugins]
    payload = json.dumps(payload_data, sort_keys=True)
    return payload
