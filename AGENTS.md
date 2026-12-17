# j2py — Agent guidance

This file is mirrored in `AGENTS.md` and `CLAUDE.md`. Keep both files in sync.

## Mission

j2py converts Java source code to semantically and functionally equivalent Python, with
line-level structural correspondence so human review is tractable. The goal is never to
produce "running Python" alone — it is to produce Python that a reviewer can audit
against the original Java class-by-class, method-by-method.

## Key documents — read before working

| Document | What it contains |
|---|---|
| [docs/ROADMAP.md](docs/ROADMAP.md) | Verified Migration priorities, GitHub work queue and release measures |
| [docs/README.md](docs/README.md) | User, Java framework, developer, and repo-record docs index |
| [docs/PRODUCT_REQUIREMENTS.md](docs/PRODUCT_REQUIREMENTS.md) | Product goals, user stories, non-goals, success criteria |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Pipeline stages, component responsibilities, data-flow |
| [docs/developer/README.md](docs/developer/README.md) | Developer change guides by subsystem |
| [docs/agents/README.md](docs/agents/README.md) | Coding-agent routing, validation, docs map, and common failure checklist |
| [docs/LLM_HARVEST.md](docs/LLM_HARVEST.md) | LLM harvest: batch runs, triage, content cache, promotion pipeline, GitHub issues |
| [docs/decisions/](docs/decisions/) | All ADRs — consult before changing a settled design decision |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Branch workflow, PR rules, commit style, changelog |

## Architecture at a glance

```
Java source
    │
    ▼
[parse/]      tree-sitter-java → JavaNode AST, ParsedFile
    │
    ▼
[analyze/]    Symbol table (classes/methods/fields) + dependency graph (networkx)
    │
    ▼
[translate/]  ① Rule-based skeleton (translate/skeleton.py) — target ~70% coverage
              ② Direct visitors: classes/ facade, stmt/ facade, expr/ facade,
                 overload/ modules, stream/ modules
              ③ Rules/helpers: name_resolution.py, types, naming, literals
    │
    ▼
[llm/]        configured LLM provider fills what the rule layer couldn't reach
              Disk-cached responses; tenacity retry
    │
    ▼
[validate/]   ast.parse → ruff → mypy
    │
    ▼
Python output
```

The rule layer (`translate/skeleton.py`) is implemented and handles many common Java
structures, but it remains incomplete. New deterministic translation work belongs in
`translate/classes/`, `translate/stmt/`, `translate/expr/`, `translate/stream/`, or pure
helpers under `translate/rules/`. Framework-specific lowering (Spring/JPA/JDBC,
Bean Validation, SQLAlchemy scaffolds, and annotation-map helpers) lives under
`j2py/framework_plugins/`; core translation reaches it only through
`translate/framework_dispatch.py`. For method calls, `translate/expr/calls.py` is the
router; collection-like calls live in `translate/expr/collection_calls.py`, JDK/platform
calls in `translate/expr/jdk_calls.py`, and static/static-import calls in
`translate/expr/static_calls.py`. For operators and
conditionals, `translate/expr/ops.py` owns the router plus ternary and unary expression
lowering; assignments, binary operators, switch expressions, and update expressions live
in `translate/expr/assignments.py`, `translate/expr/binary.py`,
and `translate/expr/switch.py`. For streams,
`translate/stream/__init__.py` routes pipelines while `translate/stream/facade.py` owns
source-chain discovery and item naming, `translate/stream/ops.py` owns intermediate
operations, and `translate/stream/collectors.py` owns terminal collectors.
Deterministic name-binding work belongs in `translate/name_resolution.py`. The earlier
selector/transform prototype has been removed. See
[ADR 0003](docs/decisions/0003-layered-translation-pipeline.md),
[Rule authoring](docs/developer/RULE_AUTHORING.md), and
[Translation internals](docs/developer/TRANSLATION_INTERNALS.md).

## Settled design decisions

Consult ADRs for full context. Do not reverse these without a new ADR:

- **tree-sitter** for Java parsing ([ADR 0002](docs/decisions/0002-tree-sitter-for-java-parsing.md))
- **Layered pipeline**: rule → LLM, not LLM-only ([ADR 0003](docs/decisions/0003-layered-translation-pipeline.md))
- **Anthropic by default, Gemini and OpenAI-compatible optional** as LLM backends
  ([ADR 0004](docs/decisions/0004-claude-as-llm-backend.md),
  [ADR 0017](docs/decisions/0017-multi-provider-llm-backend.md))
- **Python 3.11+** with full type annotations as output target ([ADR 0005](docs/decisions/0005-python-311-target-with-type-hints.md))
- **Line-level structural correspondence** as the quality bar — same method order, same
  control-flow structure, camelCase→snake_case names ([ADR 0003](docs/decisions/0003-layered-translation-pipeline.md))
- **Equivalence verification** via harvested-test differential testing with a
  JVM-independent oracle ([ADR 0014](docs/decisions/0014-equivalence-differential-testing.md),
  design in [docs/EQUIVALENCE_TESTING.md](docs/EQUIVALENCE_TESTING.md))
- **Framework annotation lowering is opt-in via `annotation_map`**, with no default
  Spring/FastAPI/JPA semantics in core ([ADR 0019](docs/decisions/0019-annotation-map-framework-lowering.md))
- **JDK lowering, not JVM emulation** — ubiquitous JDK types and call patterns lower to
  Python in core; JDBC, servlets, and framework packages use stubs plus project
  `import_map` ([ADR 0020](docs/decisions/0020-jdk-lowering-vs-platform-boundary-stubs.md))

## Development workflow

Before creating a branch or worktree, use the repo command from the main checkout:

```bash
make agent-worktree AGENT=codex SLUG=short-task-name ISSUE=123
```

This command verifies `main` is clean, fetches/prunes `origin`, fast-forwards `main`,
creates a worktree from `origin/main`, and locks it with a reason. Persistent agent
worktrees live under `../j2py.worktrees/<agent>/<slug>`; temporary PR publishing
worktrees may use `/private/tmp/...`.

If `main` has local modifications, stop and evacuate them before continuing:

```bash
make agent-evacuate AGENT=claude SLUG=short-task-name
```

Use `make agent-clean` to report clean/dirty worktrees, locked active worktrees,
gone-upstream branches, and remote branches with no open PR. It only deletes local
worktrees/branches when they are clean, unlocked, and already merged to `origin/main`.

```bash
uv run pytest               # run tests
uv run mypy j2py/           # type-check
uv run ruff check j2py/     # lint
uv run ruff format j2py/    # format

make check                  # lint + typecheck + test (run before every commit)
make ci-local-pr            # full local PR check — must pass before pushing
```

All relevant `make` targets must pass locally before pushing. CI gates are identical to
local presets; a red CI means the corresponding local target was not run, or the PR
introduced corpus baseline drift that needs an intentional baseline refresh. Use
[Validation gates](docs/developer/VALIDATION_GATES.md) to choose the focused gate for a
subsystem change.

Before adding a new helper, module, command, doc, workflow, fixture family, or test
harness, run the [agent drift-control check](docs/agents/DRIFT_CONTROL.md). Prefer
extending the existing owner module, helper, fixture pattern, command, or doc section over
creating a parallel path.

## Benchmark corpus checkouts

Corpus harness presets live in `tools/corpus/corpus_presets.py`. Pinned libraries
include Guava, Apache Commons Lang, Jackson, Caffeine, and Spring Framework (one preset
among several). External Java repos are **not** in git — they live under
`.corpus/<checkout-dir>/` (gitignored).

**Before running corpus scoreboards** (`make corpus-*-dense-check`):

1. On the **main** j2py checkout, run once: `make corpus-clone-all`
2. In a **git worktree**, set `J2PY_CORPUS_ROOT` to the main checkout path so all agents
   reuse the same clones:

```bash
export J2PY_CORPUS_ROOT=../j2py
make corpus-commons-lang-dense-check   # uses $J2PY_CORPUS_ROOT/.corpus/commons-lang
make corpus-hotspots                   # rank gaps across all committed baselines
```

Do not re-clone in every worktree unless you intend to. See
[docs/CORPUS_SCOREBOARD.md](docs/CORPUS_SCOREBOARD.md).

## LLM harvest (worktrees)

Harvest state (`.j2py/harvest/`) and API keys live on the **main** checkout. In a git
worktree, point at the main tree so queue, cache, and `.env` resolve correctly:

```bash
export J2PY_CORPUS_ROOT=../j2py      # relative path to the main checkout
make harvest-promote-dry ISSUES=2                   # dry-run promotion pipeline
```

Operator guide: [docs/LLM_HARVEST.md](docs/LLM_HARVEST.md). Cursor agents can use
`.cursor/skills/harvest-promote/SKILL.md` for the promotion workflow.

## Code review focus areas

Before approving or merging a PR, verify:

1. **mypy passes** — `make typecheck` clean; no `# type: ignore` without a comment explaining why
2. **Tests cover the change** — new translation rules need parametrised fixture tests
3. **ADR for design changes** — any change to parser, pipeline layering, LLM model/prompt, or
   output format needs either an existing ADR reference or a new ADR
4. **No live LLM calls in normal tests** — tests must not call provider APIs
   during `make check`, normal `pytest`, or CI. Use fixtures or stubs by default.
   The only exception is `tests/llm/test_e2e_llm.py`, which must be marked
   `live_llm` and is excluded by pytest configuration unless explicitly run with
   `pytest -m live_llm` and the relevant provider API key. Graduated roadmap fixtures run in
   `make check`; future xfail contracts run via `make test-targets`.
5. **Rule-layer changes have Java fixtures** — `tests/fixtures/java/*.java` + expected `tests/fixtures/python/*.py`
6. **Confidence score honest** — preserve raw node coverage in `diagnostics.coverage`.
   Apply the review confidence caps in PRODUCT_REQUIREMENTS F4 and report behavioural
   evidence separately. A skipped check supplies no new evidence.
7. **Rule-layer helpers stay focused** — keep translation functions stateless where
   possible and use diagnostics when a rule cannot preserve Java semantics
8. **Equivalence gate still passes** — `tests/equivalence/` literal-oracle tests run in
   `make check` (no JDK, no LLM). Rule-layer changes affecting a tested method must not
   introduce new failures; use `make test-equivalence` to run the gate in isolation

## Writing new ADRs

Create `docs/decisions/NNNN-slug.md` using the template in
[ADR 0001](docs/decisions/0001-record-architecture-decisions.md).

Triggers for a new ADR:
- Changing the parser library
- Changing the LLM provider or model selection strategy
- Adding a new pipeline stage
- Changing the Python output target version
- Changing the translation of any Java construct with non-obvious Python equivalents
  (e.g., choosing `@singledispatch` over overload stubs for method overloading)
