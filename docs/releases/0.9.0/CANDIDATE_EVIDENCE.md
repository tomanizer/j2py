# 0.9.0 release candidate checklist

This checklist records the package build and clean-environment install verification for
the 0.9.0 release-candidate path. The verification uses the final `0.9.0` package
metadata and built artifacts. Install-smoke paths use `/private/tmp/...` as a stand-in for
the scratch directory used during the run.

## Artifact build

Command:

```bash
make release-check
```

Result:

- `uv lock --check` passed.
- Ruff check, ruff format check, and mypy passed (`no issues found in 134 source files`).
- Normal pytest passed: `3527 passed, 8 skipped, 105 deselected`.
- Future target suite passed with no selected tests: `53 deselected`. The future-target
  backlog is intentionally empty (see `docs/TRANSLATION_TARGETS.md`); 0.8.1 carried one
  expected xfail.
- Behavior corpus passed: `91 passed, 1 deselected`.
- Spring PetClinic smoke passed: `3 passed`.
- Version consistency passed for the release package version: `0.9.0`.
- Import and CLI smoke passed.
- Built artifacts:
  - `dist/j2py_converter-0.9.0-py3-none-any.whl`
  - `dist/j2py_converter-0.9.0.tar.gz`
- Sdist hygiene passed: `dist/j2py_converter-0.9.0.tar.gz: clean`.
- `twine check dist/*.whl dist/*.tar.gz` passed for both artifacts.

### Release-gate fix

The first `make release-check` run failed only at `twine check`:
`InvalidDistribution: Invalid distribution metadata: '2.5' is not a valid metadata
version`. The unpinned build backend resolved to hatchling 1.33.0, which writes
`Metadata-Version: 2.5`; the locked twine 6.2.0 / packaging 26.2 did not accept it. The
release PR upgrades only those two locked dev packages (twine 7.0.0, packaging 26.4),
after which the full `make release-check` run above passed.

## Sdist inspection

The sdist contains the release-facing source and documentation:

- `j2py/`
- `docs/`
- `tests/`
- `packages/` (including `packages/j2py-vscode/package.json`)
- `README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `LICENSE`, `SECURITY.md`, `Makefile`

Focused exclusion check:

```bash
tar -tf dist/j2py_converter-0.9.0.tar.gz |
  grep -E "(__pycache__|\\.pyc|\\.venv|\\.corpus|corpus-reports|node_modules|\\.vsix|tests/fixtures/python)"
```

Result: no matches.

## Clean core install smoke

Commands:

```bash
python3 -m venv /private/tmp/j2py-0.9.0-core-venv
/private/tmp/j2py-0.9.0-core-venv/bin/python -m pip install \
  dist/j2py_converter-0.9.0-py3-none-any.whl
```

Installed package location (checked from outside the repository):

```text
/private/tmp/j2py-0.9.0-core-venv/lib/python3.14/site-packages/j2py/__init__.py
```

Installed-package smoke results from `/private/tmp`:

- `j2py --help` listed `translate`, `dashboard`, `sarif`, `watch`, `analyze`,
  `compare`, and `doctor`.
- A self-contained `HelloWorld.java` directory translated with `--no-llm --no-validate`
  and produced `/private/tmp/j2py-0.9.0-core-smoke/out/com/example/HelloWorld.py`.
- `python -m py_compile` passed for the generated `HelloWorld.py`.
- `j2py doctor assess --json --html` passed on the smoke source: 1 file, 0 parse
  failures, 0 semantic warnings, 0 unhandled diagnostics.
- `j2py sarif <doctor.json> --output <doctor.sarif>` passed with 0 SARIF results.
- The core install does not pull in Spring runtime dependencies: `import fastapi`
  fails with `ModuleNotFoundError`.

## Clean Spring extra install smoke

Commands:

```bash
python3 -m venv /private/tmp/j2py-0.9.0-spring-venv
/private/tmp/j2py-0.9.0-spring-venv/bin/python -m pip install \
  "dist/j2py_converter-0.9.0-py3-none-any.whl[spring]"
```

Installed package location:

```text
/private/tmp/j2py-0.9.0-spring-venv/lib/python3.14/site-packages/j2py/__init__.py
```

Installed-package smoke results from `/private/tmp`:

- `j2py-wire --help` listed `list`, `ingest`, `generate`, and `validate`.
- Optional Spring imports passed: `fastapi`, `sqlalchemy`, `httpx`,
  `pydantic_settings`, and `j2py.wire.cli`.
- Installed `j2py translate` with `tests/fixtures/framework/spring_wiring_plugin_config.py`
  translated:
  - `tests/fixtures/java/SpringWiringController.java`
  - `tests/fixtures/java/SpringJdbcConfiguration.java`
  - `tests/fixtures/java/JdbcTemplateSqlAlchemyScaffold.java`
- `j2py-wire list` found 2 wiring sidecars with 11 elements.
- `j2py-wire generate --target fastapi` generated:
  - `wiring/SpringWiringController_wiring.py`
  - `wiring/app_wiring.py`
- `j2py-wire validate --target fastapi --format json` returned warning-only status:
  - `errors`: 0
  - `warnings`: 1
  - warning code: `missing-session-factory`
- `python -m py_compile` passed for the translated Spring files and all generated wiring.
- Additional installed `j2py-wire` target smokes generated and compiled:
  - `providers` -> `providers.py`; validation returned warning-only `provider-dependency`.
  - `pydantic-settings` -> `settings.py`; validation returned 0 errors and 0 warnings.
  - `sqlalchemy` -> `db.py` and `persistence.py`; validation returned warning-only
    `sqlalchemy-database-policy` and `sqlalchemy-transaction-policy`.

Expected project-boundary warning: `missing-session-factory`.

The warning-only states are expected: production dependency edges, SQLAlchemy session
lifecycle, database settings, and transaction policy are project-owned wiring, not
generated j2py runtime behavior.

The install smokes used the wheel from the first build. The rebuild in the final
`make release-check` run changed only `uv.lock` and release documentation, none of which
ship in the wheel; no file under `j2py/` changed between the two builds.

## Optional extras check

The install docs list these extras:

- `yaml`
- `validate`
- `gemini`
- `openai`
- `spring`

The clean Spring install verified the `spring` extra runtime imports. Existing packaging
tests cover the dependency split and default-import boundary in
`tests/packaging/test_pyproject_dependencies.py`.

## Pre-tag checklist result

No package-install blocker was found in this verification. Create the GitHub Release tag
only after the final release PR is green and merged.

Satisfied checklist item: Create the GitHub release tag only after the final release PR is green and merged.
