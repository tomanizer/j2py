# Architecture — j2py

## Pipeline overview

```
Java source file(s)
        │
        ▼
┌───────────────┐
│   parse/      │  tree-sitter-java → ParsedFile (JavaNode AST + error list)
└───────┬───────┘
        │
        ▼
┌───────────────┐
│   analyze/    │  symbols.py  → FileSymbols (ClassSymbol, MethodSymbol, FieldSymbol)
│               │  graph.py    → DiGraph (dependency edges) → topological order
└───────┬───────┘
        │
        ▼
┌───────────────────────────────────────────────────────┐
│   translate/                                          │
│                                                       │
│   skeleton.py          Rule-based layer               │
│   ├── rules/types.py   Java type → Python type hint   │
│   ├── rules/naming.py  camelCase → snake_case          │
│   ├── rules/literals.py null/true/false/chars         │
│   ├── classes/             Class declaration facade and class-body modules
│   │   ├── facade.py        Class declaration routing implementation
│   │   ├── enums.py         Enum emission
│   │   ├── interfaces.py    Protocol (interface) emission
│   │   ├── annotations.py   Annotation type emission
│   │   ├── members.py       Member index, Javadoc, static dispatch
│   │   ├── methods.py       Method/constructor emission
│   │   ├── nested.py        Nested type emission
│   │   ├── fields.py        Field extraction/emission
│   │   └── model.py         Shared dataclasses
│   ├── framework_dispatch.py    Core-facing framework lowering seam
│   │                           → delegates to framework_plugins/
│   ├── overload/            Overload facade and dispatch helpers
│   │   ├── facade.py        Overload routing implementation
│   │   ├── guards.py        Overload runtime guard helpers
│   │   └── equivalence.py   Overload branch equivalence helpers
│   ├── name_resolution.py   Deterministic partial name binding
│   ├── member_resolution.py Static import/member binding helpers
│   ├── stmt/                Statement facade and statement-family modules
│   │   ├── facade.py        Statement routing implementation
│   │   ├── control.py       if/for/while/do control-flow lowering
│   │   ├── exceptions.py    try/catch/throw and try-with-resources lowering
│   │   ├── switch.py        switch statement lowering and fall-through diagnostics
│   │   └── sync.py          synchronized block lowering
│   ├── expr/                Expression facade and expression-family modules
│   │   ├── facade.py        Expression routing implementation
│   │   ├── access.py        Identifiers, fields, arrays, casts, instanceof
│   │   ├── calls.py         Method invocation facade / router
│   │   ├── collection_calls.py Collection-like add/get call lowering
│   │   ├── jdk_calls.py     JDK/platform static and instance call shims
│   │   ├── static_calls.py  Static and static-import call dispatch
│   │   ├── lambdas.py       Lambdas and method references
│   │   ├── objects.py       Object and anonymous-class creation
│   │   ├── ops.py           Operator/conditional facade / router
│   │   └── types.py         Best-effort expression type helpers
│   └── stream/              Stream pipeline facade and lowering modules
│       ├── facade.py        Stream routing, source chains, and item naming
│       ├── ops.py           Stream intermediate operations and state
│       └── collectors.py    Stream terminal collector lowering
│                                                       │
│   Returns source, diagnostics, and coverage           │
└───────┬───────────────────────────────────────────────┘
        │  coverage < 1.0 or syntax/type pre-validation fails
        ▼
┌───────────────┐
│   llm/        │  configured LLM provider (Anthropic, Gemini, or OpenAI-compatible)
│               │  prompts.py  → structured system + user messages
│               │  client.py   → disk-cached, tenacity retry
└───────┬───────┘
        │
        ▼
┌───────────────┐
│   verify/     │  post-LLM class/method presence + order checks
└───────┬───────┘
        │
        ▼
┌───────────────┐
│   validate/   │  ast.parse → ruff check → mypy
│               │  Returns ValidationResult (ok, errors by category)
└───────┬───────┘
        │
        ▼
  Python source file
```

## Component responsibilities

### `parse/` — Java AST extraction
- Wraps `tree-sitter` + `tree-sitter-java` via `JavaNode` and `ParsedFile`
- `JavaNode` provides: `.type`, `.text`, `.location`, `.children`, `.walk()`, `.find_all()`
- Single entry point: `parse_file(path)` or `parse_source(bytes)`
- Surfaces parse errors as `ParsedFile.errors` — does not raise

### `analyze/` — Symbol table and dependency graph
- `symbols.py`: walks the AST to extract `FileSymbols` (package, imports, class list)
- Each `ClassSymbol` holds its fields, methods, superclass, and interface list
- `graph.py`: builds a `networkx.DiGraph` from class-level dependencies and produces
  a topological sort for translation order
- Does not modify the AST or produce any Python output

### `translate/` — Rule-based translation
- `skeleton.py`: orchestrates the rule layer; returns source, diagnostics, and coverage
  - `coverage = 1.0` means the rule layer handled everything; LLM is skipped
  - Also exposes structured diagnostics via `translate_skeleton_with_diagnostics`
- `classes/` is the class-declaration package. Its lazy `__init__.py` exposes
  `facade.py`, which routes to
  `enums.py`, `interfaces.py`, `annotations.py`, `members.py`, `methods.py`,
  `fields.py`, and `nested.py`; shared class dataclasses live in `model.py`.
- Overload translation (ADR 0006/0009/0013) lives in the `overload/` package
  `facade.py` plus the focused `classification.py`, `merge.py`, `dispatch.py`, `signatures.py`,
  `guards.py`, and `equivalence.py` modules; `classes/methods.py` routes overloaded
  method groups through it. Smaller shared helpers
  include `annotation_emit.py`, `comments.py`, `node_utils.py`, and `diagnostics.py`.
- `framework_dispatch.py` is the only translate-facing seam for opt-in framework
  lowering. It delegates to `j2py/framework_plugins/` for Spring/JPA/JDBC, Bean
  Validation, SQLAlchemy, and `annotation_map` handling, then merges structured
  plugin/Tier 2 results back into the core emitters. Unmapped annotations keep the
  Tier 1 visibility behavior.
- `stmt/` is the statement package. Its lazy `__init__.py` exposes `facade.py`, which
  owns simple statement forms
  directly (for example returns, local variables, `break`, `continue`, and nested type
  declarations) and delegates larger families to focused modules:
  - `control.py`: enhanced/classic `for`, `if`, `while`, and `do-while`
  - `exceptions.py`: `try`, `try`-with-resources, `catch`, and `throw`
  - `switch.py`: switch statements, fall-through lowering, and explicit switch
    diagnostics
  - `sync.py`: synchronized-block lowering
- `expr/` is the expression package. Its lazy `__init__.py` exposes `facade.py`, which
  owns literals, simple names for
  built-in Java node forms, and unsupported-expression TODO sentinels; focused families
  live in:
  - `access.py`: identifiers, field/array access, array creation, casts, class
    literals, and `instanceof`
  - `calls.py`: method invocation routing. Collection-like receiver calls live in
    `collection_calls.py`, JDK/platform static and instance call shims live in
    `jdk_calls.py`, framework-specific JDBC scaffolds are reached through
    `framework_dispatch.py`, and static/static-import dispatch lives in
    `static_calls.py`.
  - `lambdas.py`: lambdas and method references
  - `objects.py`: object construction and anonymous classes
  - `ops.py`: operator and conditional routing. It owns ternary and unary expression
    lowering directly; assignments and update expressions live in `assignments.py`,
    binary operators in `binary.py`, and switch expressions in `switch.py`.
  - `types.py`: best-effort expression type inference helpers
- `stream/` is the stream pipeline package. Its lazy `__init__.py` exposes `facade.py`,
  which routes pipelines and owns source-chain discovery and item naming; intermediate
  operation state and lowering live in `ops.py`, and terminal collector lowering lives
  in `collectors.py`.
- Contributor import rule: route new statement and expression node kinds through the
  facade (`translate_statement` / `translate_expression`) so callers have one stable
  entry point and diagnostics/import side effects remain centralized. Add implementation
  helpers to the focused `stmt_*` or `expr_*` module that owns the construct family.
  Function-level (lazy) imports of private helpers from split modules should be used inside
  the facade routers to avoid circular imports; new pipeline, class, and test code should
  always call the facades.
- The rule layer is intentionally imperative today; a prior unused declarative
  selector/transform prototype was removed.
- `name_resolution.py` owns deterministic partial name binding for expression
  identifiers, while `member_resolution.py` owns static import/member binding helpers
  used by call lowering. `skeleton.py` builds file-level `FileNameBindings` from the
  current file, config import maps, package name, compilation-unit types, and static
  imports; `TranslationContext` carries a `NameResolver`; `expr/access.py` asks the
  resolver for each identifier and records required generated imports through
  `TranslationDiagnostics.imports` only when a referenced binding is emitted.
  This is intentionally not a full Java compiler resolver: it does not expand
  wildcard imports, inspect project-wide symbols, or resolve classpaths. See ADR 0016.
- `rules/`: mapping tables and stateless translation functions
  - `types.py`: recursive generic type translation (`List<Map<K,V>>` → `dict[K, V]`)
  - `naming.py`: `camel_to_snake`, `safe_identifier`, reserved-word collision handling
  - `literals.py`: literal token normalisation

### `llm/` — LLM completion and review
- Called when `skeleton.py` coverage < 1.0, or when a full-coverage skeleton fails
  syntax/type pre-validation
- `prompts.py`: builds a structured prompt with the Java source, partial skeleton, and
  project context plus rule diagnostics; output is plain Python source (no markdown
  fences)
- `client.py`: provider dispatcher for Anthropic, Gemini, and OpenAI-compatible SDK calls
  with API-key preflight; disk-cached at `~/.cache/j2py/llm/`; cache keys include
  provider, provider endpoint identity, prompt version, file hashes, model, config
  fingerprint, diagnostics, and validation feedback; 3 retries with exponential back-off
  via `tenacity`
- `review.py`: structured non-mutating review findings for the opt-in review pass
- `harvest.py`: appends deterministic repair records to `.j2py/harvest/records.jsonl`
  when the LLM runs; batch orchestration, content cache, and promotion live under
  `tools/harvest/` — see [LLM_HARVEST.md](LLM_HARVEST.md)
- The opt-in review path (`j2py translate --llm-review`) runs after translation and
  validation. It can review full-confidence output, uses the same provider/model
  configuration as completion, caches separately from repair calls, and stores findings
  on `TranslationResult` without changing generated Python, rule coverage, or
  confidence.

### `verify/` — Structural verification
- Runs after LLM completion and compares Java symbols with the returned Python AST
- Checks class and method presence plus declaration order; constructors map to `__init__`
- Structural failures are stored on `TranslationResult` and fed into the single LLM retry

### `equivalence/` — Opt-in behavioural verification
- Runs one translated static method on typed inputs in an isolated child process and
  compares each outcome with an independent expected outcome (ADR 0014, ADR 0029)
- `methods.py` resolves signatures, exports one pytest bundle per method and summarises
  method states; `method_replay.py` is the standalone replay file copied into each
  bundle; `method_reference.py` captures reference outcomes from a local JVM
- Never part of translation. Only `j2py verify` and the harvest tool call it, and it
  changes neither confidence nor review state

### `validate/` — Output validation
- `checks.py`: three-stage check: syntax → ruff → mypy
- Returns `ValidationResult`; never raises; errors are collected, not thrown
- Exposed on `TranslationResult` by default; callers can pass `validate=False`

### `reporting/` — HTML reports and SARIF export
- `report.py`: translation reports and dashboard rendering
- `sarif.py`: SARIF export for doctor/diagnostic artifacts
- Public compatibility aliases keep documented imports such as `j2py.report` and
  `j2py.sarif` working while implementation code lives under `j2py.reporting`.

### `config/` — Layered configuration
- `default.py`: canonical type, collection, exception, import, and literal maps
- `loader.py`: `ConfigLoader` stacks multiple config files (later layers override earlier
  ones for scalars; dicts and sets are merged)
- `TranslationConfig`: Pydantic model; all translation stages accept this as `cfg`.
  Optional `llm_provider`, `llm_base_url`, and `model` values act as project defaults for
  LLM-enabled translation; explicit runtime arguments override them.

### `pipeline.py` — Orchestrator
- `translate_file(path, cfg, use_llm, model, llm_provider, validate) → TranslationResult`
- `translate_directory(source_root, output_root, cfg, use_llm, model, llm_provider,
  validate) → DirectoryTranslationResult`
- Calls parse → analyze → skeleton → (optionally) LLM with post-LLM verification →
  validation → confidence scoring → optional non-mutating LLM review
- Directory mode parses and extracts symbols across the worker pool, builds the dependency
  graph, then uses a dependency-counting scheduler: files start when their direct
  dependencies have completed, cycles are broken deterministically in dependency order, and
  `DirectoryTranslationResult.files` is still emitted in dependency order. Sibling
  signatures exposed to LLM context come only from completed files; non-dependent files in
  the same package may start earlier than they did under the old wave barrier.

### `cli/` — User interface
- `typer`-based CLI; `j2py translate`, `j2py analyze`, `j2py compare`, `j2py verify`
  (opt-in method verification states and standalone pytest bundles), `j2py watch`
  (incremental re-translate on file changes), `j2py dashboard` (HTML review report), and
  `j2py doctor` / `j2py sarif` (rule-only project assessment and diagnostic export)
- `main.py` owns Typer app wiring and delegates command bodies to focused command modules:
  `translate.py`, `analyze.py`, `compare.py`, `watch.py`, `doctor.py`, `output.py`, and
  `config.py`.
- All output via `rich`; directory translation reports order, per-file confidence,
  diagnostics counts, validation status, and cycle warnings
- `compare` is a single-file review shortcut that reuses an existing Python file or
  generates one through the normal file pipeline, then opens an editor diff command
- `doctor` reuses parse/analyze/rule-only translation to emit JSON/HTML migration
  assessment reports, conservative config suggestions, gate results, and assessment diffs
  without live LLM calls; `j2py/doctor/__init__.py` is the public facade over
  `j2py/doctor/assessment.py`, `j2py/doctor/gate.py`, `j2py/doctor/diff.py`,
  `j2py/doctor/io.py`, `j2py/doctor/models.py`, and `j2py/doctor/renderers.py`.
  See [DOCTOR.md](DOCTOR.md)
- `sarif` converts doctor assessment JSON into SARIF 2.1.0 for GitHub code scanning,
  CI artifacts, and review tooling; see [SARIF.md](SARIF.md)

## Key design decisions

See [docs/decisions/](decisions/) for full ADR context.

| Decision | ADR |
|---|---|
| tree-sitter for parsing | [ADR 0002](decisions/0002-tree-sitter-for-java-parsing.md) |
| Layered rule → LLM pipeline | [ADR 0003](decisions/0003-layered-translation-pipeline.md) |
| LLM backend provider selection | [ADR 0004](decisions/0004-claude-as-llm-backend.md), [ADR 0017](decisions/0017-multi-provider-llm-backend.md) |
| Python 3.11+ output with type hints | [ADR 0005](decisions/0005-python-311-target-with-type-hints.md) |
| Overload translation policy | [ADR 0006](decisions/0006-overload-translation-policy.md), [ADR 0009](decisions/0009-two-tier-overload-translation.md), [ADR 0013](decisions/0013-static-overload-dispatch.md) |
| Type declaration translation | [ADR 0007](decisions/0007-type-declaration-translation.md) |
| Post-LLM structural verification | [ADR 0010](decisions/0010-post-llm-structural-verification.md) |
| Javadoc docstring translation | [ADR 0011](decisions/0011-javadoc-docstring-translation.md) |
| Exact UTF-16 differences for `String.compareTo` | [ADR 0033](decisions/0033-string-comparison.md) |
| Sealed type metadata | [ADR 0012](decisions/0012-sealed-type-metadata.md) |
| Equivalence verification (differential testing) | [ADR 0014](decisions/0014-equivalence-differential-testing.md) |
| `synchronized(this)` translation | [ADR 0015](decisions/0015-synchronized-this-translation.md) |
| Boolean results for `isEmpty()` | [ADR 0034](decisions/0034-boolean-emptiness.md) |
| `Map.put` on Python dictionaries | [ADR 0036](decisions/0036-map-put.md) |
| Static fields that need a later class | [ADR 0037](decisions/0037-static-initialization.md) |
| Nullability of final fields | [ADR 0038](decisions/0038-final-field-nullability.md) |
| Implicit superclass constructor calls | [ADR 0039](decisions/0039-implicit-superclass-constructor.md) |
| Java equals, hashCode and reference comparison | [ADR 0040](decisions/0040-java-equality-and-identity.md) |
| Java type names and the order of classes | [ADR 0043](decisions/0043-type-names-and-class-order.md) |
| Class-reference expression imports | [ADR 0016](decisions/0016-class-reference-expression-imports.md) |
| LLM harvest for rule-layer backlog | [ADR 0023](decisions/0023-llm-harvest-for-rule-layer-backlog.md), [LLM_HARVEST.md](LLM_HARVEST.md) |
| Cross-file class hierarchies | [ADR 0018](decisions/0018-cross-file-class-hierarchies.md), [CASE_STUDY_COMMONS_LANG_TUPLE.md](CASE_STUDY_COMMONS_LANG_TUPLE.md) |
| Annotation map framework lowering | [ADR 0019](decisions/0019-annotation-map-framework-lowering.md) |
| Stream comparators and stable sorting | [ADR 0032](decisions/0032-stream-comparators.md) |
| JDK lowering vs platform boundary stubs | [ADR 0020](decisions/0020-jdk-lowering-vs-platform-boundary-stubs.md) |
| Java arithmetic, arrays and UTF-16 reads | [ADR 0028](decisions/0028-java-boundary-operations.md), [ADR 0030](decisions/0030-null-receivers-on-reads.md) |
| Stream mapper evaluation and duplicate keys | [ADR 0031](decisions/0031-two-argument-to-map.md) |
| Java string hashes and exact class comparisons | [ADR 0035](decisions/0035-java-hashes-and-runtime-classes.md) |
| Sibling type refs as body-local imports | [ADR 0021](decisions/0021-sibling-type-refs-as-body-local-imports.md) |
| Spring extension boundary | [ADR 0024](decisions/0024-spring-extension-boundary.md), [SPRING_DESIGN.md](SPRING_DESIGN.md) |
| Framework plugin architecture (Tier 4) | [ADR 0022](decisions/0022-framework-plugin-architecture.md), [FRAMEWORK_PLUGINS.md](FRAMEWORK_PLUGINS.md) |

## Quality measurement

j2py uses layered gates — none of them alone proves full semantic equivalence on arbitrary
codebases, but together they cover breadth, triage, and bounded correctness.

| Layer | What it measures | How to run |
|-------|------------------|------------|
| Fixture + target tests | Exact expected output for curated Java constructs | `make check`, `make test-targets` |
| Multi-library corpus baselines | Rule-layer coverage, syntax validity, unhandled nodes on pinned library samples | `make corpus-<preset>-check`, `make corpus-hotspots` |
| Behavior equivalence | stdout/stderr/exit-code match on small hand-written programs | `make test-behavior` (JDK required) |
| Harvested equivalence (phased) | Method-level Java-vs-Python differential tests with JVM-independent oracles | `tests/equivalence/` (see [EQUIVALENCE_TESTING.md](EQUIVALENCE_TESTING.md)) |
| LLM harvest log | Local backlog of LLM repairs; triage, cache, promotion to targets/issues | `make harvest-promote-dry`, `make harvest-triage` (see [LLM_HARVEST.md](LLM_HARVEST.md)) |

Corpus presets and baselines: [CORPUS_SCOREBOARD.md](CORPUS_SCOREBOARD.md). CI runs a
dense-baseline matrix for every committed dense preset plus a committed-baseline hotspot
scorecard; contributors run the most relevant library checks locally for fast feedback
before pushing rule-layer PRs.

## Dependency rules

- `parse/` has no imports from other j2py packages
- `analyze/` imports `parse/` only
- `translate/` imports `parse/`, `analyze/`, `config/`
- `llm/` has no parse/analyze/translate imports; pipeline passes context into it
- `verify/` imports `analyze/` symbols and pure naming helpers only
- `equivalence/` sits above the pipeline: it imports `pipeline.py`, `parse/`, `config/`
  and pure naming helpers, and no stage imports it. `method_replay.py` imports only the
  standard library
- `validate/` imports nothing from j2py
- `pipeline.py` is the single place that imports across all stages
- `cli/` imports `pipeline.py` and `config/` only

These rules keep each stage independently testable.
