"""Project assessment report construction."""

from __future__ import annotations

import re
import warnings
from collections import Counter
from pathlib import Path
from typing import Any

from j2py.analyze.graph import build_dependency_graph, translation_order
from j2py.analyze.symbols import ClassSymbol, FileSymbols, class_kind, extract_symbols
from j2py.config.loader import TranslationConfig
from j2py.doctor.dependency_registry import (
    build_dependency_registry,
    import_dependency_boundaries,
)
from j2py.doctor.method_signals import class_method_signal_index
from j2py.doctor.models import DOCTOR_SCHEMA_VERSION, DoctorAssessment
from j2py.doctor.project_structure import detect_project_structure, file_project_structure
from j2py.doctor.readiness import (
    LEGACY_READINESS_BUCKETS,
    READINESS_BUCKETS,
    legacy_readiness_bucket,
    migration_readiness_profile,
)
from j2py.parse.java_ast import JavaNode, parse_file
from j2py.pipeline import translate_file
from j2py.translate.annotation_emit import _FRAMEWORK_ANNOTATIONS
from j2py.translate.diagnostics import diagnostic_payload, todo_lines

_RISK_TOP_READINESS_FILES = 10
_DIAGNOSTIC_CLUSTER_LIMIT = 25
_DIAGNOSTIC_CLUSTER_SAMPLE_LIMIT = 6
_DIAGNOSTIC_CLUSTER_MIN_COUNT = 2

_CLUSTER_CATEGORY_HINTS: dict[str, list[str]] = {
    "missing_receiver_type": [
        "j2py/translate/name_resolution.py",
        "j2py/translate/expr/collection_calls.py",
    ],
    "opaque_receiver_shape": [
        "j2py/translate/name_resolution.py",
        "j2py/translate/expr/collection_calls.py",
    ],
    "wildcard_static_import_unresolved": [
        "j2py/translate/skeleton.py",
        "j2py/translate/expr/calls.py",
        "j2py/translate/expr/static_calls.py",
    ],
    "overload_erasure_collision": [
        "j2py/translate/expr/calls.py",
        "j2py/translate/overload/dispatch.py",
        "j2py/translate/overload/__init__.py",
    ],
    "jdbc-boundary": ["j2py/translate/expr/jdbc_calls.py"],
    "spring-jdbc-row-mapper": ["j2py/translate/expr/jdbc_calls.py"],
    "spring-jdbc-sqlalchemy": ["j2py/translate/expr/jdbc_calls.py"],
    "spring-jdbc-sqlalchemy-todo": ["j2py/translate/expr/jdbc_calls.py"],
}

_CLUSTER_REASON_PATTERNS: tuple[tuple[str, re.Pattern[str], str | None, list[str]], ...] = (
    (
        "numeric-operators",
        re.compile(
            r"division requires numeric type certainty|"
            r"integer division translated with floor division; verify truncation semantics"
        ),
        "division requires numeric type certainty",
        ["j2py/translate/expr/binary.py"],
    ),
    (
        "ambiguous-collection-get",
        re.compile(r"ambiguous get invocation requires receiver collection type"),
        "ambiguous get invocation requires receiver collection type",
        [
            "j2py/translate/expr/collection_calls.py",
            "j2py/translate/name_resolution.py",
        ],
    ),
    (
        "unknown-static-import",
        re.compile(r"^unknown static import "),
        "wildcard static import unresolved",
        ["j2py/translate/expr/static_calls.py", "j2py/translate/skeleton.py"],
    ),
    (
        "unsupported-annotation-member",
        re.compile(r"^unsupported annotation member"),
        "unsupported annotation member",
        ["j2py/translate/classes/annotations.py", "j2py/translate/classes/fields.py"],
    ),
    (
        "overload-call-mixed-args",
        re.compile(r"overload call .+ lacks source Java argument types"),
        "overload call missing argument-type facts",
        ["j2py/translate/expr/calls.py", "j2py/translate/overload/__init__.py"],
    ),
)
_CLUSTER_OWNER_FALLBACK = ["j2py/translate"]


def assess_project(
    source: Path,
    *,
    cfg: TranslationConfig,
    include_validation: bool = False,
    sample_limit: int | None = None,
) -> DoctorAssessment:
    """Assess Java sources without using the LLM layer."""
    java_files = _java_files(source)
    if sample_limit is not None:
        java_files = java_files[:sample_limit]

    parsed_by_path = {path: parse_file(path) for path in java_files}
    symbols_by_path = {path: extract_symbols(parsed) for path, parsed in parsed_by_path.items()}
    dependency_registry = build_dependency_registry(source, java_files)
    import_owner = set(dependency_registry["symbols"])
    graph = build_dependency_graph(list(symbols_by_path.values()))
    graph_warnings, order = _translation_order(graph)
    source_root = source if source.is_dir() else source.parent
    project_structure = detect_project_structure(source, java_files)
    files = [
        _assess_file(
            path,
            source_root=source_root,
            cfg=cfg,
            symbols=symbols_by_path[path],
            parsed=parsed_by_path[path],
            import_owner=import_owner,
            dependency_registry=dependency_registry,
            include_validation=include_validation,
            project_structure=project_structure,
        )
        for path in java_files
    ]

    payload = {
        "schema_version": DOCTOR_SCHEMA_VERSION,
        "source": str(source),
        "summary": _summary(files, graph_warnings),
        "dependency_graph": {
            "warnings": graph_warnings,
            "translation_order": [_relative_path(Path(path), source_root) for path in order],
        },
        "dependency_registry": dependency_registry,
        "project_structure": project_structure,
        "annotation_inventory": _annotation_inventory(files),
        "unresolved_imports": _unresolved_imports(files),
        "config_suggestions": _config_suggestions(files, cfg),
        "hotspots": _hotspots(files),
        "diagnostic_clusters": _diagnostic_clusters(files),
        "recommended_next_commands": _recommended_next_commands(source),
        "files": files,
    }
    return DoctorAssessment(payload=payload)


def _assess_file(
    path: Path,
    *,
    source_root: Path,
    cfg: TranslationConfig,
    symbols: FileSymbols,
    parsed: Any,
    import_owner: set[str],
    dependency_registry: dict[str, Any],
    include_validation: bool,
    project_structure: dict[str, Any],
) -> dict[str, Any]:
    result = translate_file(path, cfg=cfg, use_llm=False, validate=include_validation)
    diagnostics = result.diagnostics
    annotations = _annotations(parsed.root, symbols.imports)
    unresolved = _unresolved_import_candidates(symbols, cfg, import_owner)
    dependency_boundaries = import_dependency_boundaries(
        symbols.imports,
        cfg=cfg,
        dependency_registry=dependency_registry,
    )
    parse_ok = not parsed.has_errors
    parse_errors = [_node_payload(item, reason="Java parse error") for item in parsed.errors]
    rule_coverage: float = diagnostics.coverage if diagnostics is not None else 0.0
    semantic_warnings = (
        [] if diagnostics is None else [diagnostic_payload(item) for item in diagnostics.warnings]
    )
    unhandled = (
        [] if diagnostics is None else [diagnostic_payload(item) for item in diagnostics.unhandled]
    )
    todos = todo_lines(result.python_source)
    validation = _validation_payload(result.validation)
    translation = {
        "rule_coverage": rule_coverage,
        "confidence": result.confidence,
        "semantic_warnings": semantic_warnings,
        "unhandled": unhandled,
        "todos": todos,
        "validation": validation,
    }
    migration_readiness = migration_readiness_profile(
        parse_ok=parse_ok,
        parse_error_count=len(parse_errors),
        rule_coverage=rule_coverage,
        semantic_warnings=semantic_warnings,
        unhandled=unhandled,
        todo_count=len(todos),
        unresolved_imports=unresolved,
        annotations=annotations,
        validation=validation,
    )
    risk_score = float(migration_readiness["risk_score"])
    readiness_bucket = legacy_readiness_bucket(
        str(migration_readiness["bucket"]),
        str(migration_readiness["risk_band"]),
    )
    class_signals = class_method_signal_index(
        parsed.root,
        translation=translation,
        parse_ok=parse_ok,
    )
    return {
        "path": _relative_path(path, source_root),
        "package": symbols.package,
        "parse_ok": parse_ok,
        "parse_errors": parse_errors,
        "classes": [_class_payload(item, class_signals) for item in symbols.classes],
        "imports": symbols.imports,
        "project_structure": file_project_structure(
            path,
            project_structure,
            assessment_root=source_root,
        ),
        "annotations": annotations,
        "dependency_boundaries": dependency_boundaries,
        "unresolved_imports": unresolved,
        "migration_readiness": migration_readiness,
        "risk_score": risk_score,
        "risk_band": migration_readiness["risk_band"],
        "readiness_bucket": readiness_bucket,
        "risk_reasons": migration_readiness["reasons"],
        "translation": translation,
    }


def _java_files(source: Path) -> list[Path]:
    if source.is_dir():
        return sorted(source.rglob("*.java"))
    return [source]


def _translation_order(graph: Any) -> tuple[list[str], list[str]]:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        order = translation_order(graph)
    return [str(item.message) for item in caught], [str(item) for item in order]


def _summary(files: list[dict[str, Any]], graph_warnings: list[str]) -> dict[str, Any]:
    coverages = [item["translation"]["rule_coverage"] for item in files]
    risk_scores = [item["risk_score"] for item in files]
    readiness_distribution = _readiness_bucket_counts(files)
    migration_readiness_distribution = _migration_readiness_bucket_counts(files)
    methods = list(_iter_methods(files))
    return {
        "files": len(files),
        "classes": sum(len(item["classes"]) for item in files),
        "methods": len(methods),
        "risky_methods": sum(1 for item in methods if float(item.get("risk_score", 0.0)) > 0.0),
        "equivalence_candidate_methods": sum(
            1 for item in methods if item.get("equivalence_candidate") is True
        ),
        "parse_failures": sum(1 for item in files if not item["parse_ok"]),
        "graph_warnings": len(graph_warnings),
        "average_rule_coverage": sum(coverages) / len(coverages) if coverages else 0.0,
        "semantic_warnings": sum(len(item["translation"]["semantic_warnings"]) for item in files),
        "unhandled_diagnostics": sum(len(item["translation"]["unhandled"]) for item in files),
        "todo_lines": sum(len(item["translation"]["todos"]) for item in files),
        "unresolved_imports": sum(len(item["unresolved_imports"]) for item in files),
        "average_risk_score": sum(risk_scores) / len(risk_scores) if risk_scores else 0.0,
        "max_risk_score": max(risk_scores) if risk_scores else 0.0,
        "min_risk_score": min(risk_scores) if risk_scores else 0.0,
        "readiness_distribution": [
            {"bucket": bucket, "files": readiness_distribution[bucket]}
            for bucket in LEGACY_READINESS_BUCKETS
        ],
        "migration_readiness_distribution": [
            {"bucket": bucket, "files": migration_readiness_distribution[bucket]}
            for bucket in READINESS_BUCKETS
        ],
        "top_risk_files": _top_risk_files(files),
    }


def _annotation_inventory(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counter: Counter[str] = Counter()
    for item in files:
        counter.update(annotation["simple_name"] for annotation in item["annotations"])
    return [
        {"name": name, "count": count}
        for name, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    ]


def _unresolved_imports(files: list[dict[str, Any]]) -> list[dict[str, str]]:
    candidates: dict[str, dict[str, str]] = {}
    for item in files:
        for candidate in item["unresolved_imports"]:
            candidates.setdefault(candidate["import"], candidate)
    return [candidates[key] for key in sorted(candidates)]


def _config_suggestions(
    files: list[dict[str, Any]],
    cfg: TranslationConfig,
) -> dict[str, list[dict[str, str]]]:
    imports = _unresolved_imports(files)
    annotations = _annotation_inventory(files)
    configured_annotations = _configured_annotation_names(cfg)
    annotation_suggestions = [
        {
            "annotation": item["name"],
            "confidence": "low",
            "reason": "annotation observed during assessment; map only after target-stack review",
        }
        for item in annotations
        if item["name"] not in configured_annotations
        and (item["name"] in _FRAMEWORK_ANNOTATIONS or item["name"].endswith("Mapping"))
    ]
    return {
        "import_map": [
            {
                "java_import": item["import"],
                "confidence": "low",
                "reason": f"{item['category']} needs project-owned mapping or stub",
            }
            for item in imports
        ],
        "type_map": [
            {
                "java_type": item["import"].rsplit(".", 1)[-1],
                "confidence": "low",
                "reason": "unresolved imported type; map only if it has a target Python equivalent",
            }
            for item in imports
            if not item["import"].endswith(".*")
        ],
        "annotation_map": annotation_suggestions,
    }


def _configured_annotation_names(cfg: TranslationConfig) -> set[str]:
    names = set(cfg.annotation_map) | set(cfg.drop_annotations)
    names.update(name.rsplit(".", 1)[-1] for name in tuple(names))
    return names


def _hotspots(files: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    unhandled_types: Counter[str] = Counter()
    warning_reasons: Counter[str] = Counter()
    import_packages: Counter[str] = Counter()
    annotations: Counter[str] = Counter()
    risk_reasons: Counter[str] = Counter()
    for item in files:
        translation = item["translation"]
        unhandled_types.update(diagnostic["node_type"] for diagnostic in translation["unhandled"])
        warning_reasons.update(
            diagnostic["reason"] for diagnostic in translation["semantic_warnings"]
        )
        import_packages.update(
            _import_package(candidate["import"]) for candidate in item["unresolved_imports"]
        )
        annotations.update(annotation["simple_name"] for annotation in item["annotations"])
        risk_reasons.update(_risk_reason_labels(item["migration_readiness"]["reasons"]))

    return {
        "unhandled_node_types": _counter_payload(unhandled_types, "node_type"),
        "semantic_warning_reasons": _counter_payload(warning_reasons, "reason"),
        "unresolved_import_packages": _counter_payload(import_packages, "package"),
        "annotations": _counter_payload(annotations, "name"),
        "risk_reasons": _counter_payload(risk_reasons, "reason"),
        "files_with_most_semantic_warnings": _rank_files(
            files,
            key=lambda item: len(item["translation"]["semantic_warnings"]),
        ),
        "lowest_coverage_files": _lowest_coverage_files(files),
        "highest_risk_files": _top_risk_files(files),
        "highest_risk_methods": _top_risk_methods(files),
    }


def _diagnostic_clusters(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clusters: dict[str, dict[str, Any]] = {}
    for item in files:
        path = item["path"]
        for diagnostic_key in ("semantic_warnings", "unhandled"):
            for diagnostic in item["translation"][diagnostic_key]:
                cluster_id, reason, owner_hints = _diagnostic_cluster_identity(diagnostic)
                cluster = clusters.setdefault(
                    cluster_id,
                    {
                        "cluster_id": cluster_id,
                        "reason": reason,
                        "owner_hints": owner_hints,
                        "count": 0,
                        "files": Counter(),
                        "node_types": Counter(),
                        "sample_locations": [],
                    },
                )
                cluster["count"] += 1
                cluster["files"][path] += 1
                cluster["node_types"][diagnostic["node_type"]] += 1
                cluster["sample_locations"].append(
                    {
                        "path": path,
                        "line": diagnostic["line"],
                        "node_type": diagnostic["node_type"],
                        "text": _compact_text(diagnostic.get("text", ""), limit=120),
                    }
                )

    ranked = sorted(
        clusters.values(),
        key=lambda item: (-item["count"], item["reason"], item["cluster_id"]),
    )

    output: list[dict[str, Any]] = []
    for item in ranked[:_DIAGNOSTIC_CLUSTER_LIMIT]:
        if item["count"] < _DIAGNOSTIC_CLUSTER_MIN_COUNT:
            continue
        files = [
            {"path": path, "count": count}
            for path, count in sorted(
                item["files"].items(),
                key=lambda value: (-value[1], value[0]),
            )
        ]
        node_types = sorted(
            node_type for node_type, count in item["node_types"].items() if count > 0
        )
        samples = sorted(
            item["sample_locations"],
            key=lambda sample: (
                str(sample["path"]),
                sample["line"] if sample["line"] is not None else -1,
                sample["node_type"],
            ),
        )
        output.append(
            {
                "cluster_id": item["cluster_id"],
                "reason": item["reason"],
                "count": item["count"],
                "owner_hints": sorted(set(item["owner_hints"])),
                "node_types": node_types,
                "affected_files": files,
                "sample_locations": samples[:_DIAGNOSTIC_CLUSTER_SAMPLE_LIMIT],
                "examples": samples[: max(1, min(3, len(samples)))],
            }
        )
    return output


def _diagnostic_cluster_identity(diagnostic: dict[str, Any]) -> tuple[str, str, list[str]]:
    reason = _normalize_text(diagnostic.get("reason", ""))
    category = diagnostic.get("category")
    if isinstance(category, str) and category:
        return (
            _cluster_id(category),
            reason or category,
            list(_CLUSTER_CATEGORY_HINTS.get(category, _CLUSTER_OWNER_FALLBACK)),
        )

    for cluster_id, reason_pattern, reason_label, owner_hints in _CLUSTER_REASON_PATTERNS:
        if reason_pattern.search(reason):
            return cluster_id, reason_label or reason, list(owner_hints)

    return _cluster_id(reason), reason or "diagnostic", list(_CLUSTER_OWNER_FALLBACK)


def _cluster_id(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "-", value.lower()).strip("-") or "diagnostic-cluster"


def _normalize_text(value: str) -> str:
    return " ".join(str(value).split()).strip()


def _counter_payload(counter: Counter[str], label: str, *, limit: int = 10) -> list[dict[str, Any]]:
    return [
        {label: name, "count": count}
        for name, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:limit]
    ]


def _rank_files(
    files: list[dict[str, Any]],
    *,
    key: Any,
    limit: int = 10,
) -> list[dict[str, Any]]:
    ranked = sorted(files, key=lambda item: (-key(item), item["path"]))
    return [
        {
            "path": item["path"],
            "count": key(item),
            "rule_coverage": item["translation"]["rule_coverage"],
        }
        for item in ranked[:limit]
        if key(item) > 0
    ]


def _top_risk_files(
    files: list[dict[str, Any]], *, limit: int = _RISK_TOP_READINESS_FILES
) -> list[dict[str, Any]]:
    ranked = sorted(files, key=lambda item: (item["risk_score"], item["path"]), reverse=True)
    return [
        {
            "path": item["path"],
            "risk_score": item["risk_score"],
            "risk_band": item["risk_band"],
            "readiness_bucket": item["readiness_bucket"],
            "migration_bucket": item["migration_readiness"]["bucket"],
            "next_action": item["migration_readiness"]["next_action"],
            "rule_coverage": item["translation"]["rule_coverage"],
        }
        for item in ranked[:limit]
    ]


def _top_risk_methods(
    files: list[dict[str, Any]], *, limit: int = _RISK_TOP_READINESS_FILES
) -> list[dict[str, Any]]:
    methods = sorted(
        _iter_methods(files),
        key=lambda item: (
            float(item.get("risk_score", 0.0)),
            str(item.get("path", "")),
            str(item.get("signature", "")),
        ),
        reverse=True,
    )
    output: list[dict[str, Any]] = []
    for item in methods:
        if len(output) >= limit:
            break
        risk_score = float(item.get("risk_score", 0.0))
        if risk_score <= 0.0:
            continue
        diagnostics = item.get("diagnostics", {})
        output.append(
            {
                "path": item["path"],
                "class": item["class"],
                "method": item["name"],
                "signature": item["signature"],
                "line": item["line"],
                "risk_score": risk_score,
                "risk_band": item.get("risk_band", "low"),
                "readiness_bucket": item.get("readiness_bucket", "ready_to_translate"),
                "semantic_warnings": diagnostics.get("semantic_warnings", 0),
                "unhandled": diagnostics.get("unhandled", 0),
                "todos": diagnostics.get("todos", 0),
                "equivalence_candidate": item.get("equivalence_candidate", False),
            }
        )
    return output


def _iter_methods(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    methods: list[dict[str, Any]] = []
    for file_payload in files:
        for class_payload in _iter_classes(file_payload["classes"]):
            for method in class_payload.get("methods", []):
                methods.append(
                    {
                        **method,
                        "path": file_payload["path"],
                        "class": class_payload["qualified_name"],
                    }
                )
    return methods


def _iter_classes(classes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for item in classes:
        output.append(item)
        output.extend(_iter_classes(item.get("inner_classes", [])))
    return output


def _readiness_bucket_counts(files: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for item in files:
        counts[item["readiness_bucket"]] += 1
    return {bucket: counts.get(bucket, 0) for bucket in LEGACY_READINESS_BUCKETS}


def _migration_readiness_bucket_counts(files: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for item in files:
        counts[item["migration_readiness"]["bucket"]] += 1
    return {bucket: counts.get(bucket, 0) for bucket in READINESS_BUCKETS}


def _file_risk_profile(
    *,
    parse_ok: bool,
    parse_error_count: int,
    rule_coverage: float,
    semantic_warning_count: int,
    unhandled_count: int,
    todo_count: int,
    unresolved_import_count: int,
) -> tuple[float, str, str, list[dict[str, Any]]]:
    profile = migration_readiness_profile(
        parse_ok=parse_ok,
        parse_error_count=parse_error_count,
        rule_coverage=rule_coverage,
        semantic_warnings=[{} for _ in range(max(0, semantic_warning_count))],
        unhandled=[{} for _ in range(max(0, unhandled_count))],
        todo_count=todo_count,
        unresolved_imports=[
            {"category": "external-import"} for _ in range(max(0, unresolved_import_count))
        ],
        annotations=[],
        validation=None,
    )
    band = str(profile["risk_band"])
    return (
        float(profile["risk_score"]),
        band,
        legacy_readiness_bucket(str(profile["bucket"]), band),
        profile["reasons"],
    )


def _risk_reason_labels(items: list[dict[str, Any]]) -> list[str]:
    return [item["reason"] for item in items]


def _lowest_coverage_files(files: list[dict[str, Any]], *, limit: int = 10) -> list[dict[str, Any]]:
    ranked = sorted(
        files,
        key=lambda item: (
            item["translation"]["rule_coverage"],
            item["path"],
        ),
    )
    return [
        {
            "path": item["path"],
            "rule_coverage": item["translation"]["rule_coverage"],
            "semantic_warnings": len(item["translation"]["semantic_warnings"]),
            "unhandled": len(item["translation"]["unhandled"]),
            "unresolved_imports": len(item["unresolved_imports"]),
        }
        for item in ranked[:limit]
    ]


def _import_package(java_import: str) -> str:
    clean = java_import.removesuffix(".*")
    if "." not in clean:
        return clean
    return clean.rsplit(".", 1)[0]


def _recommended_next_commands(source: Path) -> list[str]:
    src = str(source)
    return [
        f"j2py translate {src} --no-llm --no-validate --dashboard j2py-dashboard.html",
        f"j2py doctor assess {src} --json j2py-assessment.json --html j2py-assessment.html",
        "make check",
    ]


def _class_payload(
    cls: ClassSymbol,
    signals: dict[str, dict[str, Any]],
    *,
    parent_class_name: str | None = None,
) -> dict[str, Any]:
    qualified_name = f"{parent_class_name}.{cls.name}" if parent_class_name else cls.name
    signal = signals.get(qualified_name, {})
    payload = {
        "name": cls.name,
        "qualified_name": qualified_name,
        "line": cls.line,
        "kind": class_kind(cls),
        "fields": [
            {
                "name": field.name,
                "java_type": field.java_type,
                "line": field.line,
                "static": field.is_static,
            }
            for field in cls.fields
        ],
        "methods": _method_payloads(cls, signal),
        "inner_classes": [
            _class_payload(inner, signals, parent_class_name=qualified_name)
            for inner in cls.inner_classes
        ],
    }
    for key in ("end_line", "range_source", "diagnostics", "migration_readiness"):
        if key in signal:
            payload[key] = signal[key]
    if "risk_score" in signal:
        payload["risk_score"] = signal["risk_score"]
        payload["risk_band"] = signal["risk_band"]
    return payload


def _method_payloads(cls: ClassSymbol, signal: dict[str, Any]) -> list[dict[str, Any]]:
    signal_methods = list(signal.get("methods", []))
    signal_by_line_name = {
        (method.get("line"), method.get("name")): method for method in signal_methods
    }
    used_signals: set[int] = set()
    output: list[dict[str, Any]] = []
    for method in cls.methods:
        base = {
            "name": method.name,
            "return_type": method.return_type,
            "line": method.line,
            "static": method.is_static,
            "param_types": method.param_types,
            "param_names": method.param_names,
        }
        signal_method = signal_by_line_name.get((method.line, method.name))
        if signal_method is not None:
            used_signals.add(id(signal_method))
            output.append({**base, **signal_method})
        else:
            output.append(base)
    for method in signal_methods:
        if id(method) not in used_signals:
            output.append(method)
    return sorted(output, key=lambda item: (item["line"], item["name"]))


def _annotations(root: JavaNode, imports: list[str]) -> list[dict[str, Any]]:
    imports_by_simple = {item.rsplit(".", 1)[-1]: item for item in imports}
    seen: list[dict[str, Any]] = []
    for node in root.find_all("annotation", "marker_annotation"):
        name = _annotation_name(node)
        if name is None:
            continue
        simple = name.rsplit(".", 1)[-1]
        full_name = name if "." in name else imports_by_simple.get(simple, simple)
        seen.append(
            {
                "name": name,
                "simple_name": simple,
                "full_name": full_name,
                "line": node.location.line,
                "text": _compact_text(node.text),
                "framework_candidate": simple in _FRAMEWORK_ANNOTATIONS
                or full_name.startswith(("org.springframework.", "jakarta.", "javax.")),
            }
        )
    return seen


def _annotation_name(annotation: JavaNode) -> str | None:
    name_node = annotation.child_by_field("name")
    if name_node is not None:
        return name_node.text
    for child in annotation.walk():
        if child.type in {"identifier", "scoped_identifier"}:
            return child.text
    return None


def _unresolved_import_candidates(
    symbols: FileSymbols,
    cfg: TranslationConfig,
    import_owner: set[str],
) -> list[dict[str, str]]:
    candidates: list[dict[str, str]] = []
    for item in symbols.imports:
        if item in cfg.drop_imports or item in cfg.import_map:
            continue
        if item in import_owner:
            continue
        candidates.append(
            {
                "import": item,
                "category": _import_category(item),
                "reason": "not covered by default drop_imports/import_map or project declarations",
            }
        )
    return sorted(candidates, key=lambda item: item["import"])


def _import_category(java_import: str) -> str:
    if java_import.startswith(
        (
            "org.springframework.",
            "jakarta.persistence.",
            "javax.persistence.",
            "jakarta.servlet.",
            "javax.servlet.",
        )
    ):
        return "framework-boundary"
    if java_import.startswith(("java.", "javax.", "jakarta.")):
        return "platform-boundary"
    return "external-import"


def _node_payload(node: JavaNode, *, reason: str) -> dict[str, Any]:
    return {
        "line": node.location.line,
        "node_type": node.type,
        "reason": reason,
        "text": _compact_text(node.text),
    }


def _validation_payload(validation: Any) -> dict[str, Any] | None:
    if validation is None:
        return None
    return {
        "ok": validation.ok,
        "syntax_ok": validation.syntax_ok,
        "ruff_ok": validation.ruff_ok,
        "mypy_ok": validation.mypy_ok,
        "errors": validation.syntax_errors + validation.ruff_errors + validation.mypy_errors,
    }


def _relative_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _compact_text(text: str, *, limit: int = 160) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return f"{compact[: limit - 3]}..."
