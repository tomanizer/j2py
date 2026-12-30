"""Shared pytest fixtures for the j2py test suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from j2py.config.loader import ConfigLoader, TranslationConfig

FIXTURES = Path(__file__).parent / "fixtures"
JAVA_FIXTURES = FIXTURES / "java"
PYTHON_FIXTURES = FIXTURES / "python"
TARGET_FIXTURES = JAVA_FIXTURES / "targets"
CORPUS_CONSTRUCT_FIXTURES = FIXTURES / "corpus" / "constructs"
LLM_FIXTURES = FIXTURES / "llm"


@pytest.fixture(autouse=True)
def _isolate_llm_logs(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep stubbed repairs and usage out of the checkout's harvest logs."""
    if request.node.get_closest_marker("live_llm") is not None:
        # Explicit provider runs supply real observations for harvest triage.
        return
    logs = tmp_path / "llm-logs"
    monkeypatch.setenv("J2PY_LLM_HARVEST_PATH", str(logs / "records.jsonl"))
    monkeypatch.setenv("J2PY_LLM_USAGE_PATH", str(logs / "usage.jsonl"))


@pytest.fixture(scope="session")
def cfg() -> TranslationConfig:
    return ConfigLoader().add_defaults().build()
