# ADR 0026 — Review LLM default models each release

**Date:** 2026-07-04
**Status:** Accepted, amended by [ADR 0027](0027-openai-api-default-model-and-default-checks.md)

## Context

ADR 0004 selected Anthropic as the original LLM backend and ADR 0017 added Gemini and
OpenAI-compatible provider support. The provider defaults are user-visible: omitting
`--model` causes j2py to select the built-in default for Anthropic or Gemini. That makes
stale defaults a quality risk even though deterministic rule-layer translation remains
the normal review baseline.

The current official provider docs list `claude-sonnet-5` as Anthropic's
speed/intelligence-balanced Sonnet model and `gemini-3.5-flash` as Google's stable Flash
model. OpenAI-compatible endpoints remain deployment-specific, so j2py cannot choose one
portable model ID.

The LLM cache key in `j2py.llm.client._cache_key` includes the resolved provider, model,
and endpoint identity. Changing a built-in default therefore creates a separate cache
partition for new LLM completions instead of reusing responses from the previous default.

## Decision

Set the built-in defaults to:

- Anthropic: `claude-sonnet-5`
- Gemini: `gemini-3.5-flash`
- OpenAI-compatible: no default; users must pass `--model` or configure `model`

Review built-in LLM defaults during every release-prep pass. A default bump does not need
to invalidate or delete the existing disk cache manually because the resolved model is
part of the cache key, but release notes should call out the change.

## Consequences

+ New Anthropic LLM translation runs default to a current Sonnet model without requiring
  every user to pass `--model`.
+ Gemini keeps the documented stable Flash default.
+ OpenAI-compatible endpoints continue to fail early with an actionable explicit-model
  message instead of guessing a provider-specific deployment name.
+ Cache separation is automatic when defaults change.
- Release prep now has one more provider-docs check to perform.

## References

- [ADR 0004](0004-claude-as-llm-backend.md) — original Anthropic backend decision
- [ADR 0017](0017-multi-provider-llm-backend.md) — multi-provider backend decision
- Anthropic model overview: https://platform.claude.com/docs/en/about-claude/models/overview
- Gemini model overview: https://ai.google.dev/gemini-api/docs/models
