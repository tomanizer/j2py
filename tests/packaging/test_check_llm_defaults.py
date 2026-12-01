"""Tests for the release-prep LLM default-model check (no provider calls)."""

from __future__ import annotations

import runpy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = runpy.run_path(str(ROOT / "scripts" / "packaging" / "check_llm_defaults.py"))
CatalogModel = SCRIPT["CatalogModel"]
run = SCRIPT["run"]
DEFAULT_MODELS = SCRIPT["DEFAULT_MODELS"]
DEFAULT_OPENAI_MODEL = SCRIPT["DEFAULT_OPENAI_MODEL"]

KEYS = {"ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o"}


def _run(catalogs: dict[str, list[Any]], env: dict[str, str]) -> tuple[int, list[str]]:
    lines: list[str] = []
    status = run(
        catalogs={name: (lambda models=models: models) for name, models in catalogs.items()},
        env=env,
        out=lines.append,
    )
    return status, lines


def test_current_defaults_pass() -> None:
    status, lines = _run(
        {
            "anthropic": [
                CatalogModel("claude-sonnet-5", 1.0),
                CatalogModel(DEFAULT_MODELS["anthropic"], 2.0),
                CatalogModel("claude-opus-9", 3.0),
            ],
            "openai": [
                CatalogModel("gpt-6.1-terra", 3.0),
                CatalogModel(DEFAULT_OPENAI_MODEL, 2.0),
            ],
        },
        KEYS,
    )

    assert status == 0
    assert all(": ok" in line for line in lines)


def test_newer_sonnet_or_sol_needs_review() -> None:
    status, lines = _run(
        {
            "anthropic": [
                CatalogModel(DEFAULT_MODELS["anthropic"], 2.0),
                CatalogModel("claude-sonnet-6", 5.0),
            ],
            "openai": [
                CatalogModel(DEFAULT_OPENAI_MODEL, 2.0),
                CatalogModel("gpt-7-sol", 5.0),
            ],
        },
        KEYS,
    )

    assert status == 1
    assert any("newer model claude-sonnet-6" in line for line in lines)
    assert any("newer model gpt-7-sol" in line for line in lines)


def test_missing_default_needs_review() -> None:
    status, lines = _run(
        {"anthropic": [CatalogModel("claude-sonnet-6", 1.0)]}, {"ANTHROPIC_API_KEY": "a"}
    )

    assert status == 1
    assert any("is not in the model catalog" in line for line in lines)


def test_provider_without_key_is_skipped() -> None:
    status, lines = _run({}, {})

    assert status == 0
    assert lines == [
        f"anthropic: skipped (ANTHROPIC_API_KEY not set); default {DEFAULT_MODELS['anthropic']}",
        f"openai: skipped (OPENAI_API_KEY not set); default {DEFAULT_OPENAI_MODEL}",
    ]


def test_provider_error_reports_type_and_status_without_message() -> None:
    class AuthError(Exception):
        status_code = 401

    def failing() -> list[Any]:
        raise AuthError("Incorrect API key provided: sk-proj-secret")

    lines: list[str] = []
    status = run(
        catalogs={
            "anthropic": lambda: [CatalogModel(DEFAULT_MODELS["anthropic"], 1.0)],
            "openai": failing,
        },
        env=KEYS,
        out=lines.append,
    )

    assert status == 2
    expected = "openai: ERROR could not list models: AuthError (HTTP 401); check OPENAI_API_KEY"
    assert expected in lines
    assert not any("sk-proj" in line for line in lines)


def test_catalogs_are_pinned_to_provider_apis(monkeypatch) -> None:
    import sys
    from types import ModuleType, SimpleNamespace

    seen: dict[str, Any] = {}

    def factory(name: str) -> Any:
        def build(**kwargs: Any) -> SimpleNamespace:
            seen[name] = kwargs
            return SimpleNamespace(models=SimpleNamespace(list=lambda: []))

        return build

    anthropic_mod = ModuleType("anthropic")
    anthropic_mod.Anthropic = factory("anthropic")  # type: ignore[attr-defined]
    openai_mod = ModuleType("openai")
    openai_mod.OpenAI = factory("openai")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "anthropic", anthropic_mod)
    monkeypatch.setitem(sys.modules, "openai", openai_mod)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:8000/v1")

    assert SCRIPT["anthropic_catalog"]() == []
    assert SCRIPT["openai_catalog"]() == []
    assert seen["anthropic"] == {"base_url": "https://api.anthropic.com"}
    assert seen["openai"] == {"base_url": "https://api.openai.com/v1"}


def test_anthropic_cli_profile_counts_as_credentials() -> None:
    lines: list[str] = []
    status = run(
        catalogs={"anthropic": lambda: [CatalogModel(DEFAULT_MODELS["anthropic"], 1.0)]},
        env={},
        out=lines.append,
        extra_credentials={"anthropic": lambda: True},
    )

    assert status == 0
    assert (
        lines[0]
        == f"anthropic: ok, default {DEFAULT_MODELS['anthropic']} is the newest in its line"
    )
    assert lines[1].startswith("openai: skipped")
