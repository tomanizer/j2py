"""Tests for LLM client wrappers without live API calls."""

import builtins
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import anthropic
import pytest

import j2py.llm.client as client_mod
from j2py.llm.usage import usage_log_path


class FakeCache:
    def __init__(self, cached: str | None = None) -> None:
        self.cached = cached
        self.written: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.cached

    def __setitem__(self, key: str, value: str) -> None:
        self.written[key] = value


class FakeStream:
    """Context-manager stand-in for ``client.messages.stream(...)``."""

    def __init__(self, message: Any) -> None:
        self._message = message

    def __enter__(self) -> "FakeStream":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def get_final_message(self) -> Any:
        return self._message


class FakeGenerateContentConfig:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs


def _message(text: str = "translated python", *, stop_reason: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[anthropic.types.TextBlock(type="text", text=text)],
    )


def _install_fake_google_genai_types(monkeypatch: pytest.MonkeyPatch) -> None:
    google_mod = ModuleType("google")
    genai_mod = ModuleType("google.genai")
    genai_types_mod = ModuleType("google.genai.types")
    genai_types_mod.GenerateContentConfig = FakeGenerateContentConfig  # type: ignore[attr-defined]
    genai_mod.types = genai_types_mod  # type: ignore[attr-defined]
    google_mod.genai = genai_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google", google_mod)
    monkeypatch.setitem(sys.modules, "google.genai", genai_mod)
    monkeypatch.setitem(sys.modules, "google.genai.types", genai_types_mod)


def _install_fake_openai(
    monkeypatch: pytest.MonkeyPatch,
    *,
    client_factory: type,
) -> None:
    openai_mod = ModuleType("openai")
    openai_mod.OpenAI = client_factory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", openai_mod)


def test_translate_with_llm_returns_cached_value(monkeypatch) -> None:
    monkeypatch.setattr(client_mod, "_cache", FakeCache("cached python"))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="claude-test",
    )

    assert result == "cached python"


def test_advise_with_doctor_assessment_returns_cached_value(monkeypatch) -> None:
    monkeypatch.setattr(client_mod, "_cache", FakeCache("cached advice"))

    result = client_mod.advise_with_doctor_assessment(
        evidence='{"files": []}',
        evidence_fingerprint="abc",
        output_format="markdown",
        provider="anthropic",
        model="claude-test",
    )

    assert result == "cached advice"


def test_advise_with_doctor_assessment_calls_client_and_writes_cache(monkeypatch) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            assert kwargs["model"] == "claude-test"
            assert kwargs["system"][0]["cache_control"] == {"type": "ephemeral"}
            return FakeStream(_message("advice text"))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    result = client_mod.advise_with_doctor_assessment(
        evidence='{"files": []}',
        evidence_fingerprint="abc",
        output_format="markdown",
        provider="anthropic",
        model="claude-test",
    )

    assert result == "advice text"
    assert list(cache.written.values()) == ["advice text"]


def test_translate_with_llm_calls_client_and_writes_cache(monkeypatch) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            assert kwargs["model"] == "claude-test"
            assert kwargs["system"][0]["cache_control"] == {
                "type": "ephemeral",
            }
            return FakeStream(_message("translated python"))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="claude-test",
    )

    assert result == "translated python"
    assert list(cache.written.values()) == ["translated python"]


def test_get_client_requires_anthropic_credentials(monkeypatch) -> None:
    monkeypatch.setattr(client_mod, "load_repo_dotenv", lambda: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(client_mod, "_anthropic_sdk_credentials_found", lambda: False)
    monkeypatch.setattr(client_mod, "_client", None)

    with pytest.raises(RuntimeError) as exc_info:
        client_mod.get_client()

    message = str(exc_info.value)
    assert "ANTHROPIC_API_KEY" in message
    assert "ant auth login" in message


def test_get_client_uses_sdk_credential_chain_without_api_key(monkeypatch) -> None:
    constructed: list[dict[str, Any]] = []

    class FakeAnthropic:
        def __init__(self, **kwargs: Any) -> None:
            constructed.append(kwargs)

    monkeypatch.setattr(client_mod, "load_repo_dotenv", lambda: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(client_mod, "_anthropic_sdk_credentials_found", lambda: True)
    monkeypatch.setattr(
        client_mod, "_import_anthropic", lambda: SimpleNamespace(Anthropic=FakeAnthropic)
    )
    monkeypatch.setattr(client_mod, "_client", None)

    client = client_mod.get_client()

    assert isinstance(client, FakeAnthropic)
    # No explicit api_key: the SDK resolves keys, tokens, and `ant auth login` profiles.
    assert constructed == [{}]


def test_anthropic_credentials_available_prefers_api_key(monkeypatch) -> None:
    def fail() -> bool:
        raise AssertionError("SDK chain should not be consulted when a key is set")

    monkeypatch.setattr(client_mod, "load_repo_dotenv", lambda: None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(client_mod, "_anthropic_sdk_credentials_found", fail)

    assert client_mod.anthropic_credentials_available() is True


def test_sdk_credentials_found_reads_ant_profile(monkeypatch, tmp_path: Path) -> None:
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "ANTHROPIC_FEDERATION_RULE_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
    assert client_mod._anthropic_sdk_credentials_found() is False

    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "token")
    assert client_mod._anthropic_sdk_credentials_found() is True


def test_get_gemini_client_requires_api_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(client_mod, "_gemini_client", None)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        client_mod.get_gemini_client()


def test_get_gemini_client_rejects_gcloud_oauth_token(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "ya29.oauth-token")
    monkeypatch.setattr(client_mod, "_gemini_client", None)

    with pytest.raises(RuntimeError, match="OAuth access token"):
        client_mod.get_gemini_client()


def test_get_gemini_client_reports_missing_optional_extra(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr(client_mod, "_gemini_client", None)
    real_import = builtins.__import__

    def fake_import(
        name: str,
        globals: dict[str, object] | None = None,
        locals: dict[str, object] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> object:
        if name == "google" and "genai" in fromlist:
            raise ImportError("cannot import name 'genai' from 'google'", name="google")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(RuntimeError) as exc_info:
        client_mod.get_gemini_client()

    message = str(exc_info.value)
    assert "optional Gemini extra" in message
    assert client_mod.GEMINI_EXTRA_INSTALL_HINT in message


def test_get_gemini_client_does_not_mask_installed_sdk_import_errors(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr(client_mod, "_gemini_client", None)
    real_import = builtins.__import__

    def fake_import(
        name: str,
        globals: dict[str, object] | None = None,
        locals: dict[str, object] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> object:
        if name == "google" and "genai" in fromlist:
            raise ImportError("broken google-genai dependency", name="google.genai._broken")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(ImportError, match="broken google-genai dependency") as exc_info:
        client_mod.get_gemini_client()

    assert not isinstance(exc_info.value, client_mod.MissingGeminiExtraError)


def test_get_openai_client_requires_api_key(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        client_mod.get_openai_client()


def test_get_openai_client_reports_missing_optional_extra(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_openai_clients", {})
    real_import = builtins.__import__

    def fake_import(
        name: str,
        globals: dict[str, object] | None = None,
        locals: dict[str, object] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> object:
        if name == "openai":
            raise ImportError("No module named 'openai'", name="openai")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(RuntimeError) as exc_info:
        client_mod.get_openai_client()

    message = str(exc_info.value)
    assert "optional OpenAI extra" in message
    assert client_mod.OPENAI_EXTRA_INSTALL_HINT in message


def test_resolve_model_defaults_by_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_mod, "load_repo_dotenv", lambda: None)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert client_mod.resolve_model("anthropic", None) == "claude-sonnet-5-5"
    assert client_mod.resolve_model("gemini", None) == "gemini-3.5-flash"
    assert client_mod.resolve_model("gemini", "custom-gemini") == "custom-gemini"
    assert client_mod.resolve_model("openai", None) == "gpt-6.2-sol"
    assert client_mod.resolve_model("openai", None, "https://api.openai.com/v1") == "gpt-6.2-sol"


def test_resolve_model_requires_explicit_model_for_other_openai_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client_mod, "load_repo_dotenv", lambda: None)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    with pytest.raises(ValueError) as exc_info:
        client_mod.resolve_model("openai", None, "https://provider.example/v1")

    message = str(exc_info.value)
    assert "requires an explicit --model" in message
    assert "endpoint model IDs are deployment-specific" in message
    assert "--model provider-model-id" in message
    assert (
        client_mod.resolve_model("openai", "provider-model", "https://provider.example/v1")
        == "provider-model"
    )

    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:8000/v1")
    with pytest.raises(ValueError, match="requires an explicit --model"):
        client_mod.resolve_model("openai", None)

    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        client_mod.resolve_model(
            "invalid-provider",
            None,  # type: ignore[arg-type]  # Exercise runtime guard.
        )


def test_translate_with_llm_skips_thinking_blocks_before_text(monkeypatch) -> None:
    cache = FakeCache()
    message = SimpleNamespace(
        stop_reason="end_turn",
        content=[
            anthropic.types.ThinkingBlock(type="thinking", thinking="", signature="sig"),
            anthropic.types.TextBlock(type="text", text="```python\ntranslated python\n```"),
        ],
    )

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            return FakeStream(message)

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
    )

    assert result == "translated python\n"
    assert list(cache.written.values()) == ["translated python\n"]


def test_translate_with_llm_raises_on_anthropic_refusal_without_retry(monkeypatch) -> None:
    cache = FakeCache()
    calls = {"count": 0}

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            calls["count"] += 1
            return FakeStream(SimpleNamespace(stop_reason="refusal", content=[]))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    with pytest.raises(client_mod.LLMRefusalError):
        client_mod.translate_with_llm(
            java_source="class A {}",
            partial_python="class A:\n    pass\n",
        )

    assert calls["count"] == 1
    assert cache.written == {}


def test_translate_with_llm_cache_key_includes_config_fingerprint(monkeypatch) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            return FakeStream(_message())

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        config_fingerprint="one",
        model="claude-test",
    )
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        config_fingerprint="two",
        model="claude-test",
    )


def test_advise_with_doctor_assessment_cache_key_includes_output_format_and_evidence_fingerprint(
    monkeypatch,
) -> None:
    cache = FakeCache()
    calls: list[str] = []

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            calls.append(kwargs["messages"][0]["content"])
            return FakeStream(_message("advice"))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    client_mod.advise_with_doctor_assessment(
        evidence='{"risk": 1}',
        evidence_fingerprint="fp-1",
        output_format="markdown",
        provider="anthropic",
        model="claude-test",
    )
    client_mod.advise_with_doctor_assessment(
        evidence='{"risk": 1}',
        evidence_fingerprint="fp-1",
        output_format="json",
        provider="anthropic",
        model="claude-test",
    )

    assert len(cache.written) == 2
    assert len(calls) == 2
    assert all('"risk": 1' in call for call in calls)


def test_translate_with_llm_cache_key_includes_provider(monkeypatch) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            return FakeStream(_message("anthropic python"))

    class Models:
        def generate_content_stream(self, **kwargs: Any) -> list[SimpleNamespace]:
            return [SimpleNamespace(text="gemini python", candidates=[])]

    _install_fake_google_genai_types(monkeypatch)
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))
    monkeypatch.setattr(client_mod, "get_gemini_client", lambda: SimpleNamespace(models=Models()))

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
        provider="anthropic",
    )
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
        provider="gemini",
    )

    assert sorted(cache.written.values()) == ["anthropic python", "gemini python"]


def test_review_translation_with_llm_calls_client_and_writes_separate_cache(monkeypatch) -> None:
    cache = FakeCache()
    calls: list[str] = []

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            calls.append(kwargs["messages"][0]["content"])
            return FakeStream(
                _message(
                    json.dumps(
                        {
                            "findings": [
                                {
                                    "severity": "warning",
                                    "category": "semantics",
                                    "source_line": 2,
                                    "output_line": 3,
                                    "message": "Check null handling.",
                                    "recommendation": "Compare behavior with Java tests.",
                                }
                            ]
                        }
                    )
                )
            )

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
    )
    findings = client_mod.review_translation_with_llm(
        java_source="class A {}",
        python_source="class A:\n    pass\n",
        model="same-model",
        validation_summary="Validation passed.",
    )

    assert len(cache.written) == 2
    assert len(calls) == 2
    assert "<python_output>" in calls[1]
    assert findings[0].severity == "warning"
    assert findings[0].category == "semantics"
    assert findings[0].source_line == 2
    assert findings[0].output_line == 3


def test_translate_with_llm_cache_key_includes_openai_base_url(monkeypatch) -> None:
    cache = FakeCache()
    calls: list[str | None] = []

    class OpenAIClient:
        def __init__(self, **kwargs: str) -> None:
            calls.append(kwargs.get("base_url"))
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                finish_reason="stop",
                                message=SimpleNamespace(content="openai python"),
                            )
                        ]
                    )
                )
            )

    _install_fake_openai(monkeypatch, client_factory=OpenAIClient)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
        provider="openai",
        base_url="https://one.example/v1",
    )
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
        provider="openai",
        base_url="https://two.example/v1",
    )

    assert len(cache.written) == 2
    assert calls == ["https://one.example/v1", "https://two.example/v1"]


def test_translate_with_llm_cache_key_includes_openai_base_url_env(monkeypatch) -> None:
    cache = FakeCache()
    calls: list[str | None] = []

    class OpenAIClient:
        def __init__(self, **kwargs: str) -> None:
            calls.append(kwargs.get("base_url"))
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                finish_reason="stop",
                                message=SimpleNamespace(content="openai python"),
                            )
                        ]
                    )
                )
            )

    _install_fake_openai(monkeypatch, client_factory=OpenAIClient)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    monkeypatch.setenv("OPENAI_BASE_URL", "https://one.example/v1")
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
        provider="openai",
    )
    monkeypatch.setenv("OPENAI_BASE_URL", "https://two.example/v1")
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="same-model",
        provider="openai",
    )

    assert len(cache.written) == 2
    assert calls == ["https://one.example/v1", "https://two.example/v1"]


def test_translate_with_llm_cache_key_includes_validation_feedback(monkeypatch) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            return FakeStream(_message())

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        validation_feedback="SyntaxError: first",
        model="claude-test",
    )
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        validation_feedback="SyntaxError: second",
        model="claude-test",
    )

    assert len(cache.written) == 2


def test_translate_with_llm_cache_key_includes_previous_python(monkeypatch) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            return FakeStream(_message())

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        validation_feedback="SyntaxError: repair",
        previous_python="def broken_one(:\n",
        model="claude-test",
    )
    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        validation_feedback="SyntaxError: repair",
        previous_python="def broken_two(:\n",
        model="claude-test",
    )

    assert len(cache.written) == 2


def test_translate_with_llm_retries_transient_client_failure(monkeypatch) -> None:
    cache = FakeCache()
    calls = {"count": 0}

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient")
            return FakeStream(_message("translated after retry"))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="claude-test",
        use_cache=False,
    )

    assert result == "translated after retry"
    assert calls["count"] == 2


def test_translate_with_llm_calls_gemini_and_writes_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("J2PY_LLM_USAGE", "1")
    log = usage_log_path()
    assert log.is_relative_to(tmp_path)

    cache = FakeCache()
    observed: dict[str, Any] = {}

    class Models:
        def generate_content_stream(self, **kwargs: Any) -> list[SimpleNamespace]:
            observed.update(kwargs)
            return [
                SimpleNamespace(text="translated ", candidates=[]),
                SimpleNamespace(
                    text="python",
                    candidates=[],
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10,
                        candidates_token_count=20,
                        total_token_count=30,
                    ),
                ),
            ]

    _install_fake_google_genai_types(monkeypatch)
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_gemini_client", lambda: SimpleNamespace(models=Models()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="gemini",
        model="gemini-test",
    )

    assert result == "translated python"
    assert observed["model"] == "gemini-test"
    assert not (tmp_path / ".j2py" / "harvest").exists()
    assert json.loads(log.read_text(encoding="utf-8"))["model"] == "gemini-test"
    assert "class A {}" in observed["contents"]
    assert "class A:" in observed["contents"]
    assert observed["config"].kwargs["max_output_tokens"] == client_mod.MAX_OUTPUT_TOKENS
    assert "expert Java-to-Python translator" in observed["config"].kwargs["system_instruction"]
    assert list(cache.written.values()) == ["translated python"]


def test_translate_with_llm_calls_openai_compatible_and_writes_cache(monkeypatch) -> None:
    cache = FakeCache()
    observed: dict[str, Any] = {}

    class Completions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            observed.update(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content="```python\ntranslated python\n```"),
                    )
                ]
            )

    class OpenAIClient:
        def __init__(self, **kwargs: str) -> None:
            observed["client_kwargs"] = kwargs
            self.chat = SimpleNamespace(completions=Completions())

    _install_fake_openai(monkeypatch, client_factory=OpenAIClient)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="openai",
        model="provider-model-id",
        base_url="https://provider.example/v1",
    )

    assert result == "translated python\n"
    assert observed["client_kwargs"] == {
        "api_key": "openai-key",
        "base_url": "https://provider.example/v1",
    }
    assert observed["model"] == "provider-model-id"
    assert observed["max_tokens"] == client_mod.MAX_OUTPUT_TOKENS
    assert "max_completion_tokens" not in observed
    assert observed["messages"][0]["role"] == "system"
    assert "expert Java-to-Python translator" in observed["messages"][0]["content"]
    assert "class A {}" in observed["messages"][1]["content"]
    assert "class A:" in observed["messages"][1]["content"]
    assert list(cache.written.values()) == ["translated python\n"]


def test_translate_with_llm_openai_api_defaults_model_and_completion_token_limit(
    monkeypatch,
) -> None:
    observed: dict[str, Any] = {}

    class Completions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            observed.update(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content="```python\ntranslated python\n```"),
                    )
                ]
            )

    class OpenAIClient:
        def __init__(self, **kwargs: str) -> None:
            observed["client_kwargs"] = kwargs
            self.chat = SimpleNamespace(completions=Completions())

    _install_fake_openai(monkeypatch, client_factory=OpenAIClient)
    monkeypatch.setattr(client_mod, "load_repo_dotenv", lambda: None)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_cache", FakeCache())
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="openai",
    )

    assert result == "translated python\n"
    assert observed["client_kwargs"] == {"api_key": "openai-key"}
    assert observed["model"] == "gpt-6.2-sol"
    assert observed["max_completion_tokens"] == client_mod.MAX_OUTPUT_TOKENS
    assert "max_tokens" not in observed


def test_translate_with_llm_gemini_records_usage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cache = FakeCache()
    log_path = tmp_path / "usage.jsonl"
    monkeypatch.setenv("J2PY_LLM_USAGE_PATH", str(log_path))

    class Models:
        def generate_content_stream(self, **kwargs: Any) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(text="translated python", candidates=[]),
                SimpleNamespace(
                    text="",
                    candidates=[],
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=100,
                        candidates_token_count=50,
                        total_token_count=150,
                    ),
                ),
            ]

    _install_fake_google_genai_types(monkeypatch)
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_gemini_client", lambda: SimpleNamespace(models=Models()))

    client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="gemini",
        model="gemini-3.5-flash",
    )

    payload = json.loads(log_path.read_text(encoding="utf-8").strip())
    assert payload["kind"] == "api_call"
    assert payload["prompt_tokens"] == 100
    assert payload["candidates_tokens"] == 50


def test_translate_with_llm_strips_gemini_fenced_response(monkeypatch: Any) -> None:
    cache = FakeCache()

    class Models:
        def generate_content_stream(self, **kwargs: Any) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(text="```python\ntranslated ", candidates=[]),
                SimpleNamespace(text="python\n```", candidates=[]),
            ]

    _install_fake_google_genai_types(monkeypatch)
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_gemini_client", lambda: SimpleNamespace(models=Models()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="gemini",
        model="gemini-test",
    )

    assert result == "translated python\n"
    assert list(cache.written.values()) == ["translated python\n"]


def test_translate_with_llm_retries_transient_gemini_failure(monkeypatch) -> None:
    calls = {"count": 0}

    class Models:
        def generate_content_stream(self, **kwargs: Any) -> list[SimpleNamespace]:
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient")
            return [SimpleNamespace(text="translated after retry", candidates=[])]

    _install_fake_google_genai_types(monkeypatch)
    monkeypatch.setattr(client_mod, "get_gemini_client", lambda: SimpleNamespace(models=Models()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="gemini",
        model="gemini-test",
        use_cache=False,
    )

    assert result == "translated after retry"
    assert calls["count"] == 2


def test_translate_with_llm_retries_transient_openai_failure(monkeypatch) -> None:
    calls = {"count": 0}

    class Completions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient")
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content="translated after retry"),
                    )
                ]
            )

    class OpenAIClient:
        def __init__(self, **kwargs: str) -> None:
            self.chat = SimpleNamespace(completions=Completions())

    _install_fake_openai(monkeypatch, client_factory=OpenAIClient)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        provider="openai",
        model="provider-model-id",
        use_cache=False,
    )

    assert result == "translated after retry"
    assert calls["count"] == 2


def test_translate_with_llm_raises_on_truncation(monkeypatch) -> None:
    cache = FakeCache()
    calls = {"count": 0}

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            calls["count"] += 1
            return FakeStream(_message("truncated parti", stop_reason="max_tokens"))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    with pytest.raises(client_mod.LLMTruncationError):
        client_mod.translate_with_llm(
            java_source="class A {}",
            partial_python="class A:\n    pass\n",
            model="claude-test",
            use_cache=True,
        )

    # truncation is not retried (deterministic) and the partial text is never cached
    assert calls["count"] == 1
    assert cache.written == {}


def test_translate_with_llm_raises_on_gemini_truncation(monkeypatch) -> None:
    cache = FakeCache()
    calls = {"count": 0}

    class Models:
        def generate_content_stream(self, **kwargs: Any) -> list[SimpleNamespace]:
            calls["count"] += 1
            reason = SimpleNamespace(name="MAX_TOKENS")
            return [
                SimpleNamespace(text="truncated parti", candidates=[]),
                SimpleNamespace(
                    text="",
                    candidates=[SimpleNamespace(finish_reason=reason)],
                ),
            ]

    _install_fake_google_genai_types(monkeypatch)
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_gemini_client", lambda: SimpleNamespace(models=Models()))

    with pytest.raises(client_mod.LLMTruncationError):
        client_mod.translate_with_llm(
            java_source="class A {}",
            partial_python="class A:\n    pass\n",
            provider="gemini",
            model="gemini-test",
            use_cache=True,
        )

    assert calls["count"] == 1
    assert cache.written == {}


def test_translate_with_llm_raises_on_openai_truncation(monkeypatch) -> None:
    cache = FakeCache()
    calls = {"count": 0}

    class Completions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            calls["count"] += 1
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="length",
                        message=SimpleNamespace(content="truncated parti"),
                    )
                ]
            )

    class OpenAIClient:
        def __init__(self, **kwargs: str) -> None:
            self.chat = SimpleNamespace(completions=Completions())

    _install_fake_openai(monkeypatch, client_factory=OpenAIClient)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "_openai_clients", {})

    with pytest.raises(client_mod.LLMTruncationError):
        client_mod.translate_with_llm(
            java_source="class A {}",
            partial_python="class A:\n    pass\n",
            provider="openai",
            model="provider-model-id",
            use_cache=True,
        )

    assert calls["count"] == 1
    assert cache.written == {}


@pytest.mark.parametrize(
    "raw,expected",
    [
        # plain python fence
        ("```python\nclass A:\n    pass\n```", "class A:\n    pass\n"),
        # bare fence
        ("```\nclass A:\n    pass\n```", "class A:\n    pass\n"),
        # no fence — passthrough
        ("class A:\n    pass\n", "class A:\n    pass\n"),
        # fence with trailing whitespace
        ("```python\nclass A:\n    pass\n```\n", "class A:\n    pass\n"),
    ],
)
def test_strip_fences(raw: str, expected: str) -> None:
    assert client_mod._strip_fences(raw) == expected


def test_translate_with_llm_strips_fenced_response(monkeypatch: Any) -> None:
    cache = FakeCache()

    class Messages:
        def stream(self, **kwargs: Any) -> FakeStream:
            return FakeStream(_message("```python\ntranslated python\n```"))

    monkeypatch.setattr(client_mod, "_cache", cache)
    monkeypatch.setattr(client_mod, "get_client", lambda: SimpleNamespace(messages=Messages()))

    result = client_mod.translate_with_llm(
        java_source="class A {}",
        partial_python="class A:\n    pass\n",
        model="claude-test",
    )

    assert result == "translated python\n"
    assert list(cache.written.values()) == ["translated python\n"]


def test_offline_cli_without_writable_provider_cache(tmp_path: Path) -> None:
    import os
    import subprocess

    home = tmp_path / "home"
    home.mkdir()
    (home / ".cache").write_text("cannot create a subdirectory here")
    source = tmp_path / "src"
    source.mkdir()
    (source / "Demo.java").write_text("public class Demo {}")
    output = tmp_path / "out"
    for args in (
        ["--help"],
        ["doctor", "assess", str(source)],
        ["translate", str(source), "-o", str(output), "--no-llm", "--no-validate"],
    ):
        proc = subprocess.run(
            [sys.executable, "-m", "j2py.cli.main", *args],
            env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, proc.stderr
    assert (output / "Demo.py").exists()


def test_response_cache_opens_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    factory = Mock(return_value=FakeCache())
    monkeypatch.setattr(client_mod, "_cache", None)
    monkeypatch.setattr(client_mod.diskcache, "Cache", factory)
    assert client_mod._response_cache() is client_mod._response_cache()
    factory.assert_called_once()
