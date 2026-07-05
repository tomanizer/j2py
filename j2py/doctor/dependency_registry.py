"""Project dependency-boundary registry for doctor assessments."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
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
_REFERENCE_CATEGORIES = (
    "configured",
    "project-dependency",
    "project-wildcard",
    "jdk-lowering",
    "framework-boundary",
    "platform-boundary",
    "third-party-dependency",
    "external-import",
)
_REFERENCE_ORIGINS = (
    "project_main",
    "project_test",
    "project_generated",
    "project_unknown",
    "ambiguous_project",
    "jdk",
    "external",
    "build_declared",
    "unknown_external",
)
_REFERENCE_HANDLINGS = (
    "configured",
    "in_scope",
    "expand_closure",
    "test_scope",
    "needs_policy",
    "lower_in_core",
    "stub_candidate",
    "unknown",
)


def build_dependency_registry(source: Path, selected_files: list[Path]) -> dict[str, Any]:
    """Build a deterministic project-wide Java symbol index for doctor output."""
    selected_paths = {path.resolve() for path in selected_files}
    assessment_root = source if source.is_dir() else source.parent
    project_root = _project_root(source, selected_files)
    java_files = _project_java_files(project_root)
    project_structure = detect_project_structure(project_root, java_files)
    build_metadata = _build_metadata(project_root)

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
        "build_metadata": build_metadata,
        "symbols": {key: symbols[key] for key in sorted(symbols)},
        "simple_names": simple_names,
    }


def import_dependency_boundaries(
    imports: list[str],
    *,
    cfg: TranslationConfig,
    dependency_registry: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return deterministic dependency-boundary evidence for one file's imports."""
    symbols = dependency_registry.get("symbols", {})
    if not isinstance(symbols, dict):
        return []
    return [
        _import_dependency_boundary(
            java_import,
            cfg=cfg,
            symbols=symbols,
            dependency_registry=dependency_registry,
        )
        for java_import in sorted(imports)
    ]


def dependency_boundary_summary(files: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize per-file dependency-boundary references for the registry payload."""
    boundaries = [
        boundary
        for file_payload in files
        for boundary in file_payload.get("dependency_boundaries", [])
    ]
    categories = Counter(str(item["category"]) for item in boundaries)
    origins = Counter(str(item["origin"]) for item in boundaries)
    handlings = Counter(str(item["handling"]) for item in boundaries)
    return {
        "references": len(boundaries),
        "categories": {category: categories[category] for category in _REFERENCE_CATEGORIES},
        "origins": {origin: origins[origin] for origin in _REFERENCE_ORIGINS},
        "handlings": {handling: handlings[handling] for handling in _REFERENCE_HANDLINGS},
    }


def translation_closure_payload(
    files: list[dict[str, Any]],
    *,
    graph_warnings: list[str],
) -> dict[str, Any]:
    """Build advisory project-owned translation-closure recommendations."""
    selected_files = sorted(str(item["path"]) for item in files)
    required: dict[str, dict[str, Any]] = {}
    in_scope: dict[str, dict[str, Any]] = {}
    ambiguous: list[dict[str, Any]] = []
    for file_payload in files:
        used_by = str(file_payload["path"])
        for boundary in file_payload.get("dependency_boundaries", []):
            category = boundary.get("category")
            handling = boundary.get("handling")
            if category == "project-dependency" and handling == "expand_closure":
                declared_in = str(boundary["declared_in"])
                item = required.setdefault(
                    declared_in,
                    {
                        "path": declared_in,
                        "symbols": [],
                        "used_by": [],
                        "module": boundary.get("module"),
                        "source_set": boundary.get("source_set"),
                    },
                )
                _append_unique(item["symbols"], str(boundary["symbol"]))
                _append_unique(item["used_by"], used_by)
            elif category == "project-dependency" and handling == "in_scope":
                symbol = str(boundary["symbol"])
                in_scope.setdefault(
                    symbol,
                    {
                        "symbol": symbol,
                        "declared_in": boundary.get("declared_in"),
                        "used_by": [],
                    },
                )
                _append_unique(in_scope[symbol]["used_by"], used_by)
            elif category == "project-wildcard" and boundary.get("unresolved") is True:
                ambiguous.append(
                    {
                        "reference": boundary["reference"],
                        "used_by": used_by,
                        "candidate_symbols": boundary.get("candidate_symbols", []),
                        "reason": boundary["reason"],
                    }
                )
    return {
        "selected_files": selected_files,
        "required_project_files": [
            _sorted_closure_item(item)
            for item in sorted(required.values(), key=lambda i: i["path"])
        ],
        "already_in_scope": [
            _sorted_closure_item(item)
            for item in sorted(in_scope.values(), key=lambda i: i["symbol"])
        ],
        "missing_or_ambiguous_project_symbols": sorted(
            ambiguous,
            key=lambda item: (str(item["used_by"]), str(item["reference"])),
        ),
        "cycle_warnings": sorted(graph_warnings),
    }


def stub_candidates_payload(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return external observed-surface stub handoff candidates from boundary records."""
    candidates: dict[str, dict[str, Any]] = {}
    for file_payload in files:
        path = str(file_payload.get("path", ""))
        for boundary in file_payload.get("dependency_boundaries", []):
            if not _is_stub_candidate_boundary(boundary):
                continue
            reference = str(boundary["reference"])
            candidate = candidates.setdefault(reference, _stub_candidate(boundary))
            if path and path not in candidate["used_by"]:
                candidate["used_by"].append(path)
    return [_sorted_stub_candidate(candidates[key]) for key in sorted(candidates)]


def _import_dependency_boundary(
    java_import: str,
    *,
    cfg: TranslationConfig,
    symbols: dict[str, Any],
    dependency_registry: dict[str, Any],
) -> dict[str, Any]:
    configured_by = _configured_by(java_import, cfg)
    symbol = symbols.get(java_import)
    if isinstance(symbol, dict):
        return _project_import_boundary(
            java_import,
            symbol=symbol,
            configured_by=configured_by,
        )
    wildcard = _project_wildcard_boundary(
        java_import,
        symbols=symbols,
        configured_by=configured_by,
    )
    if wildcard is not None:
        return wildcard
    dependency = _build_dependency_for_import(java_import, dependency_registry)
    return _external_import_boundary(
        java_import,
        configured_by=configured_by,
        dependency=dependency,
    )


def _append_unique(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)


def _is_stub_candidate_boundary(boundary: dict[str, Any]) -> bool:
    if boundary.get("configured_by"):
        return False
    return str(boundary.get("category", "")) in {
        "third-party-dependency",
        "external-import",
        "framework-boundary",
        "platform-boundary",
    }


def _stub_candidate(boundary: dict[str, Any]) -> dict[str, Any]:
    candidate = {
        "symbol": str(boundary["reference"]),
        "reference": str(boundary["reference"]),
        "reference_kind": str(boundary.get("reference_kind", "import")),
        "boundary_category": str(boundary.get("category", "")),
        "origin": str(boundary.get("origin", "")),
        "handling": str(boundary.get("handling", "")),
        "surface": "observed_only",
        "requires_policy": _stub_candidate_requires_policy(boundary),
        "used_by": [],
        "observed_usage": [],
        "reason": str(boundary.get("reason", "")),
    }
    for key in ("artifact", "group_id", "artifact_id", "version", "scope", "declared_in"):
        if key in boundary:
            candidate[key] = boundary[key]
    return candidate


def _stub_candidate_requires_policy(boundary: dict[str, Any]) -> bool:
    return (
        str(boundary.get("category", ""))
        in {
            "framework-boundary",
            "platform-boundary",
        }
        or str(boundary.get("handling", "")) == "needs_policy"
    )


def _sorted_stub_candidate(item: dict[str, Any]) -> dict[str, Any]:
    result = dict(item)
    result["used_by"] = sorted(str(path) for path in item.get("used_by", []))
    result["observed_usage"] = sorted(
        item.get("observed_usage", []),
        key=lambda usage: (
            str(usage.get("kind", "")),
            str(usage.get("member", "")),
            int(usage.get("arity", 0)),
        ),
    )
    return result


def _sorted_closure_item(item: dict[str, Any]) -> dict[str, Any]:
    result = dict(item)
    for key in ("symbols", "used_by"):
        if key in result and isinstance(result[key], list):
            result[key] = sorted(result[key])
    return result


def _configured_by(java_import: str, cfg: TranslationConfig) -> list[str]:
    configured: list[str] = []
    if java_import in cfg.drop_imports:
        configured.append("drop_imports")
    if java_import in cfg.import_map:
        configured.append("import_map")
    return configured


def _project_import_boundary(
    java_import: str,
    *,
    symbol: dict[str, Any],
    configured_by: list[str],
) -> dict[str, Any]:
    handling = "configured" if configured_by else str(symbol["handling"])
    reason = (
        "covered by explicit project configuration"
        if configured_by
        else "declared by project Java source"
    )
    return {
        "reference": java_import,
        "reference_kind": "import",
        "symbol": java_import,
        "category": "configured" if configured_by else "project-dependency",
        "origin": symbol["origin"],
        "handling": handling,
        "declared_in": symbol["declared_in"],
        "module": symbol["module"],
        "source_set": symbol["source_set"],
        "configured_by": configured_by,
        "unresolved": False,
        "reason": reason,
    }


def _project_wildcard_boundary(
    java_import: str,
    *,
    symbols: dict[str, Any],
    configured_by: list[str],
) -> dict[str, Any] | None:
    package_prefix = java_import[:-2] if java_import.endswith(".*") else java_import
    matches = [
        symbol
        for symbol in symbols.values()
        if isinstance(symbol, dict) and symbol.get("package") == package_prefix
    ]
    if not matches:
        return None
    handling = "configured" if configured_by else "needs_policy"
    return {
        "reference": java_import,
        "reference_kind": "import",
        "symbol": java_import,
        "category": "configured" if configured_by else "project-wildcard",
        "origin": "ambiguous_project",
        "handling": handling,
        "candidate_symbols": sorted(str(item["symbol"]) for item in matches),
        "configured_by": configured_by,
        "unresolved": not configured_by,
        "reason": (
            "covered by explicit project configuration"
            if configured_by
            else (
                "wildcard import matches project declarations; use explicit imports "
                "or scope expansion"
            )
        ),
    }


def _external_import_boundary(
    java_import: str,
    *,
    configured_by: list[str],
    dependency: dict[str, Any] | None,
) -> dict[str, Any]:
    if dependency is not None:
        category, origin, handling, reason = (
            "third-party-dependency",
            "build_declared",
            "stub_candidate",
            "declared in build metadata; generate observed stubs or configure target mapping",
        )
    else:
        category, origin, handling, reason = _external_import_classification(java_import)
    if configured_by:
        category = "configured"
        handling = "configured"
        reason = "covered by explicit project configuration"
    boundary = {
        "reference": java_import,
        "reference_kind": "import",
        "symbol": java_import,
        "category": category,
        "origin": origin,
        "handling": handling,
        "configured_by": configured_by,
        "unresolved": handling in {"needs_policy", "stub_candidate", "unknown"},
        "reason": reason,
    }
    if dependency is not None:
        boundary["artifact"] = dependency["artifact"]
        boundary["group_id"] = dependency["group_id"]
        boundary["artifact_id"] = dependency["artifact_id"]
        boundary["version"] = dependency["version"]
        boundary["scope"] = dependency["scope"]
        boundary["declared_in"] = dependency["declared_in"]
    return boundary


def _external_import_classification(java_import: str) -> tuple[str, str, str, str]:
    if java_import.startswith("java."):
        return (
            "jdk-lowering",
            "jdk",
            "lower_in_core",
            "covered by core JDK lowering policy",
        )
    if java_import.startswith(
        (
            "org.springframework.",
            "jakarta.persistence.",
            "javax.persistence.",
            "jakarta.servlet.",
            "javax.servlet.",
        )
    ):
        return (
            "framework-boundary",
            "external",
            "needs_policy",
            "requires target-stack policy, annotation map, framework plugin, or stub",
        )
    if java_import.startswith(("javax.", "jakarta.")):
        return (
            "platform-boundary",
            "external",
            "needs_policy",
            "requires target-stack policy or platform boundary stub",
        )
    return (
        "external-import",
        "unknown_external",
        "stub_candidate",
        "not covered by default drop_imports/import_map or project declarations",
    )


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


def _build_metadata(project_root: Path) -> dict[str, Any]:
    dependencies: list[dict[str, Any]] = []
    for pom in _project_poms(project_root):
        dependencies.extend(_maven_dependencies(pom, project_root=project_root))
    prefix_index = _dependency_prefix_index(dependencies)
    return {
        "schema_version": 1,
        "dependencies": dependencies,
        "package_prefixes": {prefix: prefix_index[prefix] for prefix in sorted(prefix_index)},
    }


def _project_poms(project_root: Path) -> list[Path]:
    return sorted(
        (
            path.resolve()
            for path in project_root.rglob("pom.xml")
            if not _is_ignored_project_path(path, project_root)
        ),
        key=lambda path: _relative_path(path, project_root),
    )


def _maven_dependencies(pom: Path, *, project_root: Path) -> list[dict[str, Any]]:
    root = _parse_xml(pom)
    if root is None:
        return []
    dependencies: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for dependencies_node in _xml_children(root, "dependencies"):
        for dependency_node in _xml_children(dependencies_node, "dependency"):
            group_id = _xml_child_text(dependency_node, "groupId")
            artifact_id = _xml_child_text(dependency_node, "artifactId")
            if group_id is None or artifact_id is None:
                continue
            version = _maven_version(_xml_child_text(dependency_node, "version"))
            scope = _xml_child_text(dependency_node, "scope") or "compile"
            declared_in = _relative_path(pom, project_root)
            key = (group_id, artifact_id, scope, declared_in)
            if key in seen:
                continue
            seen.add(key)
            prefixes = _dependency_package_prefixes(group_id, artifact_id)
            dependencies.append(
                {
                    "artifact": f"{group_id}:{artifact_id}",
                    "group_id": group_id,
                    "artifact_id": artifact_id,
                    "version": version,
                    "scope": scope,
                    "declared_in": declared_in,
                    "module_path": _relative_path(pom.parent, project_root),
                    "package_prefixes": prefixes,
                }
            )
    return sorted(
        dependencies,
        key=lambda item: (
            str(item["declared_in"]),
            str(item["group_id"]),
            str(item["artifact_id"]),
            str(item["scope"]),
        ),
    )


def _dependency_prefix_index(
    dependencies: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for dependency in dependencies:
        for prefix in dependency["package_prefixes"]:
            grouped.setdefault(str(prefix), []).append(dependency)
    return {
        prefix: _dependency_ref(items[0])
        for prefix, items in grouped.items()
        if len({str(item["artifact"]) for item in items}) == 1
    }


def _dependency_ref(dependency: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact": dependency["artifact"],
        "group_id": dependency["group_id"],
        "artifact_id": dependency["artifact_id"],
        "version": dependency["version"],
        "scope": dependency["scope"],
        "declared_in": dependency["declared_in"],
    }


def _dependency_package_prefixes(group_id: str, artifact_id: str) -> list[str]:
    normalized_artifact = artifact_id.replace("-", ".")
    candidates = {group_id, f"{group_id}.{normalized_artifact}"}
    group_tail = group_id.rsplit(".", 1)[-1]
    dash_prefix = f"{group_tail}-"
    if artifact_id.startswith(dash_prefix):
        candidates.add(f"{group_id}.{artifact_id.removeprefix(dash_prefix).replace('-', '.')}")
    dot_prefix = f"{group_tail}."
    if normalized_artifact.startswith(dot_prefix):
        candidates.add(f"{group_id}.{normalized_artifact.removeprefix(dot_prefix)}")
    return sorted(candidates)


def _build_dependency_for_import(
    java_import: str,
    dependency_registry: dict[str, Any],
) -> dict[str, Any] | None:
    metadata = dependency_registry.get("build_metadata", {})
    if not isinstance(metadata, dict):
        return None
    prefixes = metadata.get("package_prefixes", {})
    if not isinstance(prefixes, dict):
        return None
    matches = [
        prefix
        for prefix in prefixes
        if java_import == prefix or java_import.startswith(f"{prefix}.")
    ]
    if not matches:
        return None
    dependency = prefixes[sorted(matches, key=lambda item: (-len(item), item))[0]]
    return dependency if isinstance(dependency, dict) else None


def _parse_xml(path: Path) -> ET.Element | None:
    try:
        return ET.parse(path).getroot()
    except ET.ParseError:
        return None


def _xml_children(node: ET.Element, tag: str) -> list[ET.Element]:
    return [child for child in list(node) if _xml_tag(child) == tag]


def _xml_child_text(node: ET.Element, tag: str) -> str | None:
    child = next(iter(_xml_children(node, tag)), None)
    if child is None:
        return None
    text = (child.text or "").strip()
    return text or None


def _xml_tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def _maven_version(value: str | None) -> str | None:
    if value is None or value.startswith("${"):
        return None
    return value


def _relative_path(path: Path, root: Path) -> str:
    resolved_path = path.resolve()
    resolved_root = root.resolve()
    if resolved_path == resolved_root:
        return "."
    try:
        return resolved_path.relative_to(resolved_root).as_posix()
    except ValueError:
        return os.path.relpath(resolved_path, resolved_root)
