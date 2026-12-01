# 0.9.0 release docs audit

This page records the release-facing documentation audit for 0.9.0. It is a checkpoint,
not a new product contract: the authoritative behavior remains the live CLI, config
schema, checked-in fixtures, generated output, and release gates.

## Scope

The audit covered:

- `README.md`
- `docs/INSTALL.md`
- `docs/GETTING_STARTED.md`
- `docs/CLI.md`
- `docs/CONFIGURATION.md`
- `docs/DOCTOR.md`
- `docs/SARIF.md`
- `docs/WIRING.md`
- `docs/SPRING_CONVERSION.md`
- `docs/examples/SPRING_MAPPING_COOKBOOK.md`
- `docs/FRAMEWORK_PLUGINS.md`
- `docs/SPRING_CONVERSION.md#wiring-metadata-profile`
- `docs/POSITIONING.md`
- `docs/PRODUCT_REQUIREMENTS.md`
- `docs/CASE_STUDY_JSEMVER.md`
- `docs/CASE_STUDY_COMMONS_TEXT_CASEUTILS.md`
- `docs/CASE_STUDY_COMMONS_CODEC_HEX.md`
- `docs/CASE_STUDY_COMMONS_LANG_TUPLE.md`
- `docs/CASE_STUDY_GUAVA_BASE_STRINGS.md`

## Findings fixed in the release PR

- `README.md` showed `j2py doctor project/` in the advanced path. Since `j2py doctor`
  became a command group after 0.8.1, that form fails with `No such command`. The README
  now shows `j2py doctor assess project/`, and `CHANGELOG.md` records the change as a
  breaking CLI change with the replacement command.
- The 0.8.1 diagnostics audit quoted two messages that do not exist in the code. The
  0.9.0 diagnostics audit quotes the emitted `Math.incrementExact` warning and describes
  Spring XML ingestion as sidecar output.
- The 0.8.1 test evidence inventory cited `tests/fixtures/python/JdbcTemplateSqlAlchemyScaffold.py`
  and `tests/fixtures/python/JdbcRowMapperScaffold.py`, which have never existed. The
  0.9.0 inventory cites the Java fixtures and focused tests only; every other cited path
  and test name was checked to exist.

A search of tracked Markdown, Python, TypeScript, and JSON files outside older release
records found no other bare `j2py doctor <path>` invocations.

## Verified command surface

Each command below exited `0` from the release worktree environment:

```bash
j2py --help
j2py translate --help
j2py analyze --help
j2py compare --help
j2py watch --help
j2py dashboard --help
j2py doctor --help
j2py sarif --help
j2py-wire --help
j2py-wire list --help
j2py-wire ingest --help
j2py-wire generate --help
j2py-wire validate --help
```

Observed command contract:

- `j2py` commands: `translate`, `dashboard`, `sarif`, `watch`, `analyze`, `compare`,
  and `doctor`;
- `j2py doctor` subcommands: `assess`, `gate`, `diff`, and `advise`;
- `j2py translate` exposes `--validation-tier` alongside `--validate/--no-validate`;
- `j2py-wire` commands: `list`, `ingest`, `generate`, and `validate`;
- `j2py-wire generate --target` choices: `fastapi`, `providers`, `pydantic-settings`,
  and `sqlalchemy`, defaulting to `fastapi`;
- generated wiring default output directory: `wiring`;
- validation formats: `text` and `json`;
- validation exit codes: `0` for clean, `1` for warnings only, `2` for errors.

Compared with v0.8.1, CLI option names and `TranslationConfig` fields are additive only
(new doctor gate thresholds, `--fail-on-regression`, `--output-format`, `--profile`,
`--provider`, `--validation-tier`, `validation_tier`, and `validation_use_mypy_daemon`).
The `doctor` command-group change is the only breaking CLI surface change.

## Verified config contract

The docs were checked against `TranslationConfig` in `j2py/config/loader.py`.

Important release-facing boundaries:

- Spring behavior is never enabled by default.
- `annotation_map_preset: spring` is explicit opt-in marker lowering.
- `framework_plugins` accepts trusted Python plugin objects and therefore requires a
  trusted Python config file.
- YAML, TOML, and `pyproject.toml` can set scalar and mapping config, including
  `emit_wiring_metadata`, but they cannot carry plugin instances.
- Python config files are not auto-discovered; pass them explicitly with `--config`.
- Imported plugin classes in Python config should use private aliases so the loader does
  not treat them as public config keys.
- `validation_tier` and `validation_use_mypy_daemon` are optional; the default
  validation behavior is unchanged.

## Verified generated output

Representative fixture output was regenerated from the release worktree. Paths below use
`/private/tmp/j2py-doc-audit` as a stand-in for the scratch directory used in the run.

```bash
j2py translate tests/fixtures/java/JdbcTemplateSqlAlchemyScaffold.java \
  --output /private/tmp/j2py-doc-audit/jdbc_template_sqlalchemy.py \
  --no-llm --no-validate

j2py translate tests/fixtures/java/JdbcRowMapperScaffold.java \
  --output /private/tmp/j2py-doc-audit/jdbc_row_mapper.py \
  --no-llm --no-validate

j2py translate tests/fixtures/java/SpringJdbcConfiguration.java \
  --config tests/fixtures/framework/spring_wiring_plugin_config.py \
  --output /private/tmp/j2py-doc-audit/spring_jdbc_configuration.py \
  --no-llm --no-validate

j2py translate tests/fixtures/java/SpringWiringController.java \
  --config tests/fixtures/framework/spring_wiring_plugin_config.py \
  --output /private/tmp/j2py-doc-audit/spring_wiring_controller.py \
  --no-llm --no-validate
```

Observed contract:

- Simple `JdbcTemplate` and `NamedParameterJdbcTemplate` calls lower to SQLAlchemy Core
  scaffolding using `text(...)`, positional placeholder rewriting, parameter maps, and
  `.rowcount`, `.scalar_one()`, or `.mappings().one()`.
- Supported RowMapper shapes lower to row-mapping expressions or `Owner(**dict(row))`.
- Method-reference and callback-style RowMapper cases remain explicit
  `TODO(j2py): JdbcTemplate RowMapper/callback requires manual mapper port; lower to
  SQLAlchemy row mapping or a project DB facade` work.
- `SpringWiringPlugin` emits generic `*.wiring.json` sidecars with Spring facts nested
  under `elements[].metadata.spring`.
- JDBC bean metadata records `DataSource`, `JdbcTemplate`, and
  `NamedParameterJdbcTemplate` topology, including visible datasource property keys.
- Spring XML bean definitions are captured as metadata for project-owned wiring rather
  than executed as a container model.

The generated sidecars were exercised through `j2py-wire`:

```bash
j2py-wire list /private/tmp/j2py-doc-audit
j2py-wire generate /private/tmp/j2py-doc-audit \
  --target fastapi \
  --output /private/tmp/j2py-doc-audit/wiring
j2py-wire validate /private/tmp/j2py-doc-audit \
  --target fastapi \
  --wiring-dir /private/tmp/j2py-doc-audit/wiring \
  --format json
```

Observed: 2 sidecars with 11 Spring metadata elements; `generate` wrote
`spring_wiring_controller_wiring.py` and `app_wiring.py`; `validate` returned exit code
`1` with `errors: 0`, `warnings: 1`, and the single expected `missing-session-factory`
project-owned runtime boundary.

## Verified doctor surface

```bash
j2py doctor assess tests/fixtures/case_study/commons_lang_tuple/java \
  --json /private/tmp/j2py-doc-audit/doctor.json \
  --html /private/tmp/j2py-doc-audit/doctor.html
j2py sarif /private/tmp/j2py-doc-audit/doctor.json \
  --output /private/tmp/j2py-doc-audit/doctor.sarif
```

Both commands exited `0`. The assessment JSON contains the 0.9.0 top-level
`dependency_registry`, `translation_closure`, and `stub_candidates` keys, which
`docs/DOCTOR.md` documents.

## Consistency checklist

- `docs/SPRING_CONVERSION.md` is the Spring entry point for users.
- `docs/WIRING.md` is the user-facing `j2py-wire` command and target overview, and
  documents sidecar schema versioning.
- `docs/developer/WIRING_TARGETS.md` owns target generator implementation guidance.
- `docs/DOCTOR.md` documents the doctor subcommands and dependency-boundary JSON keys.
- `docs/examples/SPRING_MAPPING_COOKBOOK.md` remains the lower-level support matrix and
  example catalog.
- README, the Spring guide, the cookbook, the framework plugin guide, and the Spring
  wiring metadata profile all describe the same opt-in Spring path.
- Case studies describe bounded external validation, not full-library automatic
  migration.
- No release-facing doc should describe all RowMapper cases as unsupported. The
  supported position is partial deterministic RowMapper lowering with explicit TODOs for
  callback and application-policy cases.
- No release-facing doc should imply default Spring, FastAPI, SQLAlchemy, JPA, JDBC,
  XML container, or persistence runtime behavior. Those paths require explicit config,
  optional extras, trusted plugins, generated wiring, and project-owned runtime policy.
