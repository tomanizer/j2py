"""Persistent translation state for incremental runs and dashboards."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from j2py.pipeline import TranslationResult

# Older directory checks could lose a tool failure when its paths did not match.
VALIDATION_REVISION = "2"
STATE_FILE_NAME = ".j2py-state.json"
STATE_VERSION = "0.4.0"


@dataclass(frozen=True)
class StateEntry:
    source_path: str
    output_path: str
    sha256: str
    translated_at: str
    confidence: float
    used_llm: bool
    validation_ok: bool | None
    syntax_ok: bool | None
    mypy_ok: bool | None
    ruff_ok: bool | None
    todo_count: int
    unhandled_count: int
    loc: int
    llm_review_ran: bool = False
    llm_review_count: int = 0
    llm_review_error: str | None = None
    output_sha256: str | None = None
    input_fingerprint: str | None = None
    evidence: dict[str, Any] | None = None

    @property
    def semantic_warning_count(self) -> int | None:
        return len(self.evidence["warnings"]) if self.evidence else None

    @property
    def needs_validation_refresh(self) -> bool:
        if not self.evidence or self.evidence.get("validation_revision") == VALIDATION_REVISION:
            return False
        checks = self.evidence.get("validation")
        return checks is not None and checks.get("tier") != "syntax"


def state_path(output_root: Path) -> Path:
    return output_root / STATE_FILE_NAME


def source_key(path: Path, source_root: Path) -> str:
    try:
        return str(path.relative_to(source_root))
    except ValueError:
        return str(path)


def output_key(path: Path, output_root: Path) -> str:
    try:
        return str(path.relative_to(output_root))
    except ValueError:
        return str(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_state(output_root: Path) -> dict[str, StateEntry]:
    path = state_path(output_root)
    if not path.exists():
        return {}
    payload = json.loads(path.read_text())
    files = payload.get("files", {})
    if not isinstance(files, dict):
        return {}
    entries: dict[str, StateEntry] = {}
    for key, raw in files.items():
        if isinstance(raw, dict):
            entries[str(key)] = StateEntry(
                output_sha256=raw.get("output_sha256"),
                evidence=raw.get("evidence"),
                input_fingerprint=raw.get("input_fingerprint"),
                source_path=str(raw.get("source_path", key)),
                output_path=str(raw.get("output_path", "")),
                sha256=str(raw.get("sha256", "")),
                translated_at=str(raw.get("translated_at", "")),
                confidence=float(raw.get("confidence", 0.0)),
                used_llm=bool(raw.get("used_llm", False)),
                validation_ok=_optional_bool(raw.get("validation_ok")),
                syntax_ok=_optional_bool(raw.get("syntax_ok")),
                mypy_ok=_optional_bool(raw.get("mypy_ok")),
                ruff_ok=_optional_bool(raw.get("ruff_ok")),
                todo_count=int(raw.get("todo_count", 0)),
                unhandled_count=int(raw.get("unhandled_count", 0)),
                loc=int(raw.get("loc", 0)),
                llm_review_ran=bool(raw.get("llm_review_ran", False)),
                llm_review_count=int(raw.get("llm_review_count", 0)),
                llm_review_error=(
                    str(raw["llm_review_error"])
                    if raw.get("llm_review_error") is not None
                    else None
                ),
            )
    return entries


def stale_outputs(output_root: Path, active: set[Path]) -> dict[str, str | None]:
    """Retain old generation hashes separately from current dashboard entries."""
    path = state_path(output_root)
    if not path.exists():
        return {}
    payload = json.loads(path.read_text())
    previous = dict(payload.get("stale_outputs", {}))
    for entry in payload.get("files", {}).values():
        if isinstance(entry, dict) and entry.get("output_path"):
            previous[entry["output_path"]] = entry.get("output_sha256")
    # Compare actual aliases, including case-insensitive and hard-linked paths.
    current = {output_key(p, output_root) for p in active}
    identities = set()
    for output in active:
        if output.is_file():
            info = output.stat()
            identities.add((info.st_dev, info.st_ino))
    stale: dict[str, str | None] = {}
    for key, digest in previous.items():
        rel = Path(key)
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or rel.suffix != ".py"
            or str(rel) != key
            or key in current
            or rel.name == "j2py_runtime.py"
        ):
            continue
        candidate = output_root / rel
        if candidate.is_file():
            info = candidate.stat()
            if (info.st_dev, info.st_ino) not in identities:
                stale[key] = digest
    return stale


def stale_status(output_root: Path, key: str, digest: str | None) -> str:
    path = output_root / key
    if path.is_symlink() or path.resolve() != output_root.resolve() / key or not path.is_file():
        return "unsafe"
    if not digest:
        return "unknown"
    return "clean" if sha256_file(path) == digest else "edited"


def save_state(
    output_root: Path, entries: dict[str, StateEntry], *, stale: dict[str, str | None] | None = None
) -> None:
    output_root.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": STATE_VERSION,
        "stale_outputs": stale or {},
        "files": {key: _entry_to_json(entry) for key, entry in sorted(entries.items())},
    }
    state_path(output_root).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def entry_from_result(
    result: TranslationResult,
    *,
    source_root: Path,
    output_root: Path,
    previous: StateEntry | None = None,
) -> StateEntry:
    validation = result.validation
    diagnostics = result.diagnostics
    checks = asdict(validation) if validation else None
    if checks is not None:
        checks.pop("path")
        checks.pop("incomplete")  # Persist retry eligibility outside the checker payload.
    retry = validation and (validation.incomplete or validation.skipped_unavailable)
    revision = None if retry else VALIDATION_REVISION
    if result.skipped and previous is not None:
        if validation is None or not previous.needs_validation_refresh:
            return previous
        # Only validation changed. Keep the original generation and review provenance.
        assert previous.evidence is not None
        return replace(
            previous,
            evidence={
                **previous.evidence,
                "validation": checks,
                "validation_revision": revision,
            },
            confidence=result.confidence,
            validation_ok=validation.ok,
            syntax_ok=validation.syntax_ok,
            mypy_ok=validation.mypy_ok,
            ruff_ok=validation.ruff_ok,
        )
    output = result.output_path or result.source_path.with_suffix(".py")
    return StateEntry(
        source_path=source_key(result.source_path, source_root),
        output_path=output_key(output, output_root),
        output_sha256=hashlib.sha256(result.python_source.encode("utf-8")).hexdigest(),
        input_fingerprint=result.input_fingerprint,
        evidence={
            "parse_ok": result.parse_ok,
            "handled": diagnostics.handled_count if diagnostics else 0,
            "warnings": [asdict(w) for w in diagnostics.warnings] if diagnostics else [],
            "unhandled": [asdict(u) for u in diagnostics.unhandled] if diagnostics else [],
            "validation": checks,
            "validation_revision": revision,
            "structure": asdict(result.structural_verification)
            if result.structural_verification
            else None,
            "findings": [asdict(f) for f in result.llm_review_findings],
        },
        sha256=sha256_file(result.source_path),
        translated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        confidence=result.confidence,
        used_llm=result.used_llm,
        validation_ok=validation.ok if validation is not None else None,
        syntax_ok=validation.syntax_ok if validation is not None else None,
        mypy_ok=validation.mypy_ok if validation is not None else None,
        ruff_ok=validation.ruff_ok if validation is not None else None,
        todo_count=_todo_count(result.python_source),
        unhandled_count=(
            len(result.diagnostics.unhandled) if result.diagnostics is not None else 0
        ),
        llm_review_count=len(result.llm_review_findings),
        llm_review_ran=result.llm_review_ran,
        llm_review_error=result.llm_review_error,
        loc=len(result.source_path.read_text().splitlines()),
    )


def _optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _entry_to_json(entry: StateEntry) -> dict[str, object]:
    return {
        "source_path": entry.source_path,
        "output_path": entry.output_path,
        "sha256": entry.sha256,
        "output_sha256": entry.output_sha256,
        "input_fingerprint": entry.input_fingerprint,
        "evidence": entry.evidence,
        "translated_at": entry.translated_at,
        "confidence": entry.confidence,
        "used_llm": entry.used_llm,
        "validation_ok": entry.validation_ok,
        "syntax_ok": entry.syntax_ok,
        "mypy_ok": entry.mypy_ok,
        "ruff_ok": entry.ruff_ok,
        "todo_count": entry.todo_count,
        "unhandled_count": entry.unhandled_count,
        "llm_review_ran": entry.llm_review_ran,
        "llm_review_count": entry.llm_review_count,
        "llm_review_error": entry.llm_review_error,
        "loc": entry.loc,
    }


def _todo_count(source: str) -> int:
    return source.count("TODO(j2py)") + source.count("__j2py_todo__")
