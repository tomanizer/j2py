# ADR 0004 — Use Claude (Anthropic SDK) as LLM backend

**Date:** 2026-06-10
**Status:** Accepted, extended by [ADR 0017](0017-multi-provider-llm-backend.md) and [ADR 0026](0026-llm-default-model-review-policy.md)

## Context

The LLM layer needs a model capable of:
- Understanding both Java and Python at a high level
- Producing syntactically valid Python with correct type annotations
- Following detailed system prompts about structural conventions
- Handling large class bodies (8k+ output tokens)

Candidate approaches:
- **Anthropic SDK (Claude):** Claude 3.x/4.x family; strong code understanding; the
  project owner already uses Claude Code for development tooling
- **OpenAI SDK (GPT-4o):** comparable code capability; different API; additional
  dependency
- **litellm / LangChain abstraction:** provider-agnostic; adds a dependency layer that
  obscures the actual API semantics and makes prompt debugging harder

## Decision

Use the `anthropic` SDK directly. No abstraction layer.

The built-in Anthropic default model is governed by the release-reviewed default policy in
[ADR 0026](0026-llm-default-model-review-policy.md). Users can still override it with the
`--model` CLI flag and `TranslationConfig`.

**Caching:** disk-cache at `~/.cache/j2py/llm/` keyed on SHA256 of
`(model, system_prompt, messages)`. Unchanged files are never re-translated.

**Retry:** `tenacity` with 3 attempts, exponential back-off (2s–30s).

## Consequences

+ Direct SDK access — no abstraction overhead; full access to system prompt, message
  structure, token counting, and model parameters
+ Model is a runtime parameter, and the built-in default can be reviewed independently of
  user-supplied config or CLI overrides.
+ Disk cache makes large-project translation incremental (only changed files re-hit API)
− Requires `ANTHROPIC_API_KEY` in environment; `j2py --no-llm` skips the LLM layer
  entirely for offline/CI use
− Additional providers beyond Anthropic require explicit ADR coverage and client changes
  ([ADR 0017](0017-multi-provider-llm-backend.md) adds Gemini)

## References

- Anthropic SDK: https://github.com/anthropics/anthropic-sdk-python
- [ADR 0003](0003-layered-translation-pipeline.md) — LLM is the second pipeline layer
