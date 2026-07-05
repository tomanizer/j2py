# Tooling Docs

Operational tooling for developing j2py lives under `tools/`. These commands support
corpus scoreboards, LLM harvest promotion, and backlog triage; they are not part of the
library API.

| Document | What it helps with |
|----------|--------------------|
| [Corpus Scoreboard](../CORPUS_SCOREBOARD.md) | Pinned corpus presets, dense baseline checks, hotspot reports, and baseline refresh workflow. |
| [LLM Harvest](../LLM_HARVEST.md) | Batch LLM harvest runs, queue building, triage, caching, and promotion to target fixtures or GitHub issues. |

## Source Layout

| Path | Owns |
|------|------|
| `tools/corpus/` | External Java corpus presets, translators, reports, baseline comparison, and hotspot aggregation. |
| `tools/harvest/` | LLM harvest runners, queue construction, cache/state helpers, triage, pruning, and issue drafting. |
| `scripts/` | Remaining repo scripts for agent worktrees, equivalence reports, packaging, and performance baselines. |

Makefile target names remain stable. Use `make help` for grouped library, corpus,
harvest, CI, and utility targets.
