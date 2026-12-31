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
| `--dry-run` | Print the exact Python source and do not write files. |
| `--report PATH` | Write a self-contained side-by-side HTML report. |
| `--dashboard PATH` | Write a directory dashboard from this translation run. |
| `--incremental` | Skip unchanged directory files and protect edited Python using `.j2py-state.json`. |
| `--baseline OLD`, `--evidence NEW` | [Preview Java expectations](#preview-java-expectations) from two verification exports. Requires a directory, `--incremental` and `--dry-run`. |
| `--dependency`, `--jvm-classpath`, `--jvm-sourcepath` | Inputs for the later export's freshness check. Only available with both evidence flags. |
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

With `--json`, translation results go to stdout as one JSON object. For a single file,
read `validation` and `structural_verification` on that object. For a directory,
read them on each entry in `files`. Each failed check includes its `errors`.
An unchanged file skipped by `--incremental` retains its previous diagnostics.

The command exits with status 1 when validation or structural verification finds
blocking issues, including on a skipped file. The JSON still contains the failure
details, with no text summary after the object. A reviewed file that j2py skips
without checking has `validation: null`.

JSON starts once there is a translation to report. A missing source path or a
configuration error prints a text message and exits with a non-zero status. Without
`--incremental`, a directory that has no Java files prints `No .java files found.` and
exits with status 0.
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
is due, mypy sees the other active outputs under their package names. If
their contents or the bundled runtime change, j2py refreshes full checks
on unchanged generated files. An edited sibling provides type information
and keeps its own contents and saved evidence. A syntax error in a known
dependency or an ambiguous bare import leaves the caller's check incomplete.

Batches with local imports use plain mypy even when the daemon is enabled.
A running daemon can retain a previous batch's temporary search path and
miss errors in callers. This fallback keeps the full set of checks.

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

For each divergent method, the CLI, JSON and HTML show up to five distinct
inputs, how many were omitted and where to find the retained evidence in
`attempts.json`. The sample favours different outcomes, including opposite
signs on integer returns. A warning identifies compressed domains where
individual examples are missing. See [reviewed domains](EQUIVALENCE_TESTING.md#reviewed-domains).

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


## Preview Java expectations

Before regenerating a project, check whether its Java rules changed. Give the
two directories created by [method verification](#j2py-verify) and point
`--output` at the Python tree you want to preserve.

```bash
j2py translate src -o out --incremental --dry-run \
  --baseline checks-old --evidence checks-new --json
```

For example, changing `enabled && !locked` to `enabled && locked` changes two
of four expected results even if both versions of `Gate.canWrite` verified.
Omit `--json` to see the first five input differences per method in the terminal.
Use the same TOML or YAML config, repeated `--dependency` arguments and JVM
search paths as the later export.

This form of dry run reads evidence and output digests. Its freshness check
compares the later export with an in-memory rule-only translation. It never
runs the Java or Python, calls a provider, writes reports, regenerates output
files or updates state or approvals. It accepts `--no-llm` and `--no-validate`.
Omit translation, validation, reporting, overwrite and removal options.
Use [`verify` with `--report`](#j2py-verify) for a separate HTML report.

`--json` prints the [shared verification record](EQUIVALENCE_TESTING.md#compare-two-revisions)
with `source_root`, `output_root`, `files`, `runtime`, `stale_outputs`, `review_required` and
`review_reasons`. Each file has its Java path, Python destination and
`output_status`. A clean file matches the last generated digest. An edited file
differs, an unknown file has no trusted digest and an unsafe path needs manual
inspection. A parse failure leaves that file blocked and `stale_outputs` null.
A missing destination alone is normal for a fresh output tree. These checks
do not predict the next run's write set or verify local Python edits.

The `runtime` entry compares the helper on disk with the installed package.
`current` means their bytes match. `different` can indicate an older generator
or local edits. `required` means an existing caller has a static import of
the root helper, including a relative import from a package. A class file such
as `pkg/j2py_runtime.py` remains a separate output. An unsafe path
or a required helper that differs or is missing needs review. The preview
does not follow dynamic imports or predict imports by future callers.

- Exit 0 means the retained comparison and output checks raised no review flags.
- Exit 1 calls for review. Inspect changed, added, removed, blocked, missing,
  stale or inconsistent evidence, translation divergences, policy changes,
  partial or sampled coverage, and output warnings. An empty method inventory
  also needs review.
- Exit 2 indicates invalid options or unreadable inputs.

## Protecting edited Python

Directory `translate --incremental` and directory `watch` check the whole
batch before replacing generated Python. A class scheduled for regeneration
must still match its previous generated digest. Skipped classes retain their
existing files. A conflict stops the batch before any output or state changes
and exits with code 1. With `--json`, `conflicts` lists paths relative to the
output directory, or absolute paths for conflicts outside it. Two callers
cannot share an output path. A validation summary that contradicts its saved
checks also stops the update.

When a directory translation writes `j2py_runtime.py`, it records the relative
path and SHA-256 digest of the generated bytes in `.j2py-state.json`. On an
upgrade, j2py can replace that helper if it still matches the record. A missing
helper is recreated when a caller imports it, even if every class was skipped.
Static imports include package-relative imports of the root helper. The check
does not execute callers or follow dynamic imports. If no current file imports
the runtime, j2py leaves it alone. It never adopts
an edited or untracked helper as a new baseline on a skipped run.

A differing helper blocks regeneration if the digest is missing or untrusted.
Older state files, including those from 0.10.0, lack a runtime record.
Translate into a **fresh output directory** with the same options and compare
both trees. Carry over reviewed edits and test the callers with the new helper.
Do the same after an interrupted write. State is saved last, so some outputs
may already have changed.

Stop watch and back up edits. Run `translate --incremental` **without**
`--overwrite-edits` first, using the same options and matching the effective
`--validation-tier`. Unless configured otherwise, watch uses `lint` and
translate uses `full`. Switching tiers can schedule additional files for
regeneration, even with `--no-validate`.

Review the conflicts before adding `--overwrite-edits`. It can discard edits
in **every file scheduled for regeneration on that run**, including files
missing from a previous conflict list. Resolve blocked package directories,
links and filename collisions separately. Restart watch after checking the
result.

Use separate, unlinked destinations for `--report`, `--dashboard` and
`--review-report`. Before writing reports, incremental translation reserves
the Java sources, generated Python files, helper, state and wiring sidecar
paths. This also applies to review reports requested during `--dry-run`.
A report can replace a previous report at the same path. A scheduled
wiring sidecar cannot be a link to another file.
Sidecars themselves can be regenerated without an edit check. Use the same
care with single-file commands and ordinary full translations.

Incremental state stores a digest of the j2py version, built-in translation
rules, configuration (including plugin names), model, review and validation
options. Even if two builds report the same version, a change to those rules
or the imports generated in callers schedules regeneration. When wiring
metadata is enabled, changing its schema version also schedules regeneration.
Moving an identical installation leaves the digest unchanged. The copied
runtime has a separate digest, so a helper-only upgrade can leave unchanged
callers in place.

The first run after upgrading from state without the rule digest also
schedules regeneration. In all these cases the edit guard still applies.
Restart watch after upgrading j2py. It checks the built-in rules once per
process. Each batch records a digest of the Java bytes read by the parser.
An edit saved during translation is picked up on the next pass.
Use a fresh output directory after changing a custom plugin's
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
