# CLI Reference

The `j2py` command is a Typer CLI for translating Java source, assessing migration
readiness, and generating review artifacts.

```bash
j2py --help
```

## `j2py translate`

Translate one Java file or a directory tree.

```bash
j2py translate SOURCE [--output PATH] [--config PATH] [--no-llm] [--no-validate]
```

Common options:

| Option | Meaning |
|--------|---------|
| `--output`, `-o` | Output file for a source file, or output directory for a source tree. |
| `--config`, `-c` | Extra config file. Repeat to layer multiple files after auto-discovered config. |
| `--llm` / `--no-llm` | Enable or disable LLM completion. LLM is enabled by default for this command. |
| `--llm-provider` | `anthropic`, `gemini`, or `openai`; overrides config. |
| `--llm-base-url` | Base URL for OpenAI-compatible providers; overrides config and `OPENAI_BASE_URL`. |
| `--model`, `-m` | Provider model ID; overrides config/default. |
| `--validate` / `--no-validate` | Run Python validation. |
| `--validation-tier syntax\|lint\|full` | Validation depth: syntax only, syntax + ruff, or syntax + ruff + mypy. Default: `full`. |
| `--dry-run` | Print translated output and do not write files. |
| `--report PATH` | Write a self-contained side-by-side HTML report. |
| `--dashboard PATH` | Write a directory dashboard from this translation run. |
| `--incremental` | Skip unchanged directory files and protect edited Python using `.j2py-state.json`. |
| `--overwrite-edits` | Allow replacing all conflicting outputs scheduled for regeneration in an incremental directory run. |
| `--workers N` | Directory translation worker threads. |
| `--llm-concurrency N` | Maximum concurrent LLM calls during directory translation. |
| `--llm-review` | Run an opt-in, non-mutating LLM review after translation. |
| `--llm-review-scope all\|warnings\|low-confidence` | Select which translated files receive LLM review. Default: `all`. |
| `--review-report PATH` | Write machine-readable LLM review findings as JSON. |
| `--json` | Emit machine-readable translation result JSON. |

Examples:

```bash
j2py translate SomeClass.java --no-llm --dry-run
j2py translate src/main/java --output translated_py --no-llm --incremental
j2py translate src/main/java --output translated_py --dashboard dashboard.html --no-llm
j2py translate SomeClass.java --llm-provider openai --llm-base-url https://provider.example/v1 --model provider-model-id
j2py translate src/main/java --output translated_py --no-llm --llm-review --review-report review.json
```

Exit status is non-zero when validation or structural verification finds blocking issues.
Rule-layer TODOs and semantic warnings are surfaced in diagnostics, but they are not the
same as Python validation failures.

Validation tiers let fast loops skip slower checks without pretending they passed. A
syntax or lint tier marks skipped checks in JSON output and caps confidence below full
trust. Set `J2PY_VALIDATE_DAEMON=1` or `validation_use_mypy_daemon = true` to try
`dmypy run` for full-tier mypy checks; j2py falls back to plain mypy if the daemon is not
available or fails without normal diagnostics.

If mypy reports errors against an earlier temporary directory, j2py rechecks the
same batch once without reading or writing the mypy cache. When a failed checker
cannot identify every affected file, the batch shows incomplete validation and
exits non-zero. Files with syntax errors keep their separate diagnostics. An
incremental run can refresh checks saved by older versions while still skipping
translation. It retries incomplete checks and checks whose tools were missing.
A missing checker cannot clear a previous failure, even if a translator upgrade
regenerates identical Python at the same path from unchanged Java. Checks on
generated Python do not apply to subsequent manual edits. When full validation
is due, mypy can see sibling outputs, including an edited dependency. This
provides type information without updating the sibling's saved checks or
rewriting its contents. A syntax error in a known dependency leaves the
caller's check incomplete.

LLM review is a second-opinion audit pass, not a repair pass. It can run even when
translation used `--no-llm`, and it can review full-confidence files. Review findings are
reported separately from rule-layer diagnostics and do not change generated Python,
coverage, or confidence score.

Review scopes:

| Scope | Reviewed files |
|-------|----------------|
| `all` | Every translated file, including full-confidence files. |
| `warnings` | Files with parse, validation, or structural issues, semantic warnings, framework metadata, or TODO markers. |
| `low-confidence` | Files below the low-confidence review threshold. |

When `--json` is used, each result includes `llm_review_ran`,
`llm_review_findings`, and `llm_review_error`. `--review-report` writes the same review
surface in a compact per-file JSON document for automation.

## `j2py analyze`

Print class inventory, parse-error status, dependency graph edges, and translation order
without translating.

```bash
j2py analyze src/main/java
j2py analyze SomeClass.java
```

Use this when you want a quick structural view of Java sources before translation.

## `j2py compare`

Open a side-by-side Java/Python diff for one source file. If the Python file already
exists, translation is skipped and the existing file is used.

```bash
j2py compare SomeClass.java [--output SomeClass.py]
```

Options:

| Option | Meaning |
|--------|---------|
| `--output`, `-o` | Python file to compare against or generate. |
| `--config`, `-c` | Extra config file. |
| `--llm` / `--no-llm` | Use LLM while generating the Python file. Default is off for speed. |
| `--llm-provider` | `anthropic`, `gemini`, or `openai`; overrides config. |
| `--llm-base-url` | Base URL for OpenAI-compatible providers; overrides config and `OPENAI_BASE_URL`. |
| `--model`, `-m` | Provider model ID. |
| `--editor` | Editor binary for the diff, for example `code`, `code-insiders`, or `cursor`. |
| `--no-open` | Print Java/Python paths and diff command without launching the editor. |
| `--validate` / `--no-validate` | Run validation during generated translation. |

Examples:

```bash
j2py compare SomeClass.java --no-llm
j2py compare SomeClass.java --editor cursor --no-llm
j2py compare SomeClass.java --no-open --no-llm
```

## `j2py verify`

Inspect static methods in a Java file or directory. Start with the inventory.
Only run the second command on trusted code. It runs the original Java with
your permissions and compares it with a fresh rule-only translation. It does
not read your edited Python.

```bash
j2py verify src/main/java/demo/Calc.java
j2py verify src/main/java/demo/Calc.java --execute --jvm-reference \
  --export-tests build/j2py-tests --report verify.html
```

Try the [four-input example](GETTING_STARTED.md#verify-a-static-method).
To supply expectations without a JDK, use [reviewed cases](EQUIVALENCE_TESTING.md#reviewed-domains)
with `--cases-dir` instead of `--jvm-reference`. With neither source, an
ordinary generated result has no reference and stays untested. A result
outside its declared Java type can still show a divergence.

Without `--execute` nothing is translated or run. Each method with supported types
is listed as untested, and the others as blocked with the reason. The command
looks for direct static methods in the top-level class or interface named by
the file. Files with parse errors or invalid UTF-8 appear separately under
`file_errors` in JSON. They are blocked before execution and excluded from the
method totals. Each typed input counts once per signature.
[See how overlaps are resolved](EQUIVALENCE_TESTING.md#verify-a-file-or-directory).

Options:

| Option | Meaning |
|--------|---------|
| `--execute` | Run each translated static method in isolated child processes. Needs `--export-tests`. |
| `--export-tests` | New or empty directory for `verification.json` and standalone pytest bundles. Unsupported signatures have no bundle. |
| `--jvm-reference` | Take expected outcomes from the original Java in a local JVM. |
| `--jvm-sourcepath`, `--jvm-classpath` | Where the JVM finds the other classes the Java needs. |
| `--dependency` | Java source of a class the methods use. Repeatable. |
| `--cases-dir` | Directory of reviewed case files named `<Class>.<method>.json`. |
| `--baseline`, `--evidence` | Compare an earlier and a later `--export-tests` directory without running either. |
| `--config`, `-c` | Extra config file. |
| `--json` | Write the summary as JSON. |
| `--report` | Write the summary as HTML. |

After a Java change, export new evidence to another directory and compare it
with the old one. Give the current Java file as the source.

```bash
j2py verify src/main/java/demo/Calc.java \
  --baseline build/j2py-tests --evidence build/j2py-tests-new --report changes.html
```

The comparison shows expected Java outcomes that changed, even when both
translations are verified. It runs nothing and leaves both directories as they
were. Supply the `--dependency`, `--config`, `--jvm-sourcepath` and
`--jvm-classpath` values used for the later export so its freshness can be checked.
See [how to read the result](EQUIVALENCE_TESTING.md#compare-two-revisions).

Use TOML or YAML for static verification and freshness checks. Explicit Python
configuration files execute code and require `--execute` with `j2py verify`.
The [exception map](CONFIGURATION.md#map-exceptions-for-verification) applies to
both translation and comparison. Each exported bundle retains its selected map.

Only use `--jvm-reference` with Java you trust. It runs with your permissions.
Resolve relative search paths from the directory where you invoke `j2py`. Keep
reports and exported tests outside the reference input trees. See the
[reference and freshness checks](EQUIVALENCE_TESTING.md#jvm-reference-outcomes).

Choose distinct output paths. You can refresh an existing verification report or
summary. The command refuses to replace other files, write through links or place
reports inside a method bundle. It checks selected case files and destinations
before executing a method.

The command exits 1 when a method is divergent and 2 for invalid options, invalid
reviewed cases or an output error. Exit 0 can include blocked methods, untested
inputs and `file_errors`. With `--baseline` it also exits 1 when an expected
outcome changed or evidence is stale or inconsistent. Inspect those fields even when a method says `verified`.
[Method states and counts](EQUIVALENCE_TESTING.md#verify-a-file-or-directory)
are independent of translation confidence and review decisions.

## `j2py watch`

Watch Java sources and re-translate changes until interrupted.

```bash
j2py watch SOURCE --output PATH
```

Options:

| Option | Meaning |
|--------|---------|
| `--output`, `-o` | Required output file or directory. |
| `--config`, `-c` | Extra config file. |
| `--llm` / `--no-llm` | Use LLM completion for unresolved logic. |
| `--llm-provider` | `anthropic`, `gemini`, or `openai`; overrides config. |
| `--llm-base-url` | Base URL for OpenAI-compatible providers; overrides config and `OPENAI_BASE_URL`. |
| `--model`, `-m` | Provider model ID. |
| `--validate` / `--no-validate` | Run validation on output. |
| `--validation-tier syntax\|lint\|full` | Validation depth. Default: `lint` for watch mode. |
| `--poll-interval` | Polling interval in seconds. Default: `0.5`. |

The current implementation polls file hashes and does not require the `watch` extra.

## `j2py dashboard`

Regenerate a dashboard from an existing directory translation state file.

```bash
j2py dashboard translated_py --output dashboard.html
```

The output root must contain `.j2py-state.json`, which `j2py translate --incremental` and
directory translation writes.

## `j2py doctor`

Assess Java sources before migration without live LLM calls.

```bash
j2py doctor assess src/main/java
j2py doctor assess src/main/java --json j2py-assessment.json --html j2py-assessment.html
j2py doctor assess src/main/java --config-suggestions j2py.suggested.yaml
j2py doctor gate src/main/java --profile one-zero
j2py doctor gate src/main/java --max-parse-failures 0 --min-average-coverage 0.99
```

Options:

| Option | Meaning |
|--------|---------|
| `--config`, `-c` | Extra config file. |
| `--json PATH` | Write machine-readable assessment JSON. |
| `--html PATH` | Write a static HTML assessment report. |
| `--config-suggestions PATH` | Write advisory config suggestions YAML. |
| `--include-validation` | Run generated-Python validation during assessment. |
| `--sample-limit N` | Assess only the first N Java files in deterministic path order. |

Fail CI when an assessment exceeds deterministic thresholds:

```bash
j2py doctor gate src/main/java --profile strict
j2py doctor gate src/main/java --profile migration-trial --json doctor-gate.json
```

Built-in profiles are `strict`, `one-zero`, `migration-trial`, and `advisory`.
Threshold options include `--max-parse-failures`, `--min-average-coverage`,
`--min-file-coverage`, `--max-files-below-coverage`, `--max-semantic-warnings`,
`--max-unhandled-diagnostics`, `--max-todo-lines`, `--max-validation-failures`,
`--max-high-risk-files`, `--max-unresolved-imports`, and per-bucket limits such as
`--max-needs-rule-work-files`.

Generate migration planning from an assessment JSON:

```bash
j2py doctor advise assessment.json
j2py doctor advise assessment.json --provider anthropic --model claude-test
j2py doctor advise assessment.json --output-format json --output j2py-advice.json
```

Options:

| Option | Meaning |
|--------|---------|
| `--provider`, `--llm-provider` | `anthropic`, `gemini`, or `openai`; overrides configured defaults. |
| `--model`, `-m` | LLM model ID. |
| `--llm-base-url` | OpenAI-compatible base URL override. |
| `--config`, `-c` | Extra config files, layered on top of auto-discovered config and CLI defaults. |
| `--output`, `-o` | Write output to a file (default: stdout). |
| `--output-format markdown|json` | Plain markdown (default) or JSON envelope. |
| `--max-evidence-items N` | Cap per-section evidence examples included in the prompt. |
| `--cache / --no-cache` | Enable or disable cached advice responses. |

Compare two assessment JSON files:

```bash
j2py doctor diff before.json after.json
j2py doctor diff before.json after.json --json diff.json
j2py doctor diff before.json after.json --fail-on-regression
```

`--fail-on-regression` exits non-zero when the deterministic diff finds newly added
parse failures, diagnostics, validation failures, risk/readiness regressions, or other
file-level regressions. See [Doctor](DOCTOR.md) for the assessment layer guide, schema,
and workflows.

## `j2py sarif`

Convert a doctor assessment JSON file into SARIF 2.1.0 for code-scanning workflows.

```bash
j2py sarif j2py-assessment.json --output j2py.sarif
```

See [SARIF export](SARIF.md).

## `j2py-wire`

`j2py-wire` is the sibling CLI for post-translation framework wiring. It reads
`*.wiring.json` sidecars emitted by `j2py translate` and generates or validates target
wiring. Supported targets are `fastapi`, `providers`, `pydantic-settings`, and
`sqlalchemy`.

List sidecars:

```bash
j2py-wire list translated_py
```

Generate FastAPI wiring:

```bash
j2py-wire generate translated_py \
  --target fastapi \
  --output translated_py/wiring
```

Generate framework-neutral provider functions:

```bash
j2py-wire generate translated_py \
  --target providers \
  --output translated_py/wiring
```

Generate Pydantic Settings scaffolding:

```bash
j2py-wire generate translated_py \
  --target pydantic-settings \
  --output translated_py/wiring
```

Generate SQLAlchemy persistence scaffolding:

```bash
j2py-wire generate translated_py \
  --target sqlalchemy \
  --output translated_py/wiring
```

Validate generated wiring:

```bash
j2py-wire validate translated_py \
  --target fastapi \
  --wiring-dir translated_py/wiring
```

Use `--target providers` to validate `translated_py/wiring/providers.py` instead. Use
`--target pydantic-settings` to validate `translated_py/wiring/settings.py`. Use
`--target sqlalchemy` to validate `translated_py/wiring/db.py` and
`translated_py/wiring/persistence.py`.

Validation can emit JSON for CI:

```bash
j2py-wire validate translated_py \
  --target fastapi \
  --wiring-dir translated_py/wiring \
  --format json
```

All `j2py-wire` subcommands exit `0` for a clean run, `1` for warnings only, and `2` for
errors. For `validate`, a `missing-session-factory` warning is expected until the
generated `get_session()` stub is replaced or overridden by project application code.

For Spring JDBC migrations, `--target sqlalchemy` converts `jdbc_bean` sidecar metadata
into reviewable SQLAlchemy scaffolding. It records datasource property keys, creates
engine/session hooks, and binds translated JDBC placeholders such as
`self.jdbc_template_connection` to caller-supplied SQLAlchemy connections. It still does
not own production database lifecycle, credentials, pool settings, migrations, or
transaction semantics.

For Spring configuration migrations, `--target pydantic-settings` converts visible
property keys from sidecars into a reviewable `settings.py` scaffold. It preserves source
keys with `Field(validation_alias=...)` and `SOURCE_PROPERTY_KEYS`, but it does not choose
production environment variable names, defaults, secrets storage, or deployment config
policy.

For the wiring layer guide, see [Wiring](WIRING.md). For the Spring-specific workflow, see
[Spring conversion](SPRING_CONVERSION.md).

## Config Discovery

Commands that translate or assess source load defaults, then auto-discover the first
project config under the source root, then apply repeated `--config` files in command-line
order. Later layers override earlier scalar values and merge mapping fields.

See [Configuration](CONFIGURATION.md).


## Protecting edited Python

For directory `translate --incremental` and directory `watch`, j2py checks files
scheduled for writing against the previous generated Python digests. If any
file differs or lacks a trusted digest (including older state files), the batch
stops before writing files or state and exits with code 1. With `--json`,
`conflicts` lists paths relative to the output root. A differing runtime helper
also blocks replacement when needed. Skipped classes retain their existing files.

During an upgrade a generated `j2py_runtime.py` can differ even if nobody
edited it. For example, 0.11.0 changes the array and string helpers from
0.10.0. Translate into a **new** output directory and compare both trees.
Carry over reviewed changes and test them with the new runtime.

Back up edits before replacing any existing files. To discard
all listed edits, rerun `translate --incremental` with `--overwrite-edits` and
the original options, then restart watch. This check covers generated Python in
incremental directory runs. Single-file commands, ordinary full translations,
reports and metadata sidecars retain their existing overwrite behaviour.

Incremental state stores a digest of the j2py version, configuration (including
plugin names), model, review and validation options. A changed digest or a legacy
entry without one triggers regeneration subject to the edit guard. State stores
the digest only. Use a fresh output directory after changing a custom plugin's
implementation without changing its name.

Skipped files reuse previous rule diagnostics, including warning excerpts. The
state file also stores validation errors and review findings. Treat it as private
project data. Editing generated Python suppresses cached output checks and LLM
findings in the incremental result. A dashboard rebuilt solely from saved state
reflects the original generation. Legacy entries without evidence show unknown
warning counts and regenerate on the next incremental translation.

## Renamed, moved and deleted sources

Directory watch and incremental translation keep previous Python outputs when
their destination disappears from the current translation. This includes moving
a class between Java packages and deleting the last source. Only paths known
from generation state are considered. Watch never deletes files.

Preview with `j2py translate src -o out --no-llm --incremental --dry-run --json`.
Review `stale_outputs` relative to the output root. Compare the new translation
with the old file before removal. To remove one clean file, use
`j2py translate src -o out --no-llm --incremental --remove-stale old/Price.py`.
Use the same configuration as the original run and trusted, dedicated state
and output directories. Do not run concurrent writers. Edited, untracked,
symlinked and unknown-hash files require manual review even with
`--overwrite-edits`. No folder, runtime or sidecar cleanup is implied.
