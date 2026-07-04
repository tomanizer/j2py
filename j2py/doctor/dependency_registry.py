"""Project dependency-boundary registry for doctor assessments."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path
from typing import Any

from j2py.analyze.symbols import ClassSymbol, class_kind, extract_symbols
from j2py.config.loader import TranslationConfig
from j2py.doctor.project_structure import detect_project_structure, file_project_structure
from j2py.parse.java_ast import parse_file

DEPENDENCY_REGISTRY_SCHEMA_VERSION = 1

_IGNORED_PROJECT_DIRS = {
    ".git",
    ".gradle",
    ".idea",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
}
_PROJECT_ORIGINS = (
    "project_main",
    "project_test",
    "project_generated",
    "project_unknown",
)
_PROJECT_HANDLINGS = (
    "in_scope",
    "expand_closure",
    "test_scope",
    "needs_policy",
    "unknown",
)


def build_dependency_registry(source: Path, selected_files: list[Path]) -> dict[str, Any]:
    """Build a deterministic project-wide Java symbol index for doctor output."""
    selected_paths = {path.resolve() for path in selected_files}
    assessment_root = source if source.is_dir() else source.parent
    project_root = _project_root(source, selected_files)
    java_files = _project_java_files(project_root)
    project_structure = detect_project_structure(project_root, java_files)

    symbols: dict[str, dict[str, Any]] = {}
    for path in java_files:
        parsed = parse_file(path)
        file_symbols = extract_symbols(parsed)
        structure = file_project_structure(
            path,
            project_structure,
            assessment_root=project_root,
        )
        for symbol in _file_class_symbols(
            file_symbols.classes,
            package=file_symbols.package,
            path=path,
            project_root=project_root,
            structure=structure,
            in_scope=path.resolve() in selected_paths,
        ):
            symbols[symbol["symbol"]] = symbol

    simple_names = _simple_name_index(symbols)
    return {
        "schema_version": DEPENDENCY_REGISTRY_SCHEMA_VERSION,
        "project_root": _relative_path(project_root, assessment_root),
        "summary": _summary(symbols, simple_names),
        "symbols": {key: symbols[key] for key in sorted(symbols)},
        "simple_names": simple_names,
    }


def import_dependency_boundaries(
    imports: list[str],
    *,
    cfg: TranslationConfig,
    dependency_registry: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return dependency-boundary evidence for project-owned imports in one file."""
    symbols = dependency_registry.get("symbols", {})
    if not isinstance(symbols, dict):
        return []
    boundaries: list[dict[str, Any]] = []
    for java_import in sorted(imports):
        if java_import in cfg.drop_imports or java_import in cfg.import_map:
            continue
        symbol = symbols.get(java_import)
        if not isinstance(symbol, dict):
            continue
        boundaries.append(
            {
                "reference": java_import,
                "reference_kind": "import",
                "symbol": java_import,
                "origin": symbol["origin"],
                "handling": symbol["handling"],
                "declared_in": symbol["declared_in"],
                "module": symbol["module"],
                "source_set": symbol["source_set"],
            }
        )
    return boundaries


def _project_root(source: Path, selected_files: list[Path]) -> Path:
    assessment_root = source if source.is_dir() else source.parent
    build_roots = [
        candidate.resolve()
        for candidate in (assessment_root, *assessment_root.parents)
        if _java_build_files(candidate)
    ]
    if build_roots:
        return build_roots[-1]
    project_structure = detect_project_structure(source, selected_files)
    root_value = str(project_structure.get("root", "."))
    root_path = Path(root_value)
    if root_path.is_absolute():
        return root_path.resolve()
    return (assessment_root.resolve() / root_path).resolve()


def _java_build_files(path: Path) -> list[Path]:
    names = (
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "settings.gradle.kts",
    )
    return [path / name for name in names if (path / name).is_file()]


def _project_java_files(project_root: Path) -> list[Path]:
    return sorted(
        (
            path.resolve()
            for path in project_root.rglob("*.java")
            if not _is_ignored_project_path(path, project_root)
        ),
        key=lambda path: _relative_path(path, project_root),
    )


def _is_ignored_project_path(path: Path, project_root: Path) -> bool:
    try:
        parts = path.resolve().relative_to(project_root.resolve()).parts
    except ValueError:
        return False
    return any(part in _IGNORED_PROJECT_DIRS for part in parts)


def _file_class_symbols(
    classes: list[ClassSymbol],
    *,
    package: str,
    path: Path,
    project_root: Path,
    structure: dict[str, str | None],
    in_scope: bool,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for cls in classes:
        records.extend(
            _class_symbol_records(
                cls,
                package=package,
                parents=(),
                path=path,
                project_root=project_root,
                structure=structure,
                in_scope=in_scope,
            )
        )
    return records


def _class_symbol_records(
    cls: ClassSymbol,
    *,
    package: str,
    parents: tuple[str, ...],
    path: Path,
    project_root: Path,
    structure: dict[str, str | None],
    in_scope: bool,
) -> list[dict[str, Any]]:
    names = (*parents, cls.name)
    symbol_name = ".".join((*((package,) if package else ()), *names))
    source_set = str(structure.get("source_set") or "unknown")
    origin = _origin_for_source_set(source_set)
    handling = _handling_for_source_set(source_set, in_scope=in_scope)
    record = {
        "symbol": symbol_name,
        "simple_name": cls.name,
        "package": package,
        "kind": class_kind(cls),
        "declared_in": _relative_path(path, project_root),
        "line": cls.line,
        "origin": origin,
        "handling": handling,
        "module": structure.get("module"),
        "module_path": structure.get("module_path"),
        "source_root": structure.get("source_root"),
        "source_set": source_set,
        "in_scope": in_scope,
    }
    records = [record]
    for inner in cls.inner_classes:
        records.extend(
            _class_symbol_records(
                inner,
                package=package,
                parents=names,
                path=path,
                project_root=project_root,
                structure=structure,
                in_scope=in_scope,
            )
        )
    return records


def _origin_for_source_set(source_set: str) -> str:
    if source_set == "main":
        return "project_main"
    if source_set == "test":
        return "project_test"
    if source_set == "generated":
        return "project_generated"
    return "project_unknown"


def _handling_for_source_set(source_set: str, *, in_scope: bool) -> str:
    if in_scope:
        return "in_scope"
    if source_set == "main":
        return "expand_closure"
    if source_set == "test":
        return "test_scope"
    if source_set == "generated":
        return "needs_policy"
    return "unknown"


def _simple_name_index(symbols: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for symbol, payload in symbols.items():
        simple_name = str(payload["simple_name"])
        grouped.setdefault(simple_name, []).append(
            {
                "symbol": symbol,
                "declared_in": str(payload["declared_in"]),
                "origin": str(payload["origin"]),
                "handling": str(payload["handling"]),
            }
        )
    return {
        simple_name: {
            "ambiguous": len(entries) > 1,
            "symbols": sorted(entries, key=lambda item: item["symbol"]),
        }
        for simple_name, entries in sorted(grouped.items())
    }


def _summary(
    symbols: dict[str, dict[str, Any]],
    simple_names: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    origins = Counter(str(item["origin"]) for item in symbols.values())
    handlings = Counter(str(item["handling"]) for item in symbols.values())
    summary: dict[str, Any] = {
        "symbols": len(symbols),
        "ambiguous_simple_names": sum(
            1 for item in simple_names.values() if item["ambiguous"] is True
        ),
    }
    summary.update({origin: origins[origin] for origin in _PROJECT_ORIGINS})
    summary.update({handling: handlings[handling] for handling in _PROJECT_HANDLINGS})
    return summary


def _relative_path(path: Path, root: Path) -> str:
    resolved_path = path.resolve()
    resolved_root = root.resolve()
    if resolved_path == resolved_root:
        return "."
    try:
        return resolved_path.relative_to(resolved_root).as_posix()
    except ValueError:
        return os.path.relpath(resolved_path, resolved_root)
