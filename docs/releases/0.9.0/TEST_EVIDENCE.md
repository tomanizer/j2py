# 0.9.0 release test coverage inventory

This inventory maps release-facing 0.9.0 claims to the checked-in evidence that backs
them. It is a maintenance aid for the release notes, README, case studies, wiring docs,
doctor docs, and Spring conversion guide; it does not expand product scope.

## Claim-to-evidence map

| Release-facing claim | Primary docs | Test, fixture, or smoke evidence |
|---|---|---|
| Core Java-to-Python translation produces reviewable Python for common classes, methods, constructors, fields, records, enums, interfaces, overloads, streams, control flow, collection calls, JDK calls, and package-ordered directory translation. | `docs/GETTING_STARTED.md`, `docs/CLI.md`, `docs/ARCHITECTURE.md`, `docs/OUTPUT_REVIEW.md` | `make check`; `tests/translate/skeleton/`; `tests/translate/test_*.py`; `tests/fixtures/java/`; `tests/fixtures/python/`; `tests/equivalence/` |
| Rule-layer correctness fixes since 0.8.1: defaultless switch expressions, `for`-initializer update expressions, comment-insensitive binary expressions, collection allocation-hint constructors, quote-bearing character literals, and better numeric/map type evidence. | `CHANGELOG.md`, `docs/releases/0.9.0/RELEASE_NOTES.md` | `tests/translate/skeleton/test_expressions.py`; `tests/translate/skeleton/test_streams.py`; `tests/targets/` graduated fixtures; `tests/fixtures/corpus/*-dense-baseline.json` drift gates; `make release-check` |
| The translator does not crash on any committed Java fixture or on seeded mutations of those fixtures. | `CHANGELOG.md`, `docs/developer/VALIDATION_GATES.md` | `tests/translate/test_crash_resilience.py`; `J2PY_FUZZ_ROUNDS` deep mode; `make check` |
| Output validation supports explicit `syntax`, `lint`, and `full` tiers and an opt-in mypy daemon. | `docs/CLI.md`, `docs/CONFIGURATION.md` | `tests/validate/test_checks.py::test_validate_source_syntax_tier_skips_tool_checks`; `tests/validate/test_checks.py::test_validate_source_lint_tier_runs_ruff_and_skips_mypy`; `make check` |
| Incremental directory translation retranslates files with missing state entries and preserves confidence and LLM provenance for skipped files. | `docs/CLI.md` | `tests/test_pipeline.py::test_translate_directory_incremental_retranslates_missing_state_entry`; `tests/test_pipeline.py::test_incremental_state_round_trips_skipped_confidence_and_llm` |
| Translation output includes review artifacts: confidence, structured diagnostics, TODO markers, HTML reports, dashboards, and comparison reports. | `docs/OUTPUT_REVIEW.md`, `docs/CLI.md` | `tests/test_report.py`; `tests/cli/test_main.py`; `tests/test_pipeline.py`; `tests/fixtures/java/PartialUnsupported.java` |
| Project assessment works through `j2py doctor`, JSON and HTML reports, conservative config suggestions, diffs, and SARIF export. | `docs/DOCTOR.md`, `docs/SARIF.md`, `docs/CLI.md` | `tests/test_doctor.py`; `tests/test_sarif.py`; `tests/cli/test_main.py::test_cli_doctor_writes_json_and_html_assessment`; `tests/cli/test_main.py::test_cli_sarif_writes_report_from_doctor_assessment` |
| `j2py doctor` builds a dependency registry, classifies every import boundary, reads Maven `pom.xml` dependencies without running Maven, and reports advisory translation-closure and stub-candidate data. | `docs/DOCTOR.md`, `docs/SARIF.md` | `tests/test_doctor.py::test_doctor_dependency_registry_indexes_project_symbols_outside_assessment_root`; `tests/test_doctor.py::test_doctor_dependency_boundaries_classify_import_handling`; `tests/test_doctor.py::test_doctor_dependency_boundaries_use_maven_build_metadata`; `tests/test_sarif.py` |
| Optional LLM completion and review are available, while normal tests and release gates remain useful without live provider calls. | `docs/CLI.md`, `docs/OUTPUT_REVIEW.md`, `docs/LLM_HARVEST.md`, `docs/RELEASING.md` | `pyproject.toml` excludes `live_llm` from normal pytest; `make check`; `make release-check`; `tests/llm/test_client.py`; `tests/llm/test_llm_pipeline_repair.py`; `tests/llm/test_e2e_llm.py` is explicitly marked `live_llm` and run only through on-demand Make targets |
| Framework lowering lives under `j2py.framework_plugins` and is reached from core translation only through `j2py.translate.framework_dispatch`. | `docs/ARCHITECTURE.md`, `docs/FRAMEWORK_PLUGINS.md` | `tests/test_import_boundary.py::test_framework_lowering_modules_live_outside_translate`; `tests/test_import_boundary.py::test_translate_imports_framework_plugins_only_through_seam`; `tests/test_import_boundary.py::test_core_does_not_import_framework_plugins` |
| Spring conversion scaffolding is opt-in through `annotation_map_preset: spring`, `SpringWiringPlugin`, sidecars, `j2py-wire generate`, and `j2py-wire validate`. | `docs/SPRING_CONVERSION.md`, `docs/FRAMEWORK_PLUGINS.md`, `docs/SPRING_CONVERSION.md#wiring-metadata-profile` | `tests/translate/skeleton/test_annotation_visibility.py`; `tests/translate/skeleton/test_spring_wiring_plugin.py`; `tests/test_spring_wiring_metadata_profile.py`; `tests/wire/test_cli.py`; `tests/wire/test_fastapi_target.py`; `tests/wire/test_validation.py`; `tests/integration/test_petclinic_smoke.py`; `make test-spring-smoke` |
| Wiring sidecars use one versioned schema contract in `j2py.wiring_contract`, and translator-written sidecars round-trip through the `j2py-wire` loader. `j2py-wire` subcommands share one exit-code contract. | `docs/WIRING.md`, `docs/developer/WIRING_TARGETS.md` | `tests/translate/skeleton/test_spring_wiring_plugin.py::test_spring_wiring_sidecar_round_trips_through_wire_loader`; `tests/wire/test_wire_loader.py`; `tests/wire/test_cli.py`; `tests/wire/test_validation.py` |
| Additional `j2py-wire` targets generate reviewable FastAPI, plain provider, SQLAlchemy persistence, and Pydantic Settings scaffolds from sidecars without owning project runtime policy. | `docs/WIRING.md`, `docs/developer/WIRING_TARGETS.md`, `docs/SPRING_CONVERSION.md` | `tests/wire/`; `tests/wire/test_fastapi_target.py`; `tests/wire/test_cli.py`; `tests/wire/test_validation.py`; `make test-spring-smoke` |
| Spring XML bean definition ingestion preserves legacy bean metadata in sidecars for downstream project-owned wiring. | `docs/SPRING_CONVERSION.md`, `docs/FRAMEWORK_PLUGINS.md` | `tests/translate/skeleton/test_spring_wiring_plugin.py`; `tests/test_spring_wiring_metadata_profile.py`; `tests/wire/test_spring_xml.py` |
| JPA and Spring repository scaffolding emit reviewable SQLAlchemy-oriented output for supported patterns. | `docs/examples/SPRING_MAPPING_COOKBOOK.md`, `docs/SPRING_CONVERSION.md` | `tests/translate/skeleton/test_fields_enums.py::test_spring_data_repository_lowers_to_session_backed_class`; `tests/fixtures/java/SpringDataRepository.java`; `tests/fixtures/python/SpringDataRepository.py`; `tests/fixtures/corpus/spring-app/OrderEntity.java` |
| Spring JDBC support lowers supported `JdbcTemplate` and `NamedParameterJdbcTemplate` calls to SQLAlchemy Core scaffolds. | `docs/examples/SPRING_MAPPING_COOKBOOK.md`, `docs/SPRING_CONVERSION.md#wiring-metadata-profile` | `tests/translate/test_jdbc_sqlalchemy_calls.py`; `tests/fixtures/java/JdbcTemplateSqlAlchemyScaffold.java` |
| Supported RowMapper shapes lower deterministically, while unsupported callback or method-reference cases remain explicit TODOs. | `docs/examples/SPRING_MAPPING_COOKBOOK.md` | `tests/translate/test_jdbc_row_mapper.py`; `tests/fixtures/java/JdbcRowMapperScaffold.java`; `tests/translate/test_jdbc_row_mapper.py::test_unsupported_row_mapper_method_reference_remains_explicit_todo` |
| Raw JDBC, native driver bridges, framework container behavior, and production SQLAlchemy engine or session policy remain project-owned boundaries. | `docs/POSITIONING.md`, `docs/examples/SPRING_MAPPING_COOKBOOK.md`, `docs/releases/0.9.0/RELEASE_NOTES.md` | `tests/translate/test_platform_imports.py::test_raw_jdbc_fixture_preserves_boundaries_without_java_imports`; `tests/fixtures/java/RawJdbcBoundary.java`; `tests/translate/skeleton/test_spring_wiring_plugin.py::test_jdbc_bean_methods_emit_topology_metadata_and_boundary_warning` |
| External case studies provide bounded runtime evidence for java-semver, Commons Text, Apache Commons Codec `Hex`, Commons Lang tuples, and Guava `Strings` without claiming full-library automatic migration. | `docs/CASE_STUDY_JSEMVER.md`, `docs/CASE_STUDY_COMMONS_TEXT_CASEUTILS.md`, `docs/CASE_STUDY_COMMONS_CODEC_HEX.md`, `docs/CASE_STUDY_COMMONS_LANG_TUPLE.md`, `docs/CASE_STUDY_GUAVA_BASE_STRINGS.md` | `tests/case_study/test_jsemver_case_study.py`; `tests/case_study/test_commons_text_caseutils_case_study.py`; `tests/case_study/test_commons_text_wordutils_case_study.py`; `tests/case_study/test_commons_codec_hex_case_study.py`; `tests/case_study/test_guava_base_strings_case_study.py`; `tests/fixtures/case_study/` |
| Package metadata supports core installs, optional Spring trial installs, and optional LLM-provider extras without pulling Spring runtime dependencies into the default import path. | `docs/INSTALL.md`, `docs/RELEASING.md`, `docs/releases/0.9.0/RELEASE_NOTES.md` | `tests/packaging/test_pyproject_dependencies.py`; `make release-check`; `dist-check`; publish workflow `release-test` and `release-dist` jobs |
| Release validation exercises the normal test suite, graduated target contracts, behavior corpus, Spring smoke, version checks, import smoke, package build, sdist hygiene, and twine metadata checks. | `docs/RELEASING.md`, `docs/releases/0.9.0/RELEASE_NOTES.md` | `make release-check`; `Makefile`; `.github/workflows/publish.yml`; `tests/test_ci_workflows.py`; `tests/packaging/test_check_sdist_hygiene.py`; `tests/packaging/test_check_release_versions.py` |

## Current unsupported-boundary checks

Unsupported release-facing boundaries are covered by explicit TODO or diagnostic checks:

- Raw `java.sql` / `javax.sql` imports do not become Java module imports; they lower to
  placeholders plus a JDBC-boundary TODO unless project `import_map` config supplies a
  concrete Python target.
- Unsupported RowMapper callback and method-reference shapes emit
  `TODO(j2py): JdbcTemplate RowMapper/callback requires manual mapper port; lower to
  SQLAlchemy row mapping or a project DB facade`.
- Spring JDBC bean topology is metadata, not a generated engine/session lifecycle.
- `j2py-wire validate` reports missing project runtime providers, such as session
  factories, as wiring findings rather than pretending to own that runtime policy.
- `j2py doctor` translation-closure and stub-candidate output is advisory; it does not
  change what `j2py translate` emits and does not generate stubs.

## Release maintenance notes

When editing 0.9.0 release-facing docs:

1. Keep each headline claim tied to one of the rows above, or add a new row with focused
   test, fixture, smoke, or documented command evidence.
2. Prefer small Java fixtures over broad synthetic examples when a claim needs new
   coverage.
3. Keep live LLM provider calls out of `make check`, `make release-test`, and
   `make release-check`; live probes belong behind explicit `live_llm` targets only.
4. If a documented behavior is intentionally unsupported, test the TODO or diagnostic
   boundary instead of silently weakening the output.
