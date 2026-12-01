# ADR 0027 — OpenAI API default model and automated default-model checks

**Date:** 2026-12-01
**Status:** Accepted, amends [ADR 0026](0026-llm-default-model-review-policy.md)

## Context

ADR 0026 pinned built-in defaults for Anthropic and Gemini, gave the OpenAI-compatible
provider no default because endpoint model IDs are deployment-specific, and asked for a
manual default review during each release prep.

Three things changed:

- Most users of `--llm-provider openai` call OpenAI's own API, where model IDs are not
  deployment-specific. Requiring `--model` there adds friction without protecting
  anything.
- The 0.9.0 release shipped with a stale Anthropic default (`claude-sonnet-5` while
  `claude-sonnet-5-5` was current). A manual review step was not enough.
- Neither provider offers a model ID that always points at the newest model in a line
  (for example "latest Sonnet"). Resolving the newest model at runtime would need a
  catalog call on every run and would change translation output, cache partitions, and
  request compatibility without a j2py release. That conflicts with the reviewable,
  reproducible output goal in ADR 0003.

## Decision

- Anthropic default: `claude-sonnet-5-5`.
- Gemini default: unchanged (`gemini-3.5-flash`).
- OpenAI-compatible provider: default to `gpt-6.2-sol` only when calls go to OpenAI's API,
  meaning no base URL is configured or its host is `api.openai.com`. Any other endpoint
  still requires an explicit model.
- Defaults stay pinned in `j2py/llm/client.py` (`DEFAULT_MODELS`, `DEFAULT_OPENAI_MODEL`).
  j2py does not resolve "latest" models at runtime.
- Release prep runs `make llm-default-check`, which lists the Anthropic and OpenAI model
  catalogs and exits non-zero when a newer Sonnet or GPT Sol model exists or a default
  has left the catalog. It calls provider APIs, so it stays out of `make check` and
  `make release-check`.
- Requests to OpenAI's API send `max_completion_tokens`, which OpenAI uses in place of
  the deprecated `max_tokens` and which also bounds reasoning tokens. Other
  OpenAI-compatible endpoints keep receiving `max_tokens`.
- Anthropic responses are read as the concatenation of `text` blocks, because current
  Claude models think by default and may return `thinking` blocks first. A `refusal`
  stop reason raises `LLMRefusalError`, which is not retried or cached.

## Consequences

+ `--llm-provider openai` works against OpenAI's API without `--model`.
+ A stale default fails a concrete release-prep command instead of relying on memory.
+ Translation output only changes model when a j2py release changes the default, and the
  release notes say so.
+ The resolved model remains part of the LLM cache key, so default bumps partition the
  cache automatically.
- Users are at most one j2py release behind the newest Sonnet or GPT Sol model unless they
  pass `--model`.
- `make llm-default-check` needs provider API keys; a provider without a key is reported
  as skipped rather than checked.

## References

- [ADR 0003](0003-layered-translation-pipeline.md) — reviewable, structurally
  corresponding output
- [ADR 0004](0004-claude-as-llm-backend.md) — Anthropic as the default provider
- [ADR 0017](0017-multi-provider-llm-backend.md) — multi-provider backend
- [ADR 0026](0026-llm-default-model-review-policy.md) — default model review policy
- OpenAI model docs: https://developers.openai.com/api/docs/models/gpt-6.2-sol
- OpenAI Chat Completions reference (`max_completion_tokens`):
  https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create
