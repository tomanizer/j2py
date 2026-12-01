"""Release-prep check: report newer provider models than j2py's built-in LLM defaults.

ADRs 0026 and 0027 pin the built-in defaults and review them every release. This script lists
the Anthropic and OpenAI model catalogs and reports when a newer model in the same line
(Claude Sonnet, GPT Sol) exists, or when a default is missing from the catalog.

It calls provider APIs, so it is never part of ``make check`` or ``make release-check``.
Run it with ``make llm-default-check``. Anthropic uses ``ANTHROPIC_API_KEY`` or an
``ant auth login`` profile; OpenAI uses ``OPENAI_API_KEY``. A provider without
credentials is skipped.

Exit codes: 0 when every checked default is current, 1 when a default should be reviewed,
2 when a provider catalog could not be listed (for example an invalid API key).
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from j2py.dotenv import load_repo_dotenv
from j2py.llm.client import (
    DEFAULT_MODELS,
    DEFAULT_OPENAI_MODEL,
    OPENAI_API_HOST,
    anthropic_credentials_available,
)

ANTHROPIC_SONNET = re.compile(r"^claude-sonnet-\d+(?:-\d+)?$")
OPENAI_SOL = re.compile(r"^gpt-\d+(?:\.\d+)?-sol$")
# Pin the catalogs to the providers' own APIs: the SDKs otherwise honor
# ANTHROPIC_BASE_URL / OPENAI_BASE_URL, which may point at a proxy or an
# OpenAI-compatible server whose catalog is not the one the defaults track.
ANTHROPIC_API_URL = "https://api.anthropic.com"
OPENAI_API_URL = f"https://{OPENAI_API_HOST}/v1"


@dataclass(frozen=True)
class CatalogModel:
    id: str
    created: float


@dataclass(frozen=True)
class DefaultCheck:
    provider: str
    default: str
    newest: str | None
    default_listed: bool

    @property
    def needs_review(self) -> bool:
        return not self.default_listed or (self.newest is not None and self.newest != self.default)


def _timestamp(value: Any) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, int | float):
        return float(value)
    return 0.0


def check_default(
    provider: str,
    default: str,
    catalog: Iterable[CatalogModel],
    line: re.Pattern[str],
) -> DefaultCheck:
    models = list(catalog)
    in_line = [model for model in models if line.match(model.id)]
    newest = max(in_line, key=lambda model: model.created).id if in_line else None
    return DefaultCheck(
        provider=provider,
        default=default,
        newest=newest,
        default_listed=any(model.id == default for model in models),
    )


def anthropic_catalog() -> list[CatalogModel]:
    import anthropic

    # No explicit api_key: the SDK resolves ANTHROPIC_API_KEY or an `ant auth login`
    # profile, the same way j2py's translation client does.
    return [
        CatalogModel(id=model.id, created=_timestamp(model.created_at))
        for model in anthropic.Anthropic(base_url=ANTHROPIC_API_URL).models.list()
    ]


def openai_catalog() -> list[CatalogModel]:
    from openai import OpenAI

    return [
        CatalogModel(id=model.id, created=_timestamp(model.created))
        for model in OpenAI(base_url=OPENAI_API_URL).models.list()
    ]


def run(
    *,
    catalogs: dict[str, Callable[[], list[CatalogModel]]],
    env: dict[str, str],
    out: Callable[[str], None] = print,
    extra_credentials: dict[str, Callable[[], bool]] | None = None,
) -> int:
    providers = [
        ("anthropic", "ANTHROPIC_API_KEY", DEFAULT_MODELS["anthropic"], ANTHROPIC_SONNET),
        ("openai", "OPENAI_API_KEY", DEFAULT_OPENAI_MODEL, OPENAI_SOL),
    ]
    status = 0
    for provider, key_name, default, line in providers:
        has_extra = (extra_credentials or {}).get(provider, lambda: False)
        if not env.get(key_name, "").strip() and not has_extra():
            out(f"{provider}: skipped ({key_name} not set); default {default}")
            continue
        try:
            catalog = catalogs[provider]()
        except Exception as exc:  # noqa: BLE001 - report any provider failure, keep going
            # Report only the error type and HTTP status: provider messages can echo
            # parts of the API key.
            code = getattr(exc, "status_code", None)
            detail = f"{type(exc).__name__}" + (f" (HTTP {code})" if code else "")
            out(f"{provider}: ERROR could not list models: {detail}; check {key_name}")
            status = 2
            continue
        result = check_default(provider, default, catalog, line)
        if not result.default_listed:
            out(f"{provider}: REVIEW default {default} is not in the model catalog")
        if result.newest is not None and result.newest != default:
            out(f"{provider}: REVIEW newer model {result.newest} than default {default}")
        if result.needs_review:
            status = max(status, 1)
        else:
            out(f"{provider}: ok, default {default} is the newest in its line")
    return status


def main() -> int:
    load_repo_dotenv()
    return run(
        catalogs={"anthropic": anthropic_catalog, "openai": openai_catalog},
        env=dict(os.environ),
        extra_credentials={"anthropic": anthropic_credentials_available},
    )


if __name__ == "__main__":
    sys.exit(main())
