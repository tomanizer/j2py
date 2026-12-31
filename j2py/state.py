"""Persistent translation state for incremental runs and dashboards."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from j2py.translate.runtime import RUNTIME_MODULE_NAME

if TYPE_CHECKING:
    from j2py.pipeline import TranslationResult

# Older directory checks could lose a tool failure when its paths did not match.
VALIDATION_REVISION = "2"
STATE_FILE_NAME = ".j2py-state.json"
STATE_VERSION = "0.5.0"
RUNTIME_FILE_NAME = f"{RUNTIME_MODULE_NAME}.py"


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

    def needs_validation_refresh(self, context: str | None) -> bool:
        if not self.evidence:
            return False
        checks = self.evidence.get("validation")
        if checks is None or checks.get("tier") == "syntax":
            return False
        return self.evidence.get("validation_revision") != VALIDATION_REVISION or (
            checks.get("tier", "full") == "full"
            and self.evidence.get("validation_context") != context
        )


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


def safe_output(path: Path, output_root: Path) -> bool:
    """Allow only missing or regular unlinked files below the chosen output root."""
    if not path.is_relative_to(output_root):
        return False
    current = output_root
    for part in path.relative_to(output_root).parts:
        if part == ".." or (current.exists() and not current.is_dir()):
            return False
        current = current / part
        if current.is_symlink():
            return False
    return not path.exists() or (path.is_file() and path.stat().st_nlink == 1)


def _valid_cached_evidence(entry: dict[str, Any]) -> bool:
    """Ensure the saved checks can be restored before the pipeline skips a caller."""
    evidence = entry.get("evidence")
    if evidence is None:
        return True  # Older entries without cached checks are regenerated.
    if (
        not isinstance(evidence, dict)
        or not isinstance(evidence.get("parse_ok"), bool)
        or type(evidence.get("handled")) is not int
        or evidence["handled"] < 0
        or not all(isinstance(evidence.get(k), list) for k in ("warnings", "unhandled", "findings"))
    ):
        return False

    from j2py.llm.review import LlmReviewFinding
    from j2py.translate.diagnostics import TranslationDiagnostic
    from j2py.validate.checks import ValidationResult
    from j2py.verify.structure import StructuralVerificationResult

    # Use the same constructors as skipped_result so partial or unknown fields
    # cannot raise during restoration. Validation paths are never stored.
    errors = []
    try:
        for key in ("warnings", "unhandled"):
            for diagnostic in evidence[key]:
                TranslationDiagnostic(**diagnostic)
        for finding in evidence["findings"]:
            LlmReviewFinding(**finding)
        saved = evidence["validation"]
        check_names = ("syntax_ok", "ruff_ok", "mypy_ok")
        if saved is None:
            if any(entry.get(name) is not None for name in ("validation_ok", *check_names)):
                return False
        else:
            checks = ValidationResult(path=Path(), **saved)
            # A nonempty string such as "false" must never pass a cached check.
            flags = (checks.syntax_ok, checks.ruff_ok, checks.mypy_ok)
            reasons = (checks.ruff_skipped_reason, checks.mypy_skipped_reason)
            if (
                not all(isinstance(flag, bool) for flag in flags)
                or any(saved[name] is not entry.get(name) for name in check_names)
                or entry.get("validation_ok") is not checks.ok
                or any(reason not in (None, "tier", "unavailable") for reason in reasons)
                or checks.tier not in ("syntax", "lint", "full")
            ):
                return False
            messages = [saved[key] for key in ("syntax_errors", "ruff_errors", "mypy_errors")]
            if checks.ok and any(messages):
                return False
            errors.extend(messages)
        if evidence["structure"] is not None:
            errors.append(StructuralVerificationResult(**evidence["structure"]).errors)
    except (KeyError, TypeError):
        return False
    return all(
        isinstance(group, list) and all(isinstance(s, str) for s in group) for group in errors
    )


def read_state_manifest(output_root: Path) -> dict[str, Any] | None:
    """Distinguish an absent state file from one that cannot safely be used."""
    path = state_path(output_root)
    if not safe_output(path, output_root):
        return None
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not all(
        isinstance(payload.get(key, {}), dict) for key in ("files", "stale_outputs")
    ):
        return None
    # Older entries may omit digests and cached checks. Never coerce malformed
    # paths to strings or use an invalid record to authorize a replacement.
    counts = ("todo_count", "unhandled_count", "loc", "llm_review_count")
    for entry in payload.get("files", {}).values():
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("output_path"), str)
            or not isinstance(entry.get("output_sha256"), str | None)
            or not isinstance(entry.get("confidence", 0), int | float)
            or not _valid_cached_evidence(entry)
            or any(type(entry.get(field, 0)) is not int for field in counts)
        ):
            return None
    stale = payload.get("stale_outputs", {})
    if any(not isinstance(digest, str | None) for digest in stale.values()):
        return None
    return payload


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def runtime_digest(output_root: Path) -> str | None:
    """Only the current schema records a generated runtime separately from Java outputs."""
    payload = read_state_manifest(output_root)
    if payload is None:
        raise ValueError("Invalid or linked translation state")
    record = payload.get("runtime")
    if (
        payload.get("version") != STATE_VERSION
        or not isinstance(record, dict)
        or record.get("output_path") != RUNTIME_FILE_NAME
    ):
        return None
    digest = record.get("output_sha256")
    return digest if isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest) else None


def load_state(output_root: Path) -> dict[str, StateEntry]:
    files = (read_state_manifest(output_root) or {}).get("files", {})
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
    payload = read_state_manifest(output_root) or {}
    previous = dict(payload.get("stale_outputs", {}))
    for entry in payload.get("files", {}).values():
        if isinstance(entry, dict) and entry.get("output_path"):
            previous[entry["output_path"]] = entry.get("output_sha256")
    # Compare actual aliases, including case-insensitive and hard-linked paths.
    active = active | {output_root / RUNTIME_FILE_NAME}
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


def replace_generated_file(path: Path, content: bytes) -> None:
    """Stage beside the destination so an interrupted write cannot truncate it."""
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / path.name
        staged.write_bytes(content)
        if path.is_file():
            staged.chmod(path.stat().st_mode & 0o777)
        staged.replace(path)


def save_state(
    output_root: Path,
    entries: dict[str, StateEntry],
    *,
    stale: dict[str, str | None] | None = None,
    runtime_sha256: str | None = None,
) -> None:
    output_root.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": STATE_VERSION,
        "stale_outputs": stale or {},
        "files": {key: _entry_to_json(entry) for key, entry in sorted(entries.items())},
    }
    if runtime_sha256 is not None:
        payload["runtime"] = {"output_path": RUNTIME_FILE_NAME, "output_sha256": runtime_sha256}
    content = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    replace_generated_file(state_path(output_root), content.encode("utf-8"))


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
        if validation is None or not previous.needs_validation_refresh(result.validation_context):
            return previous
        # Only validation changed. Keep the original generation and review provenance.
        assert previous.evidence is not None
        return replace(
            previous,
            evidence={
                **previous.evidence,
                "validation": checks,
                "validation_revision": revision,
                "validation_context": result.validation_context,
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
            "validation_context": result.validation_context,
            "structure": asdict(result.structural_verification)
            if result.structural_verification
            else None,
            "findings": [asdict(f) for f in result.llm_review_findings],
        },
        sha256=result.source_sha256 or sha256_file(result.source_path),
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
        loc=result.source_loc
        if result.source_loc is not None
        else len(result.source_path.read_text().splitlines()),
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
