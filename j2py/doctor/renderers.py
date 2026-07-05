"""Render doctor assessment and diff payloads."""

from __future__ import annotations

import json
from html import escape
from typing import Any

from j2py.doctor.models import DoctorAssessment, DoctorDiff


def render_assessment_html(assessment: DoctorAssessment) -> str:
    payload = assessment.payload
    summary = payload["summary"]
    rows = "\n".join(_file_row(item) for item in payload["files"])
    hotspots = payload["hotspots"]
    project_structure = payload.get("project_structure")
    dependency_registry = payload.get("dependency_registry", {})
    translation_closure = payload.get("translation_closure", {})
    diagnostic_clusters = payload.get("diagnostic_clusters", [])
    high_risk_methods = hotspots.get("highest_risk_methods", [])
    high_risk_method_rows = "\n".join(_high_risk_method_row(item) for item in high_risk_methods)
    high_risk_file_rows = "\n".join(
        _high_risk_file_row(item) for item in hotspots.get("highest_risk_files", [])
    )
    action_rows = "\n".join(
        _action_item_row(item) for item in hotspots.get("highest_risk_files", [])
    )
    validation = _validation_breakdown(payload["files"])
    annotations = "\n".join(
        f"<li><code>{escape(item['name'])}</code>: {item['count']}</li>"
        for item in payload["annotation_inventory"]
    )
    imports = "\n".join(
        f"<li><code>{escape(item['import'])}</code> <span>{escape(item['category'])}</span></li>"
        for item in payload["unresolved_imports"]
    )
    commands = "\n".join(
        f"<li><code>{escape(command)}</code></li>"
        for command in payload["recommended_next_commands"]
    )
    hotspot_columns = "\n".join(
        _hotspot_list(title, items, label_key, value_key)
        for title, items, label_key, value_key in (
            ("Unhandled Node Types", hotspots["unhandled_node_types"], "node_type", "count"),
            ("Warning Reasons", hotspots["semantic_warning_reasons"], "reason", "count"),
            ("Import Packages", hotspots["unresolved_import_packages"], "package", "count"),
            ("Lowest Coverage Files", hotspots["lowest_coverage_files"], "path", "rule_coverage"),
            ("Risk Reasons", hotspots["risk_reasons"], "reason", "count"),
            ("Highest Risk Files", hotspots["highest_risk_files"], "path", "risk_score"),
        )
    )
    readiness_summary = {
        item["bucket"]: item["files"] for item in summary["readiness_distribution"]
    }
    migration_readiness_summary = {
        item["bucket"]: item["files"]
        for item in summary.get("migration_readiness_distribution", [])
    }
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>j2py doctor assessment</title>
<style>
{_ASSESSMENT_CSS}
</style>
</head>
<body>
<header>
  <h1>j2py doctor assessment</h1>
  <span>{escape(str(payload["source"]))}</span>
</header>
<main>
  <section class="summary">
    {_metric("Files", summary["files"])}
    {_metric("Methods", summary.get("methods", 0))}
    {_metric("Parse failures", summary["parse_failures"])}
    {_metric("Avg coverage", f"{summary['average_rule_coverage']:.0%}")}
    {_metric("Avg risk", f"{summary['average_risk_score']:.1f}/100")}
    {
        _metric(
            "Risk range",
            f"{summary['min_risk_score']:.1f}-{summary['max_risk_score']:.1f}",
        )
    }
    {_metric("Semantic warnings", summary["semantic_warnings"])}
    {_metric("Unhandled", summary["unhandled_diagnostics"])}
    {_metric("Unresolved imports", summary["unresolved_imports"])}
    {_metric("Ready files", readiness_summary["ready"])}
    {_metric("Manual-fix files", readiness_summary["requires_manual_fixes"])}
    {_metric("Not-ready files", readiness_summary["not_ready"])}
    {_metric("Translate-ready", migration_readiness_summary.get("ready_to_translate", 0))}
    {_metric("Needs config", migration_readiness_summary.get("needs_config", 0))}
    {_metric("Needs rules", migration_readiness_summary.get("needs_rule_work", 0))}
    {_metric("Boundaries", migration_readiness_summary.get("framework_boundary", 0))}
    {_metric("Risky methods", summary.get("risky_methods", 0))}
    {_metric("Equiv candidates", summary.get("equivalence_candidate_methods", 0))}
  </section>
  {_project_structure_section(project_structure)}
  {_dependency_registry_section(dependency_registry)}
  {_translation_closure_section(translation_closure)}
  <section>
    <h2>Action Plan Preview</h2>
    <table>
      <thead>
        <tr>
          <th>File</th>
          <th>Risk</th>
          <th>Readiness</th>
          <th>Next Action</th>
        </tr>
      </thead>
      <tbody>{action_rows or '<tr><td colspan="4">No action items found.</td></tr>'}</tbody>
    </table>
  </section>
  <section>
    <h2>Highest-Risk Files</h2>
    <table>
      <thead>
        <tr>
          <th>File</th>
          <th>Risk</th>
          <th>Band</th>
          <th>Readiness</th>
          <th>Coverage</th>
          <th>Next Action</th>
        </tr>
      </thead>
      <tbody>{
        high_risk_file_rows or '<tr><td colspan="6">No high-risk files found.</td></tr>'
    }</tbody>
    </table>
  </section>
  <section>
    <h2>High-Risk Methods</h2>
    <table>
      <thead>
        <tr>
          <th>Method</th>
          <th>File</th>
          <th>Line</th>
          <th>Risk</th>
          <th>Readiness</th>
          <th>Warnings</th>
          <th>Unhandled</th>
          <th>TODOs</th>
          <th>Equivalence</th>
        </tr>
      </thead>
      <tbody>{
        high_risk_method_rows or '<tr><td colspan="9">No high-risk methods found.</td></tr>'
    }</tbody>
    </table>
  </section>
  <section>
    <h2>Files</h2>
    <table>
      <thead>
        <tr>
          <th>File</th>
          <th>Package</th>
          <th>Parse</th>
          <th>Coverage</th>
          <th>Risk</th>
          <th>Band</th>
          <th>Readiness</th>
          <th>Next Action</th>
          <th>Warnings</th>
          <th>Unhandled</th>
          <th>Unresolved Imports</th>
        </tr>
      </thead>
      <tbody>{rows}</tbody>
    </table>
  </section>
  <section class="columns">
    <article>
      <h2>Annotations</h2>
      <ul>{annotations or "<li>No annotations found.</li>"}</ul>
    </article>
    <article>
      <h2>Boundary Candidates</h2>
      <ul>{imports or "<li>No unresolved imports found.</li>"}</ul>
    </article>
  </section>
  <section>
    <h2>Hotspots</h2>
    <div class="columns">{hotspot_columns}</div>
  </section>
  <section>
    <h2>Diagnostic Clusters</h2>
    <div class="columns">{_diagnostic_cluster_cards(diagnostic_clusters)}</div>
  </section>
  <section>
    <h2>Validation Breakdown</h2>
    <div class="summary">
      {_metric("Included files", validation["included"])}
      {_metric("Passed", validation["passed"])}
      {_metric("Failed", validation["failed"])}
      {_metric("Not included", validation["not_included"])}
    </div>
    <div class="columns">{_validation_failure_cards(validation["failures"])}</div>
  </section>
  <section>
    <h2>Recommended Next Commands</h2>
    <ul>{commands}</ul>
  </section>
</main>
</body>
</html>
"""


def render_config_suggestions(assessment: DoctorAssessment) -> str:
    payload = assessment.payload
    suggestions = payload["config_suggestions"]
    lines = [
        "# Generated by j2py doctor.",
        "# Review these advisory suggestions before copying them into j2py config.",
        "schema_version: 1",
        f"source: {_yaml_scalar(str(payload['source']))}",
        "config_suggestions:",
    ]
    for key in ("import_map", "type_map", "annotation_map"):
        lines.append(f"  {key}:")
        items = suggestions[key]
        if not items:
            lines.append("    []")
            continue
        for item in items:
            lines.append("    -")
            for item_key in sorted(item):
                lines.append(f"      {item_key}: {_yaml_scalar(item[item_key])}")
    return "\n".join(lines) + "\n"


def render_doctor_diff_text(diff: DoctorDiff) -> str:
    payload = diff.payload
    summary_delta = payload["summary_delta"]
    lines = [
        "Doctor assessment diff",
        f"Before: {payload['before_source']}",
        f"After: {payload['after_source']}",
        "",
        "Summary delta:",
    ]
    for key in sorted(summary_delta):
        delta = summary_delta[key]
        if isinstance(delta, float):
            lines.append(f"  {key}: {delta:+.3f}")
        else:
            lines.append(f"  {key}: {delta:+}")
    lines.extend(
        [
            "",
            f"Regression summary: {'pass' if payload['regression_summary']['passed'] else 'fail'}",
            f"Risk delta: avg {payload['risk_delta']['average_risk_score_delta']:+.1f}, "
            f"max {payload['risk_delta']['max_risk_score_delta']:+.1f}, "
            f"regressed files {payload['risk_delta']['regressed_file_count']}",
            f"Parse failures: {len(payload['parse_failures']['removed'])} removed, "
            f"{len(payload['parse_failures']['added'])} added",
            f"Unresolved imports: {len(payload['unresolved_imports']['removed'])} removed, "
            f"{len(payload['unresolved_imports']['added'])} added",
            f"Semantic warnings: {len(payload['semantic_warnings']['removed'])} removed, "
            f"{len(payload['semantic_warnings']['added'])} added",
            f"Unhandled diagnostics: {len(payload['unhandled_diagnostics']['removed'])} removed, "
            f"{len(payload['unhandled_diagnostics']['added'])} added",
            f"Diagnostic clusters: {len(payload['diagnostic_clusters']['removed'])} removed, "
            f"{len(payload['diagnostic_clusters']['added'])} added",
        ]
    )
    dependency_boundaries = payload.get("dependency_boundaries", {})
    if dependency_boundaries:
        lines.extend(
            [
                f"Dependency boundaries: {len(dependency_boundaries.get('removed', []))} removed, "
                f"{len(dependency_boundaries.get('added', []))} added",
            ]
        )
        category_delta = dependency_boundaries.get("category_delta", [])
        if category_delta:
            lines.extend(["", "Dependency boundary category delta:"])
            for item in category_delta:
                lines.append(
                    f"  {item['category']}: {item['before']} -> {item['after']} ({item['delta']:+})"
                )
    readiness_delta = payload.get("readiness_delta", {}).get("migration", [])
    if readiness_delta:
        lines.extend(["", "Migration readiness delta:"])
        for item in readiness_delta:
            lines.append(
                f"  {item['bucket']}: {item['before']} -> {item['after']} ({item['delta']:+})"
            )
    config = payload.get("config_suggestions", {})
    if config:
        lines.extend(["", "Config suggestions:"])
        for family in ("import_map", "type_map", "annotation_map"):
            items = config.get(family, {})
            lines.append(
                f"  {family}: {len(items.get('resolved', []))} resolved, "
                f"{len(items.get('added', []))} added"
            )
    if payload.get("validation_status_changes"):
        lines.extend(["", "Validation status changes:"])
        for item in payload["validation_status_changes"][:20]:
            lines.append(f"  {item['path']}: {item['before']} -> {item['after']}")
    if payload.get("improved_files"):
        lines.extend(["", "Top improved files:"])
        for item in payload["improved_files"][:10]:
            lines.append(_diff_file_line(item))
    if payload.get("regressed_files"):
        lines.extend(["", "Top regressed files:"])
        for item in payload["regressed_files"][:10]:
            lines.append(_diff_file_line(item))
    changed_files = payload["file_changes"]["changed"]
    if changed_files:
        lines.extend(["", "Changed files:"])
        for item in changed_files[:20]:
            line = (
                f"  {item['path']}: coverage {item['rule_coverage_delta']:+.3f}, "
                f"warnings {item['semantic_warnings_delta']:+}, "
                f"unhandled {item['unhandled_delta']:+}, "
                f"unresolved imports {item['unresolved_imports_delta']:+}, "
                f"boundaries {item.get('dependency_boundaries_delta', 0):+}, "
                f"risk {item['risk_score_delta']:+.1f}, "
                f"readiness {item['readiness_bucket_before']} -> {item['readiness_bucket_after']}"
            )
            if (
                item["risk_score_delta"] == 0.0
                and item["readiness_bucket_before"] == item["readiness_bucket_after"]
            ):
                line = (
                    f"  {item['path']}: coverage {item['rule_coverage_delta']:+.3f}, "
                    f"warnings {item['semantic_warnings_delta']:+}, "
                    f"unhandled {item['unhandled_delta']:+}, "
                    f"unresolved imports {item['unresolved_imports_delta']:+}, "
                    f"boundaries {item.get('dependency_boundaries_delta', 0):+}"
                )
            lines.append(line)
    return "\n".join(lines) + "\n"


def _yaml_scalar(value: str) -> str:
    return json.dumps(value)


def _metric(label: str, value: object) -> str:
    return f"<article><span>{escape(label)}</span><strong>{escape(str(value))}</strong></article>"


def _file_row(item: dict[str, Any]) -> str:
    translation = item["translation"]
    readiness = item.get("migration_readiness", {})
    risk_band = escape(item["risk_band"])
    return f"""
<tr class="risk-{risk_band}">
  <td>{escape(item["path"])}</td>
  <td>{escape(item["package"])}</td>
  <td>{"pass" if item["parse_ok"] else "fail"}</td>
  <td>{translation["rule_coverage"]:.0%}</td>
  <td>{item["risk_score"]:.1f}</td>
  <td>{risk_band}</td>
  <td>{escape(str(readiness.get("bucket", item["readiness_bucket"])))}</td>
  <td>{escape(str(readiness.get("next_action", "")))}</td>
  <td>{len(translation["semantic_warnings"])}</td>
  <td>{len(translation["unhandled"])}</td>
  <td>{len(item["unresolved_imports"])}</td>
</tr>"""


def _high_risk_file_row(item: dict[str, Any]) -> str:
    risk_band = escape(str(item.get("risk_band", "")))
    return f"""
<tr class="risk-{risk_band}">
  <td><code>{escape(str(item.get("path", "")))}</code></td>
  <td>{float(item.get("risk_score", 0.0)):.1f}</td>
  <td>{risk_band}</td>
  <td>{escape(str(item.get("migration_bucket", item.get("readiness_bucket", ""))))}</td>
  <td>{float(item.get("rule_coverage", 0.0)):.0%}</td>
  <td>{escape(str(item.get("next_action", "")))}</td>
</tr>"""


def _action_item_row(item: dict[str, Any]) -> str:
    return f"""
<tr>
  <td><code>{escape(str(item.get("path", "")))}</code></td>
  <td>{float(item.get("risk_score", 0.0)):.1f}</td>
  <td>{escape(str(item.get("migration_bucket", "")))}</td>
  <td>{escape(str(item.get("next_action", "")))}</td>
</tr>"""


def _high_risk_method_row(item: dict[str, Any]) -> str:
    candidate = "candidate" if item.get("equivalence_candidate") else ""
    return f"""
<tr>
  <td><code>{escape(str(item.get("signature", "")))}</code></td>
  <td>{escape(str(item.get("path", "")))}</td>
  <td>{escape(str(item.get("line", "")))}</td>
  <td>{float(item.get("risk_score", 0.0)):.1f}</td>
  <td>{escape(str(item.get("readiness_bucket", "")))}</td>
  <td>{escape(str(item.get("semantic_warnings", 0)))}</td>
  <td>{escape(str(item.get("unhandled", 0)))}</td>
  <td>{escape(str(item.get("todos", 0)))}</td>
  <td>{escape(candidate)}</td>
</tr>"""


def _project_structure_section(project_structure: dict[str, Any] | None) -> str:
    if not project_structure:
        return ""
    build_systems = ", ".join(project_structure.get("build_systems", [])) or "none"
    java_level = project_structure.get("java_language_level") or "unknown"
    warnings = "\n".join(
        f"<li>{escape(str(item))}</li>" for item in project_structure.get("warnings", [])
    )
    modules = "\n".join(_project_module_card(module) for module in project_structure["modules"])
    return f"""
  <section>
    <h2>Project Structure</h2>
    <div class="summary">
      {_metric("Build systems", build_systems)}
      {_metric("Modules", len(project_structure["modules"]))}
      {_metric("Java level", java_level)}
      {_metric("Project root", project_structure.get("root", "."))}
    </div>
    <div class="columns">{modules}</div>
    {f"<ul>{warnings}</ul>" if warnings else ""}
  </section>"""


def _project_module_card(module: dict[str, Any]) -> str:
    build_files = _inline_code_list(module.get("build_files", []), "No build files.")
    source_roots = _inline_code_list(module.get("source_roots", []), "No source roots.")
    test_roots = _inline_code_list(module.get("test_roots", []), "No test roots.")
    generated_roots = _inline_code_list(
        module.get("generated_source_roots", []),
        "No generated source roots.",
    )
    build_systems = ", ".join(module.get("build_systems", [])) or "none"
    java_level = module.get("java_language_level") or "unknown"
    return f"""
<article>
  <h3>{escape(str(module.get("name", "")))}</h3>
  <p><strong>Path:</strong> <code>{escape(str(module.get("path", ".")))}</code></p>
  <p>
    <strong>Build:</strong> {escape(build_systems)};
    <strong>Java:</strong> {escape(java_level)}
  </p>
  <h4>Build files</h4>
  <ul>{build_files}</ul>
  <h4>Source roots</h4>
  <ul>{source_roots}</ul>
  <h4>Test roots</h4>
  <ul>{test_roots}</ul>
  <h4>Generated roots</h4>
  <ul>{generated_roots}</ul>
</article>"""


def _dependency_registry_section(dependency_registry: dict[str, Any]) -> str:
    summary = dependency_registry.get("reference_summary", {})
    build_metadata = dependency_registry.get("build_metadata", {})
    if not summary and not build_metadata:
        return ""
    categories = _count_list(summary.get("categories", {}), "No dependency boundaries.")
    handlings = _count_list(summary.get("handlings", {}), "No handling decisions.")
    dependencies = build_metadata.get("dependencies", [])
    dependency_empty_row = '<tr><td colspan="3">No build dependencies found.</td></tr>'
    dependency_rows = "\n".join(
        "<tr>"
        f"<td><code>{escape(str(item.get('artifact', '')))}</code></td>"
        f"<td>{escape(str(item.get('scope', '')))}</td>"
        f"<td><code>{escape(str(item.get('declared_in', '')))}</code></td>"
        "</tr>"
        for item in dependencies[:12]
    )
    return f"""
  <section>
    <h2>Dependency Registry</h2>
    <div class="summary">
      {_metric("References", summary.get("references", 0))}
      {_metric("Build dependencies", len(dependencies))}
      {_metric("Project symbols", len(dependency_registry.get("symbols", {})))}
      {_metric("Ambiguous names", _ambiguous_simple_name_count(dependency_registry))}
    </div>
    <div class="columns">
      <article>
        <h3>Boundary Categories</h3>
        <ul>{categories}</ul>
      </article>
      <article>
        <h3>Handling Decisions</h3>
        <ul>{handlings}</ul>
      </article>
    </div>
    <table>
      <thead>
        <tr><th>Artifact</th><th>Scope</th><th>Declared In</th></tr>
      </thead>
      <tbody>{dependency_rows or dependency_empty_row}</tbody>
    </table>
  </section>"""


def _translation_closure_section(translation_closure: dict[str, Any]) -> str:
    if not translation_closure:
        return ""
    required = translation_closure.get("required_project_files", [])
    already_in_scope = translation_closure.get("already_in_scope", [])
    ambiguous = translation_closure.get("missing_or_ambiguous_project_symbols", [])
    cycle_warnings = translation_closure.get("cycle_warnings", [])
    required_empty_row = '<tr><td colspan="3">No out-of-scope project files required.</td></tr>'
    required_rows = "\n".join(
        "<tr>"
        f"<td><code>{escape(str(item.get('path', '')))}</code></td>"
        f"<td>{escape(', '.join(str(symbol) for symbol in item.get('symbols', [])))}</td>"
        f"<td>{escape(', '.join(str(path) for path in item.get('used_by', [])))}</td>"
        "</tr>"
        for item in required[:12]
    )
    ambiguous_items = "\n".join(
        "<li>"
        f"<code>{escape(str(item.get('reference', '')))}</code>: "
        f"{escape(str(item.get('reason', '')))}"
        "</li>"
        for item in ambiguous[:12]
    )
    cycle_items = "\n".join(f"<li>{escape(str(item))}</li>" for item in cycle_warnings[:12])
    return f"""
  <section>
    <h2>Translation Closure</h2>
    <div class="summary">
      {_metric("Selected files", len(translation_closure.get("selected_files", [])))}
      {_metric("Required files", len(required))}
      {_metric("Already in scope", len(already_in_scope))}
      {_metric("Ambiguous symbols", len(ambiguous))}
      {_metric("Cycle warnings", len(cycle_warnings))}
    </div>
    <table>
      <thead>
        <tr><th>Required File</th><th>Symbols</th><th>Used By</th></tr>
      </thead>
      <tbody>{required_rows or required_empty_row}</tbody>
    </table>
    <div class="columns">
      <article>
        <h3>Missing or Ambiguous Project Symbols</h3>
        <ul>{ambiguous_items or "<li>No missing or ambiguous project symbols.</li>"}</ul>
      </article>
      <article>
        <h3>Cycle Warnings</h3>
        <ul>{cycle_items or "<li>No dependency cycle warnings.</li>"}</ul>
      </article>
    </div>
  </section>"""


def _count_list(counts: dict[str, Any], empty: str) -> str:
    rows = "\n".join(
        f"<li><code>{escape(str(key))}</code>: {escape(str(value))}</li>"
        for key, value in counts.items()
        if value
    )
    return rows or f"<li>{escape(empty)}</li>"


def _ambiguous_simple_name_count(dependency_registry: dict[str, Any]) -> int:
    simple_names = dependency_registry.get("simple_names", {})
    if not isinstance(simple_names, dict):
        return 0
    return sum(
        1 for item in simple_names.values() if isinstance(item, dict) and item.get("ambiguous")
    )


def _inline_code_list(items: list[str], empty: str) -> str:
    rows = "\n".join(f"<li><code>{escape(str(item))}</code></li>" for item in items)
    return rows or f"<li>{escape(empty)}</li>"


def _hotspot_list(
    title: str,
    items: list[dict[str, Any]],
    label_key: str,
    value_key: str = "count",
) -> str:
    def _resolve_value(item: dict[str, Any]) -> str:
        if value_key == "rule_coverage" and "rule_coverage" in item:
            return f"{item['rule_coverage']:.0%}"
        return str(item.get(value_key, _hotspot_value(item)))

    rows = "\n".join(
        f"<li><code>{escape(str(item[label_key]))}</code>: {escape(_resolve_value(item))}</li>"
        for item in items
    )
    return f"""
<article>
  <h3>{escape(title)}</h3>
  <ul>{rows or "<li>No hotspots found.</li>"}</ul>
</article>"""


def _diagnostic_cluster_cards(clusters: list[dict[str, Any]]) -> str:
    if not clusters:
        return "<article><p>No recurring diagnostic clusters detected.</p></article>"

    cards = []
    for cluster in clusters[:12]:
        node_types = ", ".join(escape(node) for node in cluster.get("node_types", []))
        owner_hints = ", ".join(escape(item) for item in cluster.get("owner_hints", []))
        files = "\n".join(
            f"<li>{escape(item['path'])}: {item['count']}</li>"
            for item in cluster.get("affected_files", [])
            if item.get("count", 0) > 0
        )
        files = files or "<li>No file hits.</li>"
        samples = "\n".join(
            "<li>"
            f"{escape(str(item.get('path', '')))}:{escape(str(item.get('line', '')))} "
            f"<code>{escape(str(item.get('node_type', '')))}</code> "
            f"{escape(str(item.get('text', '')))}"
            "</li>"
            for item in cluster.get("sample_locations", [])[:3]
        )
        occurrence_text = (
            f"{escape(str(cluster.get('count', 0)))} occurrences across "
            f"{len(cluster.get('affected_files', []))} file(s)."
        )
        cards.append(
            f"""
<article>
  <h3>{escape(cluster.get("reason", cluster.get("cluster_id", "diagnostic")))}</h3>
  <p>{occurrence_text}</p>
  <p><strong>Node types:</strong> {node_types or "unknown"}.</p>
  <p><strong>Owner hint:</strong> {owner_hints or "unknown"}.</p>
  <h4>Top files</h4>
  <ul>{files}</ul>
  <h4>Samples</h4>
  <ul>{samples}</ul>
</article>"""
        )
    return "\n".join(cards)


def _hotspot_value(item: dict[str, Any]) -> str:
    if "rule_coverage" in item:
        return f"{item['rule_coverage']:.0%}"
    if "risk_score" in item:
        return f"{item['risk_score']:.1f}"
    if "files" in item:
        return str(item["files"])
    return ""


def _validation_breakdown(files: list[dict[str, Any]]) -> dict[str, Any]:
    failures: list[dict[str, Any]] = []
    breakdown: dict[str, Any] = {
        "included": 0,
        "passed": 0,
        "failed": 0,
        "not_included": 0,
        "failures": failures,
    }
    for item in files:
        translation = item.get("translation", {})
        validation = translation.get("validation") if isinstance(translation, dict) else None
        if validation is None:
            breakdown["not_included"] += 1
            continue
        breakdown["included"] += 1
        if isinstance(validation, dict) and validation.get("ok") is True:
            breakdown["passed"] += 1
        else:
            breakdown["failed"] += 1
            failures.append(
                {
                    "path": item.get("path", ""),
                    "errors": validation.get("errors", []) if isinstance(validation, dict) else [],
                }
            )
    return breakdown


def _validation_failure_cards(failures: list[dict[str, Any]]) -> str:
    if not failures:
        return "<article><p>No validation failures reported.</p></article>"
    cards = []
    for item in failures[:8]:
        errors = "\n".join(
            f"<li><code>{escape(str(error))}</code></li>" for error in item.get("errors", [])[:5]
        )
        cards.append(
            f"""
<article>
  <h3>{escape(str(item.get("path", "")))}</h3>
  <ul>{errors or "<li>No error details.</li>"}</ul>
</article>"""
        )
    return "\n".join(cards)


def _diff_file_line(item: dict[str, Any]) -> str:
    return (
        f"  {item['path']}: coverage {item['rule_coverage_delta']:+.3f}, "
        f"risk {item['risk_score_delta']:+.1f}, "
        f"readiness {item['migration_bucket_before']} -> {item['migration_bucket_after']}"
    )


_ASSESSMENT_CSS = """
:root {
  color-scheme: light;
  --bg: #f7f8fa;
  --ink: #18202a;
  --muted: #667085;
  --line: #d9dee7;
  --panel: #ffffff;
}
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font: 14px/1.5 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
}
header {
  display: flex;
  justify-content: space-between;
  gap: 24px;
  align-items: baseline;
  padding: 24px 32px;
  background: #111827;
  color: white;
}
h1, h2 { margin: 0; }
h3 { margin: 0 0 8px; }
main { padding: 24px 32px 40px; }
section {
  margin: 0 0 24px;
  padding: 20px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 6px;
}
.summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}
.summary article {
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 12px;
}
.summary span { display: block; color: var(--muted); }
.summary strong { font-size: 22px; }
.columns {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 16px;
}
table { width: 100%; border-collapse: collapse; margin-top: 12px; }
th, td { text-align: left; border-bottom: 1px solid var(--line); padding: 8px; }
th { color: var(--muted); font-weight: 600; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
li span { color: var(--muted); }
.risk-high td, .risk-critical td { background: #fff4ed; }
.risk-medium td { background: #fffbed; }
.risk-low td { background: #f8fbff; }
"""
