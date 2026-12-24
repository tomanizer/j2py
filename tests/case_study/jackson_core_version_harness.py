"""Link only the pinned Jackson Core Version class, with no parser or test framework."""

from __future__ import annotations

from pathlib import Path

from j2py.config.loader import ConfigLoader
from j2py.pipeline import TranslationResult, translate_file
from tests.equivalence.harness import load_translated_module

JAVA_DIR = Path(__file__).parents[1] / "fixtures" / "case_study" / "jackson_core_version" / "java"
EXTERNAL_STUBS: dict[str, object] = {}


def translate_version() -> TranslationResult:
    return translate_file(
        JAVA_DIR / "Version.java",
        cfg=ConfigLoader().add_defaults().build(),
        use_llm=False,
        validate=False,
    )


def link_version(translation: TranslationResult) -> type:
    """Keep the residual patch inventory empty by loading the original output directly."""
    return load_translated_module(
        translation.python_source, "_jackson_core_version", injected_globals=EXTERNAL_STUBS
    ).Version
