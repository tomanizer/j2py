"""LLM API clients with caching and retry logic."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlparse

import diskcache
from tenacity import (
    retry,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from j2py.dotenv import load_repo_dotenv
from j2py.llm.prompts import (
    ADVICE_PROMPT_VERSION,
    PROMPT_VERSION,
    REVIEW_PROMPT_VERSION,
    TextPromptBlock,
)
from j2py.llm.review import LlmReviewFinding, parse_review_findings

_cache: diskcache.Cache | None = None
_cache_lock = threading.Lock()


def _response_cache() -> diskcache.Cache:
    """Open one shared provider cache on the first cache-enabled request."""
    global _cache
    with _cache_lock:
        if _cache is None:
            _cache = diskcache.Cache(str(Path.home() / ".cache" / "j2py" / "llm"))
        return _cache


# Output token ceiling for a single class translation. 8192 was too low for large
# classes (silent truncation, see LLMTruncationError). 32K is well within the 64K
# streamable limit of the default Anthropic model. Values this large require
# streaming — a non-streaming request would trip the SDK's >10-minute timeout guard.
MAX_OUTPUT_TOKENS = 32000
GEMINI_EXTRA_INSTALL_HINT = 'pip install "j2py-converter[gemini]"'
OPENAI_EXTRA_INSTALL_HINT = 'pip install "j2py-converter[openai]"'


class GeminiModels(Protocol):
    def generate_content_stream(self, **kwargs: object) -> Iterator[object]: ...


class GeminiClient(Protocol):
    models: GeminiModels


class OpenAIChatCompletions(Protocol):
    def create(self, **kwargs: object) -> object: ...


class OpenAIChat(Protocol):
    completions: OpenAIChatCompletions


class OpenAIClient(Protocol):
    chat: OpenAIChat


_client: Any | None = None
_gemini_client: GeminiClient | None = None
_openai_clients: dict[str | None, OpenAIClient] = {}

LLMProvider = Literal["anthropic", "gemini", "openai"]
DEFAULT_MODELS: dict[Literal["anthropic", "gemini"], str] = {
    "anthropic": "claude-sonnet-5-5",
    "gemini": "gemini-3.5-flash",
}
# Built-in OpenAI default. It applies only to OpenAI's own API endpoint; other
# OpenAI-compatible endpoints use deployment-specific model IDs and still require an
# explicit model. See ADR 0026.
DEFAULT_OPENAI_MODEL = "gpt-6.2-sol"
OPENAI_API_HOST = "api.openai.com"
MODEL_HELP = (
    f"LLM model ID. Defaults: anthropic={DEFAULT_MODELS['anthropic']}, "
    f"gemini={DEFAULT_MODELS['gemini']}, openai={DEFAULT_OPENAI_MODEL} on "
    f"{OPENAI_API_HOST}; other OpenAI-compatible endpoints require an explicit model."
)


class LLMTruncationError(RuntimeError):
    """Raised when the model stopped at ``max_tokens`` — the completion is incomplete.

    Retrying does not help (the same oversized class deterministically overruns the budget),
    so this is excluded from the tenacity retry policy. The class must be split or sent in
    smaller units. The truncated text is never cached.
    """


class LLMRefusalError(RuntimeError):
    """Raised when the provider declined the request (Anthropic ``stop_reason: refusal``).

    Retrying the identical request is not expected to succeed, so this is excluded from
    the tenacity retry policy. The refusal is never cached.
    """


class MissingGeminiExtraError(RuntimeError):
    """Raised when Gemini is selected without installing the optional SDK extra."""


class MissingOpenAIExtraError(RuntimeError):
    """Raised when OpenAI-compatible support is selected without the optional SDK."""


def _import_anthropic() -> Any:
    import anthropic

    return anthropic


ANTHROPIC_CREDENTIALS_HINT = (
    "Anthropic credentials are required for LLM translation: set ANTHROPIC_API_KEY, or "
    "run `ant auth login` to use an Anthropic CLI profile"
)


def _anthropic_sdk_credentials_found() -> bool:
    """Return whether the Anthropic SDK credential chain finds a non-key credential.

    The chain covers ``ANTHROPIC_AUTH_TOKEN``, an ``ant auth login`` profile
    (``ANTHROPIC_PROFILE`` or the active profile under ``~/.config/anthropic``), and
    workload identity federation. SDK releases without the chain report ``False``.
    """
    try:
        from anthropic.lib.credentials import default_credentials
    except ImportError:
        return False
    try:
        return default_credentials() is not None
    except Exception:  # noqa: BLE001 - a broken profile means "not usable here"
        return False


def anthropic_credentials_available() -> bool:
    """Return whether an Anthropic credential is configured.

    Follows the Anthropic SDK precedence: ``ANTHROPIC_API_KEY`` first, then
    ``ANTHROPIC_AUTH_TOKEN``, an ``ant auth login`` profile, and workload identity
    federation.
    """
    load_repo_dotenv()
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return True
    return _anthropic_sdk_credentials_found()


def get_client() -> Any:
    global _client
    if not anthropic_credentials_available():
        raise RuntimeError(ANTHROPIC_CREDENTIALS_HINT)
    if _client is None:
        anthropic = _import_anthropic()
        # No explicit api_key: the SDK resolves ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN,
        # `ant auth login` profiles, and workload identity federation itself, and
        # refreshes profile tokens as they expire.
        _client = anthropic.Anthropic()
    return _client


def gemini_api_key_problem(key: str | None) -> str | None:
    """Return a human hint when ``key`` looks like the wrong credential type."""
    if not key or not key.strip():
        return "GEMINI_API_KEY is not set"
    stripped = key.strip()
    if stripped.startswith("ya29."):
        return (
            "GEMINI_API_KEY looks like a gcloud OAuth access token (ya29...), "
            "not a Google AI Studio API key"
        )
    if stripped.startswith("Bearer "):
        return "GEMINI_API_KEY must be the raw key value, not a Bearer header"
    return None


def _missing_gemini_extra_error() -> RuntimeError:
    return MissingGeminiExtraError(
        "Gemini LLM provider requires the optional Gemini extra. "
        f"Install it with: {GEMINI_EXTRA_INSTALL_HINT}"
    )


def _missing_openai_extra_error() -> RuntimeError:
    return MissingOpenAIExtraError(
        "OpenAI-compatible LLM provider requires the optional OpenAI extra. "
        f"Install it with: {OPENAI_EXTRA_INSTALL_HINT}"
    )


def _import_google_genai() -> Any:
    try:
        from google import genai
    except ImportError as exc:
        if exc.name in {"google", "google.genai"}:
            raise _missing_gemini_extra_error() from None
        raise
    return genai


def _import_google_genai_types() -> Any:
    try:
        from google.genai import types
    except ImportError as exc:
        if exc.name in {"google", "google.genai"}:
            raise _missing_gemini_extra_error() from None
        raise
    return types


def _import_openai_client_class() -> Any:
    try:
        from openai import OpenAI
    except ImportError as exc:
        if exc.name == "openai":
            raise _missing_openai_extra_error() from None
        raise
    return OpenAI


def get_gemini_client() -> GeminiClient:
    global _gemini_client
    load_repo_dotenv()
    api_key = os.environ.get("GEMINI_API_KEY")
    problem = gemini_api_key_problem(api_key)
    if problem:
        raise RuntimeError(f"{problem}. Create a key at https://aistudio.google.com/apikey.")
    if _gemini_client is None:
        genai = _import_google_genai()
        _gemini_client = cast(GeminiClient, genai.Client(api_key=api_key))
    return _gemini_client


def _resolve_openai_base_url(base_url: str | None) -> str | None:
    configured = base_url if base_url is not None else os.environ.get("OPENAI_BASE_URL")
    if configured is None:
        return None
    stripped = configured.strip()
    return stripped or None


def is_openai_api_endpoint(base_url: str | None = None) -> bool:
    """Return whether OpenAI-compatible calls go to OpenAI's own API.

    ``base_url`` falls back to ``OPENAI_BASE_URL``; no configured URL means the OpenAI
    SDK default, which is OpenAI's API.
    """
    load_repo_dotenv()
    resolved = _resolve_openai_base_url(base_url)
    if resolved is None:
        return True
    return urlparse(resolved).hostname == OPENAI_API_HOST


def get_openai_client(base_url: str | None = None) -> OpenAIClient:
    load_repo_dotenv()
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key or not api_key.strip():
        raise RuntimeError("OPENAI_API_KEY is required for OpenAI-compatible LLM translation")
    resolved_base_url = _resolve_openai_base_url(base_url)
    if resolved_base_url not in _openai_clients:
        OpenAI = _import_openai_client_class()
        kwargs: dict[str, str] = {"api_key": api_key.strip()}
        if resolved_base_url is not None:
            kwargs["base_url"] = resolved_base_url
        _openai_clients[resolved_base_url] = cast(OpenAIClient, OpenAI(**kwargs))
    return _openai_clients[resolved_base_url]


def resolve_model(
    provider: LLMProvider,
    model: str | None,
    base_url: str | None = None,
) -> str:
    if model:
        return model
    if provider in ("anthropic", "gemini"):
        return DEFAULT_MODELS[provider]
    if provider == "openai":
        if is_openai_api_endpoint(base_url):
            return DEFAULT_OPENAI_MODEL
        raise ValueError(
            "OpenAI-compatible LLM provider requires an explicit --model value for "
            f"endpoints other than {OPENAI_API_HOST} because endpoint model IDs are "
            "deployment-specific; set model in config or pass --model provider-model-id"
        )
    raise ValueError(f"Unsupported LLM provider: {provider}")


def cache_endpoint_identity(provider: LLMProvider, base_url: str | None = None) -> str | None:
    """Return endpoint identity material that must partition cache keys."""
    if provider != "openai":
        return None
    load_repo_dotenv()
    return _resolve_openai_base_url(base_url) or "https://api.openai.com/v1"


def _cache_key(
    *,
    provider: LLMProvider,
    model: str,
    java_source: str,
    partial_python: str,
    context: str,
    diagnostics: str,
    validation_feedback: str,
    previous_python: str,
    config_fingerprint: str,
    system: str,
    endpoint: str | None,
) -> str:
    payload = json.dumps(
        {
            "config_fingerprint": config_fingerprint,
            "context": context,
            "diagnostics": diagnostics,
            "java_sha256": hashlib.sha256(java_source.encode()).hexdigest(),
            "model": model,
            "partial_sha256": hashlib.sha256(partial_python.encode()).hexdigest(),
            "previous_sha256": hashlib.sha256(previous_python.encode()).hexdigest(),
            "provider": provider,
            "provider_endpoint": endpoint,
            "prompt_version": PROMPT_VERSION,
            "system": system,
            "validation_feedback": validation_feedback,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _review_cache_key(
    *,
    provider: LLMProvider,
    model: str,
    java_source: str,
    python_source: str,
    context: str,
    diagnostics: str,
    validation_summary: str,
    structural_summary: str,
    config_fingerprint: str,
    system: str,
    endpoint: str | None,
    source_path: str,
    output_path: str,
) -> str:
    payload = json.dumps(
        {
            "config_fingerprint": config_fingerprint,
            "context": context,
            "diagnostics": diagnostics,
            "java_sha256": hashlib.sha256(java_source.encode()).hexdigest(),
            "kind": "llm_review",
            "model": model,
            "output_path": output_path,
            "provider": provider,
            "provider_endpoint": endpoint,
            "python_sha256": hashlib.sha256(python_source.encode()).hexdigest(),
            "review_prompt_version": REVIEW_PROMPT_VERSION,
            "source_path": source_path,
            "structural_summary": structural_summary,
            "system": system,
            "validation_summary": validation_summary,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _advice_cache_key(
    *,
    provider: LLMProvider,
    model: str,
    context: str,
    context_fingerprint: str,
    config_fingerprint: str,
    output_format: str,
    max_evidence_items: int,
    system: str,
    endpoint: str | None,
) -> str:
    payload = json.dumps(
        {
            "config_fingerprint": config_fingerprint,
            "context": context,
            "context_fingerprint": context_fingerprint,
            "max_evidence_items": max_evidence_items,
            "model": model,
            "output_format": output_format,
            "provider": provider,
            "provider_endpoint": endpoint,
            "prompt_version": ADVICE_PROMPT_VERSION,
            "system": system,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _system_text(system: list[TextPromptBlock]) -> str:
    texts: list[str] = []
    for block in system:
        text = block.get("text")
        if block.get("type") == "text" and isinstance(text, str):
            texts.append(text)
    return "\n".join(texts)


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    retry=retry_if_not_exception_type(
        (LLMTruncationError, LLMRefusalError, MissingGeminiExtraError, MissingOpenAIExtraError)
    ),
)
def translate_with_llm(
    *,
    java_source: str,
    partial_python: str,
    context: str = "",
    diagnostics: str = "",
    validation_feedback: str = "",
    previous_python: str = "",
    config_fingerprint: str = "",
    model: str | None = None,
    provider: LLMProvider = "anthropic",
    base_url: str | None = None,
    use_cache: bool = True,
) -> str:
    """Send a Java class + its partial skeleton to the configured LLM for completion.

    Args:
        java_source: Original Java source (the full class).
        partial_python: The rule-translated skeleton (may be partial/incomplete).
        context: Optional project context (class hierarchy, imports, etc.).
        model: Model ID to use. Defaults depend on ``provider``.
        provider: LLM provider to call.
        use_cache: Whether to use the disk cache (disable for re-translation).

    Returns:
        Complete Python source for the class.
    """
    from j2py.llm.prompts import build_translation_prompt

    system, messages = build_translation_prompt(
        java_source=java_source,
        partial_python=partial_python,
        context=context,
        diagnostics=diagnostics,
        validation_feedback=validation_feedback,
        previous_python=previous_python,
    )
    resolved_model = resolve_model(provider, model, base_url)
    endpoint = cache_endpoint_identity(provider, base_url)

    key = _cache_key(
        provider=provider,
        model=resolved_model,
        java_source=java_source,
        partial_python=partial_python,
        context=context,
        diagnostics=diagnostics,
        validation_feedback=validation_feedback,
        previous_python=previous_python,
        config_fingerprint=config_fingerprint,
        system=_system_text(system),
        endpoint=endpoint,
    )
    if use_cache:
        cached: str | None = _response_cache().get(key)
        if cached is not None:
            if provider == "gemini":
                from j2py.llm.usage import record_gemini_cache_hit

                record_gemini_cache_hit(model=resolved_model)
            return cached

    if provider == "anthropic":
        result = _translate_with_anthropic(
            model=resolved_model,
            system=system,
            messages=messages,
        )
    elif provider == "gemini":
        result = _translate_with_gemini(
            model=resolved_model,
            system_text=_system_text(system),
            contents=_message_text(messages),
        )
    elif provider == "openai":
        result = _translate_with_openai(
            model=resolved_model,
            system_text=_system_text(system),
            contents=_message_text(messages),
            base_url=base_url,
        )
    else:  # pragma: no cover - Literal prevents this for typed callers
        raise ValueError(f"Unsupported LLM provider: {provider}")

    if use_cache:
        _response_cache()[key] = result

    return result


def advise_with_doctor_assessment(
    *,
    evidence: str,
    evidence_fingerprint: str,
    output_format: str,
    model: str | None = None,
    provider: LLMProvider = "anthropic",
    base_url: str | None = None,
    use_cache: bool = True,
    config_fingerprint: str = "",
    max_evidence_items: int = 12,
) -> str:
    """Generate migration advice from deterministic doctor-assessment evidence."""
    from j2py.llm.prompts import build_doctor_advice_prompt

    if output_format not in {"markdown", "json"}:
        raise ValueError("unsupported advice output format")

    system, messages = build_doctor_advice_prompt(evidence_json=evidence)
    resolved_model = resolve_model(provider, model, base_url)
    endpoint = cache_endpoint_identity(provider, base_url)

    key = _advice_cache_key(
        provider=provider,
        model=resolved_model,
        context=evidence,
        context_fingerprint=evidence_fingerprint,
        config_fingerprint=config_fingerprint,
        output_format=output_format,
        max_evidence_items=max_evidence_items,
        system=_system_text(system),
        endpoint=endpoint,
    )
    if use_cache:
        cached: str | None = _response_cache().get(key)
        if cached is not None:
            return cached

    if provider == "anthropic":
        result = _translate_with_anthropic(
            model=resolved_model,
            system=system,
            messages=messages,
        )
    elif provider == "gemini":
        result = _translate_with_gemini(
            model=resolved_model,
            system_text=_system_text(system),
            contents=_message_text(messages),
        )
    elif provider == "openai":
        result = _translate_with_openai(
            model=resolved_model,
            system_text=_system_text(system),
            contents=_message_text(messages),
            base_url=base_url,
        )
    else:  # pragma: no cover - Literal prevents this for typed callers
        raise ValueError(f"Unsupported LLM provider: {provider}")

    if use_cache:
        _response_cache()[key] = result
    return result


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    retry=retry_if_not_exception_type(
        (LLMTruncationError, LLMRefusalError, MissingGeminiExtraError, MissingOpenAIExtraError)
    ),
)
def review_translation_with_llm(
    *,
    java_source: str,
    python_source: str,
    context: str = "",
    diagnostics: str = "",
    validation_summary: str = "",
    structural_summary: str = "",
    source_path: str = "",
    output_path: str = "",
    config_fingerprint: str = "",
    model: str | None = None,
    provider: LLMProvider = "anthropic",
    base_url: str | None = None,
    use_cache: bool = True,
) -> list[LlmReviewFinding]:
    """Ask the configured LLM to review translated output without changing it."""
    from j2py.llm.prompts import build_review_prompt

    system, messages = build_review_prompt(
        java_source=java_source,
        python_source=python_source,
        context=context,
        diagnostics=diagnostics,
        validation_summary=validation_summary,
        structural_summary=structural_summary,
        source_path=source_path,
        output_path=output_path,
    )
    resolved_model = resolve_model(provider, model, base_url)
    endpoint = cache_endpoint_identity(provider, base_url)
    key = _review_cache_key(
        provider=provider,
        model=resolved_model,
        java_source=java_source,
        python_source=python_source,
        context=context,
        diagnostics=diagnostics,
        validation_summary=validation_summary,
        structural_summary=structural_summary,
        config_fingerprint=config_fingerprint,
        system=_system_text(system),
        endpoint=endpoint,
        source_path=source_path,
        output_path=output_path,
    )
    if use_cache:
        cached: str | None = _response_cache().get(key)
        if cached is not None:
            return parse_review_findings(cached)

    if provider == "anthropic":
        response_text = _translate_with_anthropic(
            model=resolved_model,
            system=system,
            messages=messages,
        )
    elif provider == "gemini":
        response_text = _translate_with_gemini(
            model=resolved_model,
            system_text=_system_text(system),
            contents=_message_text(messages),
        )
    elif provider == "openai":
        response_text = _translate_with_openai(
            model=resolved_model,
            system_text=_system_text(system),
            contents=_message_text(messages),
            base_url=base_url,
        )
    else:  # pragma: no cover - Literal prevents this for typed callers
        raise ValueError(f"Unsupported LLM provider: {provider}")

    findings = parse_review_findings(response_text)
    if use_cache:
        _response_cache()[key] = response_text
    return findings


def _translate_with_anthropic(
    *,
    model: str,
    system: list[TextPromptBlock],
    messages: list[dict[str, object]],
) -> str:
    anthropic = _import_anthropic()
    # Stream the response: at MAX_OUTPUT_TOKENS the SDK refuses a non-streaming
    # request (estimated >10 min → ValueError). get_final_message() still yields the
    # full Message, including stop_reason, once the stream completes.
    with get_client().messages.stream(
        model=model,
        max_tokens=MAX_OUTPUT_TOKENS,
        system=cast(Iterable[Any], system),
        messages=messages,
    ) as stream:
        response = stream.get_final_message()

    if getattr(response, "stop_reason", None) == "max_tokens":
        raise LLMTruncationError(
            "LLM response hit the max_tokens limit; the translation is truncated and "
            "would emit broken Python. Split the class into smaller units before retrying."
        )

    if getattr(response, "stop_reason", None) == "refusal":
        raise LLMRefusalError(
            "Anthropic declined the LLM request (stop_reason: refusal); the rule-layer "
            "output is kept. Retry with a different --model if the class needs LLM help."
        )

    # Current Claude models think by default, so the response can start with thinking
    # blocks; the translation is the concatenated text blocks.
    text = "".join(
        block.text for block in response.content if isinstance(block, anthropic.types.TextBlock)
    )
    if not text:
        raise RuntimeError("Anthropic response did not include text output")
    return _strip_fences(text)


def _translate_with_gemini(*, model: str, system_text: str, contents: str) -> str:
    types = _import_google_genai_types()
    client = get_gemini_client()
    # Use the streaming endpoint for parity with Anthropic at the 32K output-token
    # budget. Large class translations can run long enough that one-shot provider calls
    # are more likely to hit SDK/client timeout guards, while the streaming response still
    # exposes chunk text and final finish reasons for truncation detection.
    chunks = client.models.generate_content_stream(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            max_output_tokens=MAX_OUTPUT_TOKENS,
            system_instruction=system_text,
        ),
    )
    parts: list[str] = []
    last_chunk: object | None = None
    for chunk in chunks:
        last_chunk = chunk
        if _gemini_hit_max_tokens(chunk):
            raise LLMTruncationError(
                "Gemini response hit the max_output_tokens limit; the translation is "
                "truncated and would emit broken Python. Split the class into smaller "
                "units before retrying."
            )
        text = getattr(chunk, "text", None)
        if isinstance(text, str):
            parts.append(text)
    if not parts:
        raise RuntimeError("Gemini response did not include text output")
    from j2py.llm.usage import record_gemini_api_usage

    if last_chunk is not None:
        record_gemini_api_usage(model=model, response=last_chunk)
    return _strip_fences("".join(parts))


def _translate_with_openai(
    *,
    model: str,
    system_text: str,
    contents: str,
    base_url: str | None,
) -> str:
    client = get_openai_client(base_url)
    # OpenAI's API deprecates ``max_tokens`` in favor of ``max_completion_tokens`` (which
    # also bounds reasoning tokens); other OpenAI-compatible servers commonly accept only
    # ``max_tokens``.
    token_limit: dict[str, int] = (
        {"max_completion_tokens": MAX_OUTPUT_TOKENS}
        if is_openai_api_endpoint(base_url)
        else {"max_tokens": MAX_OUTPUT_TOKENS}
    )
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_text},
            {"role": "user", "content": contents},
        ],
        **token_limit,
    )
    choices = getattr(response, "choices", None)
    if not choices:
        raise RuntimeError("OpenAI-compatible response did not include choices")
    choice = choices[0]
    finish_reason = getattr(choice, "finish_reason", None)
    if str(finish_reason).lower() in {"length", "max_tokens"}:
        raise LLMTruncationError(
            "OpenAI-compatible response hit the output-token limit; the translation is "
            "truncated and would emit broken Python. Split the class into smaller units "
            "before retrying."
        )
    message = getattr(choice, "message", None)
    text = getattr(message, "content", None)
    if not isinstance(text, str) or not text:
        raise RuntimeError("OpenAI-compatible response did not include text output")
    return _strip_fences(text)


def _message_text(messages: list[dict[str, object]]) -> str:
    parts: list[str] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
    return "\n\n".join(parts)


def _gemini_hit_max_tokens(response: object) -> bool:
    candidates = getattr(response, "candidates", None)
    if not candidates:
        return False
    first = candidates[0]
    reason = getattr(first, "finish_reason", None)
    reason_name = getattr(reason, "name", None)
    reason_text = reason_name if isinstance(reason_name, str) else str(reason)
    return reason_text.upper().endswith("MAX_TOKENS")


def _strip_fences(text: str) -> str:
    """Strip markdown code fences LLMs sometimes add despite being asked not to."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        # drop opening fence line (```python, ```py, or plain ```)
        start = 1
        # find closing fence
        end = len(lines)
        for i in range(len(lines) - 1, 0, -1):
            if lines[i].strip() == "```":
                end = i
                break
        return "\n".join(lines[start:end]) + "\n"
    return text
