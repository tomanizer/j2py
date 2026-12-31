"""CLI smoke tests."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from tenacity import RetryError
from typer.testing import CliRunner

import j2py.pipeline as pipeline
from j2py.cli import compare as cli_compare
from j2py.cli.main import app
from j2py.cli.output import console, print_validation
from j2py.doctor import DOCTOR_GATE_SCHEMA_VERSION, DOCTOR_SCHEMA_VERSION
from j2py.llm.review import LlmReviewFinding
from j2py.validate.checks import ValidationResult
from j2py.verify.structure import StructuralVerificationResult

FIXTURES = Path(__file__).parent.parent / "fixtures"


@pytest.fixture(autouse=True)
def _disable_rich_formatting_in_cli_tests() -> None:
    """Keep CLI assertions stable when pytest itself is attached to a TTY."""
    previous_no_color = console.no_color
    console.no_color = True
    try:
        yield
    finally:
        console.no_color = previous_no_color


_BRACKETS_JAVA = """
import java.util.Map;
class Brackets {
    int[] pick(Map<String, String> names, int[] values) {
        String label = "[red] :smile: [/] and a string that is long enough to pass eighty columns";
        return values;
    }
}
"""


@pytest.mark.parametrize("directory", [False, True])
def test_cli_dry_run_prints_the_source_it_would_write(tmp_path: Path, directory: bool) -> None:
    java = tmp_path / "src" / "Brackets.java"
    java.parent.mkdir()
    java.write_text(_BRACKETS_JAVA)
    source, output = (java.parent, tmp_path / "out") if directory else (java, tmp_path / "out.py")
    args = ["translate", str(source), "--output", str(output), "--no-llm", "--no-validate"]
    runner = CliRunner()
    assert runner.invoke(app, args).exit_code == 0
    written = (output / "Brackets.py" if directory else output).read_text()
    assert "names: dict[str, str], values: list[int]" in written
    assert "[red] :smile: [/]" in written

    result = runner.invoke(app, [*args, "--dry-run"])

    assert result.exit_code == 0, result.output
    assert written in result.stdout


def test_cli_prints_brackets_in_diagnostics_and_hints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    failed = ValidationResult(
        path=tmp_path / "A.py",
        syntax_ok=True,
        ruff_ok=True,
        mypy_ok=False,
        mypy_errors=['A.py:1: got "dict[str, int]" [/]'],
    )
    print_validation(failed)
    print_validation(
        ValidationResult(
            path=tmp_path / "A.py",
            syntax_ok=True,
            ruff_ok=True,
            mypy_ok=True,
            mypy_available=False,
            mypy_skipped_reason="unavailable",
        )
    )
    printed = " ".join(capsys.readouterr().out.split())
    assert 'got "dict[str, int]" [/]' in printed
    assert "j2py-converter[validate]" in printed


def test_cli_translate_dry_run_without_llm() -> None:
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(FIXTURES / "java" / "HelloWorld.java"),
            "--no-llm",
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert "class HelloWorld:" in result.output
    assert "def get_name" in result.output


def test_cli_translate_auto_discovery_ignores_python_config(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py_config.py").write_text(
        "raise RuntimeError('auto-discovered Python config executed')\n",
    )
    observed_target_python: list[str] = []

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed_target_python.append(cfg.target_python)
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--dry-run"],
    )

    assert result.exit_code == 0
    assert observed_target_python == ["3.11"]


def test_cli_translate_help_uses_provider_neutral_llm_wording() -> None:
    from typer.main import get_command

    translate_cmd = get_command(app).commands["translate"]
    option_help = {
        opt: param.help or ""
        for param in translate_cmd.params
        for opt in getattr(param, "opts", ())
    }

    assert "--llm-provider" in option_help
    assert "anthropic, gemini, or openai" in option_help["--llm-provider"]
    assert "--llm-base-url" in option_help
    assert "--llm-review" in option_help
    assert "--llm-review-scope" in option_help
    assert "--review-report" in option_help
    assert "LLM model ID" in option_help["--model"]
    assert "ANTHROPIC_API_KEY" not in option_help["--llm"]
    assert "Claude model" not in option_help["--model"]


def test_cli_translate_forwards_llm_provider_and_model(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update(
            {
                "use_llm": use_llm,
                "model": model,
                "llm_provider": llm_provider,
                "llm_review": llm_review,
                "llm_review_scope": llm_review_scope,
                "validate": validate,
            }
        )
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--llm-provider",
            "gemini",
            "--model",
            "gemini-test",
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert observed == {
        "use_llm": True,
        "model": "gemini-test",
        "llm_provider": "gemini",
        "llm_review": False,
        "llm_review_scope": "all",
        "validate": False,
    }


def test_cli_translate_forwards_validation_tier_and_daemon_config(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py.toml").write_text("validation_use_mypy_daemon = true\n")
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update(kwargs)
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--validation-tier",
            "syntax",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert observed["validation_tier"] == "syntax"
    assert observed["validation_use_mypy_daemon"] is True


def test_cli_translate_forwards_openai_provider_and_base_url(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update(
            {
                "model": model,
                "llm_provider": llm_provider,
                "llm_base_url": cfg.llm_base_url,
            }
        )
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--llm-provider",
            "openai-compatible",
            "--llm-base-url",
            "https://provider.example/v1",
            "--model",
            "provider-model-id",
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert observed == {
        "model": "provider-model-id",
        "llm_provider": "openai",
        "llm_base_url": "https://provider.example/v1",
    }


def test_cli_translate_forwards_llm_review_options_and_emits_json(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update(
            {
                "llm_review": llm_review,
                "llm_review_scope": llm_review_scope,
            }
        )
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
            llm_review_ran=True,
            llm_review_findings=[
                LlmReviewFinding(
                    severity="warning",
                    category="semantics",
                    source_line=1,
                    output_line=2,
                    message="Verify behavior.",
                    recommendation="Compare with Java tests.",
                )
            ],
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--llm-review",
            "--llm-review-scope",
            "low-confidence",
            "--no-validate",
            "--dry-run",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert observed == {
        "llm_review": True,
        "llm_review_scope": "low-confidence",
    }
    assert payload["llm_review_ran"] is True
    assert payload["llm_review_findings"][0]["message"] == "Verify behavior."
    assert payload["llm_review_error"] is None


def test_cli_translate_writes_review_report(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    review_report = tmp_path / "review.json"

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
            llm_review_ran=True,
            llm_review_findings=[
                LlmReviewFinding(
                    severity="info",
                    category="framework",
                    source_line=None,
                    output_line=1,
                    message="Review framework boundary.",
                )
            ],
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--llm-review",
            "--review-report",
            str(review_report),
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(review_report.read_text())
    assert payload["files"][0]["llm_review_ran"] is True
    assert payload["files"][0]["llm_review_findings"][0]["category"] == "framework"


def test_cli_translate_uses_configured_llm_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py.toml").write_text(
        """
llm_provider = "gemini"
model = "gemini-3.5-flash"
""",
    )
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update({"model": model, "llm_provider": llm_provider})
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-validate", "--dry-run"],
    )

    assert result.exit_code == 0
    assert observed == {
        "model": "gemini-3.5-flash",
        "llm_provider": "gemini",
    }


def test_cli_translate_uses_configured_openai_base_url(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py.toml").write_text(
        """
llm_provider = "openai"
llm_base_url = "https://provider.example/v1"
model = "provider-model-id"
""",
    )
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update(
            {
                "model": model,
                "llm_provider": llm_provider,
                "llm_base_url": cfg.llm_base_url,
            }
        )
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-validate", "--dry-run"],
    )

    assert result.exit_code == 0
    assert observed == {
        "model": "provider-model-id",
        "llm_provider": "openai",
        "llm_base_url": "https://provider.example/v1",
    }


def test_cli_translate_llm_flags_override_config_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py.toml").write_text(
        """
llm_provider = "gemini"
model = "gemini-3.5-flash"
""",
    )
    observed: dict[str, object] = {}

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed.update({"model": model, "llm_provider": llm_provider})
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--llm-provider",
            "anthropic",
            "--model",
            "claude-test",
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert observed == {
        "model": "claude-test",
        "llm_provider": "anthropic",
    }


def test_cli_translate_rejects_unknown_llm_provider(tmp_path: Path) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--llm-provider", "unknown", "--dry-run"],
    )

    assert result.exit_code != 0
    assert "unsupported LLM provider" in result.output


def test_cli_translate_missing_source_exits_without_traceback(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(tmp_path / "Missing.java"),
            "--no-llm",
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 1
    assert "source path not found" in result.output
    assert "Traceback" not in result.output


def test_cli_translate_writes_wiring_metadata_sidecar(tmp_path: Path) -> None:
    source = tmp_path / "Orders.java"
    output = tmp_path / "Orders.py"
    config = tmp_path / "j2py_config.py"
    source.write_text(
        """
        @interface MappedController {}

        @MappedController
        public class Orders {
        }
        """,
    )
    config.write_text(
        "\n".join(
            [
                "from tests.fixtures.framework.reference_plugin import (",
                "    ReferenceFrameworkPlugin as _ReferenceFrameworkPlugin,",
                ")",
                "framework_plugins = [_ReferenceFrameworkPlugin()]",
                "emit_wiring_metadata = True",
            ],
        ),
    )
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--output",
            str(output),
            "--config",
            str(config),
            "--no-llm",
            "--no-validate",
        ],
    )

    assert result.exit_code == 0
    assert output.exists()
    sidecar = output.with_suffix(".wiring.json")
    assert sidecar.exists()
    payload = json.loads(sidecar.read_text())
    assert payload["schema_version"] == 1
    assert payload["source"] == str(source)
    assert payload["output"] == str(output)
    assert payload["elements"][0]["metadata"] == {"controller": "Orders"}


def test_cli_translate_removes_stale_wiring_metadata_sidecar(tmp_path: Path) -> None:
    source = tmp_path / "Orders.java"
    output = tmp_path / "Orders.py"
    config = tmp_path / "j2py_config.py"
    source.write_text(
        """
        @interface MappedController {}

        @MappedController
        public class Orders {
        }
        """,
    )
    config.write_text(
        "\n".join(
            [
                "from tests.fixtures.framework.reference_plugin import (",
                "    ReferenceFrameworkPlugin as _ReferenceFrameworkPlugin,",
                ")",
                "framework_plugins = [_ReferenceFrameworkPlugin()]",
                "emit_wiring_metadata = True",
            ],
        ),
    )
    runner = CliRunner()
    args = [
        "translate",
        str(source),
        "--output",
        str(output),
        "--config",
        str(config),
        "--no-llm",
        "--no-validate",
    ]

    first = runner.invoke(app, args)
    sidecar = output.with_suffix(".wiring.json")
    assert first.exit_code == 0
    assert sidecar.exists()

    source.write_text(
        """
        public class Orders {
        }
        """,
    )
    second = runner.invoke(app, args)

    assert second.exit_code == 0
    assert not sidecar.exists()


def test_cli_analyze_prints_record_and_nested_inventory() -> None:
    runner = CliRunner()
    target = FIXTURES / "java" / "targets" / "NestedTypes.java"

    result = runner.invoke(app, ["analyze", str(target)])

    assert result.exit_code == 0
    assert "Entry (record)" in result.output
    assert "2 fields" in result.output


def test_cli_analyze_prints_deeply_nested_inventory(tmp_path: Path) -> None:
    source = tmp_path / "Deep.java"
    source.write_text(
        """
        public class Outer {
            public static class Middle {
                public static class Inner {}
            }
        }
        """,
    )
    runner = CliRunner()

    result = runner.invoke(app, ["analyze", str(source)])

    assert result.exit_code == 0
    assert "Outer (class)" in result.output
    assert "Middle (class)" in result.output
    assert "Inner (class)" in result.output


def test_cli_analyze_prints_class_inventory() -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["analyze", str(FIXTURES / "java" / "HelloWorld.java")])

    assert result.exit_code == 0
    assert "HelloWorld" in result.output
    assert "5 methods" in result.output
    assert "2 fields" in result.output
    assert "Translation order:" in result.output


def test_cli_analyze_prints_dependency_graph_for_directory(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Child.java").write_text(
        """
        package com.example;
        import com.example.Base;
        public class Child extends Base {}
        """,
    )
    (source / "Base.java").write_text("package com.example; public class Base {}")
    runner = CliRunner()

    result = runner.invoke(app, ["analyze", str(source)])

    assert result.exit_code == 0
    assert "Dependency graph" in result.output
    assert "Child.java → Base.java" in result.output
    assert "Translation order:" in result.output
    assert "1. Base.java" in result.output
    assert "2. Child.java" in result.output


def test_cli_analyze_missing_source_exits_without_traceback(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["analyze", str(tmp_path / "Missing.java")])

    assert result.exit_code == 1
    assert "source path not found" in result.output
    assert "Traceback" not in result.output


def test_cli_translate_directory_reports_dependency_order(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Child.java").write_text(
        """
        package com.example;
        import com.example.Base;
        public class Child extends Base {}
        """,
    )
    (source / "Base.java").write_text("package com.example; public class Base {}")
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--dry-run"],
    )

    assert result.exit_code == 0
    assert "Translation order:" in result.output
    assert "1. Base.java" in result.output
    assert "2. Child.java" in result.output


def test_cli_translate_directory_uses_configured_llm_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Sample.java").write_text("public class Sample {}")
    (source / "j2py.toml").write_text(
        """
llm_provider = "gemini"
model = "gemini-3.5-flash"
""",
    )
    output = tmp_path / "out"
    observed: dict[str, object] = {}

    def fake_translate_directory(
        source_root: Path,
        output_root: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        workers: int | None = None,
        llm_concurrency: int | None = None,
        incremental: bool = False,
        **kwargs: object,
    ) -> pipeline.DirectoryTranslationResult:
        observed.update({"model": model, "llm_provider": llm_provider})
        result = pipeline.TranslationResult(
            source_path=source_root / "Sample.java",
            python_source="class Sample:\n    pass\n",
            output_path=output_root / "Sample.py",
        )
        return pipeline.DirectoryTranslationResult(
            source_root=source_root,
            output_root=output_root,
            files=[result],
            order=[source_root / "Sample.java"],
            warnings=[],
        )

    monkeypatch.setattr(pipeline, "translate_directory", fake_translate_directory)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--output",
            str(output),
            "--no-validate",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert observed == {
        "model": "gemini-3.5-flash",
        "llm_provider": "gemini",
    }


def test_cli_translate_exits_nonzero_on_validation_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    output = tmp_path / "Sample.py"

    def fake_validate(
        source_text: str, path: Path | None = None, **kwargs: object
    ) -> ValidationResult:
        return ValidationResult(
            path=path or Path("<string>"),
            syntax_ok=True,
            mypy_ok=True,
            ruff_ok=False,
            ruff_errors=["ruff failed"],
        )

    monkeypatch.setattr(pipeline, "validate_source", fake_validate)
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--output", str(output)],
    )

    assert result.exit_code == 1
    assert "Validation issues:" in result.output
    assert "ruff failed" in result.output


def test_cli_translate_exits_nonzero_on_structural_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
            used_llm=True,
            structural_verification=StructuralVerificationResult(
                errors=["Missing method in class Sample: run"],
            ),
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(app, ["translate", str(source), "--no-validate", "--dry-run"])

    assert result.exit_code == 1
    assert "Structural verification issues:" in result.output
    assert "Missing method in class Sample: run" in result.output

    result = runner.invoke(app, ["translate", str(source), "--no-validate", "--dry-run", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["structural_verification"]["errors"] == [
        "Missing method in class Sample: run"
    ]


def test_cli_translate_directory_exits_nonzero_on_structural_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Sample.java").write_text("public class Sample {}")
    output = tmp_path / "out"

    def fake_translate_directory(
        source_root: Path,
        output_root: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        llm_review: bool,
        llm_review_scope: str,
        validate: bool,
        workers: int | None = None,
        llm_concurrency: int | None = None,
        incremental: bool = False,
        **kwargs: object,
    ) -> pipeline.DirectoryTranslationResult:
        result = pipeline.TranslationResult(
            source_path=source_root / "Sample.java",
            python_source="class Sample:\n    pass\n",
            used_llm=True,
            output_path=output_root / "Sample.py",
            structural_verification=StructuralVerificationResult(
                errors=["Missing method in class Sample: run"],
            ),
        )
        return pipeline.DirectoryTranslationResult(
            source_root=source_root,
            output_root=output_root,
            files=[result],
            order=[source_root / "Sample.java"],
            warnings=[],
        )

    monkeypatch.setattr(pipeline, "translate_directory", fake_translate_directory)
    runner = CliRunner()

    result = runner.invoke(app, ["translate", str(source), "--output", str(output)])

    assert result.exit_code == 1
    assert "Translation verification failures:" in result.output
    assert "Structural verification issues:" in result.output
    assert "Missing method in class Sample: run" in result.output

    result = runner.invoke(app, ["translate", str(source), "--output", str(output), "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["files"][0]["structural_verification"]["errors"] == [
        "Missing method in class Sample: run"
    ]


def test_cli_translate_emits_vendored_dispatch_runtime(tmp_path: Path) -> None:
    """Files using @overloaded dispatch get j2py_runtime.py written next to them."""
    source = tmp_path / "Over.java"
    source.write_text(
        """
        class Foo {}
        class Bar {}

        public class Over {
            public int get(Foo value) { return 1; }
            public int get(Bar value) { return 2; }
        }
        """,
    )
    output = tmp_path / "Over.py"
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--output", str(output)],
    )

    assert result.exit_code == 0
    assert "from j2py_runtime import overloaded" in output.read_text()
    runtime = tmp_path / "j2py_runtime.py"
    assert runtime.exists()
    assert "class overloaded" in runtime.read_text()


def test_cli_translate_emits_vendored_integer_division_runtime(tmp_path: Path) -> None:
    """Files using truncating integer division get j2py_runtime.py written next to them."""
    source = tmp_path / "Div.java"
    source.write_text(
        """
        public class Div {
            public int run() {
                int value = -20;
                value /= 6;
                return value;
            }
        }
        """,
    )
    output = tmp_path / "Div.py"
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--output", str(output)],
    )

    assert result.exit_code == 0
    assert "from j2py_runtime import _j2py_idiv" in output.read_text()
    runtime = tmp_path / "j2py_runtime.py"
    assert runtime.exists()
    assert "def _j2py_idiv" in runtime.read_text()


def test_cli_translate_reports_parse_errors(tmp_path: Path) -> None:
    source = tmp_path / "Broken.java"
    source.write_text("public class Broken { void foo( { }")
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--dry-run"],
    )

    assert result.exit_code == 0
    assert "parse_ok=False" in result.output
    assert "Java parse errors detected" in result.output


def test_cli_translate_skips_runtime_module_when_dispatch_unused(tmp_path: Path) -> None:
    source = tmp_path / "Plain.java"
    source.write_text("public class Plain {}")
    output = tmp_path / "Plain.py"
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--output", str(output)],
    )

    assert result.exit_code == 0
    assert not (tmp_path / "j2py_runtime.py").exists()


def test_cli_translate_writes_self_contained_review_report(tmp_path: Path) -> None:
    source = tmp_path / "Sample.java"
    source.write_text(
        """
        public class Sample {
            public String greet() { return "hello"; }
        }
        """,
    )
    output = tmp_path / "Sample.py"
    report = tmp_path / "report.html"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--no-validate",
            "--output",
            str(output),
            "--report",
            str(report),
        ],
    )

    assert result.exit_code == 0
    html = report.read_text()
    assert "Sample.java" in html
    assert "Java" in html
    assert "Python" in html
    assert 'data-provenance="rule"' in html
    assert "No unresolved rule-layer diagnostics." in html
    assert "https://" not in html
    assert "<script" not in html


def test_cli_translate_writes_dashboard_and_state(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Sample.java").write_text(
        """
        package com.example;
        public class Sample {
            public String greet() { return "hello"; }
        }
        """,
    )
    output = tmp_path / "out"
    dashboard = tmp_path / "dashboard.html"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--no-validate",
            "--output",
            str(output),
            "--dashboard",
            str(dashboard),
        ],
    )

    assert result.exit_code == 0
    assert (output / ".j2py-state.json").exists()
    html = dashboard.read_text()
    assert "Confidence Heatmap" in html
    assert "Sample.java" in html
    assert "https://" not in html


def test_cli_translate_json_output_is_machine_readable(tmp_path: Path) -> None:
    source = tmp_path / "Sample.java"
    source.write_text("public class Sample {}")
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--no-validate",
            "--dry-run",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["confidence"] == 1.0
    assert payload["todos"] == []
    assert "Translating" not in result.output


def test_cli_translate_surfaces_clamped_confidence_consistently(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    # The integer helper flags the Java to Python exception mapping.
    (source / "Division.java").write_text(
        """
        package com.example;
        public class Division {
            public int half(int value) {
                return value / 2;
            }
        }
        """,
    )
    output = tmp_path / "out"
    dashboard = tmp_path / "dashboard.html"
    report = tmp_path / "report.html"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--no-validate",
            "--output",
            str(output),
            "--dashboard",
            str(dashboard),
            "--report",
            str(report),
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.output)
    translated = payload["files"][0]
    assert translated["confidence"] == pipeline.SEMANTIC_WARNING_CONFIDENCE_CAP
    assert translated["semantic_warnings"]

    expected_percent = f"{pipeline.SEMANTIC_WARNING_CONFIDENCE_CAP:.0%}"
    state = json.loads((output / ".j2py-state.json").read_text())
    assert state["files"]["Division.java"]["confidence"] == pipeline.SEMANTIC_WARNING_CONFIDENCE_CAP
    assert f'"confidence": {pipeline.SEMANTIC_WARNING_CONFIDENCE_CAP}' in dashboard.read_text()
    assert expected_percent in report.read_text()


def test_cli_translate_json_clamps_confidence_for_validation_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Broken.java"
    source.write_text("public class Broken {}")

    def fake_validate_source(
        source_text: str, path: Path | None = None, **kwargs: object
    ) -> ValidationResult:
        return ValidationResult(
            path=path or Path("<string>"),
            syntax_ok=True,
            ruff_ok=False,
            mypy_ok=True,
            ruff_errors=["Broken.py:1:1: simulated ruff failure"],
        )

    monkeypatch.setattr(pipeline, "validate_source", fake_validate_source)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--dry-run",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["confidence"] == pipeline.REVIEW_REQUIRED_CONFIDENCE_CAP
    assert payload["validation"]["ok"] is False
    assert payload["validation"]["errors"] == ["Broken.py:1:1: simulated ruff failure"]


def test_cli_translate_directory_json_preserves_incremental_validation_failure(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Broken.java").write_text("public class Broken {}")
    output = tmp_path / "out"
    failure = ValidationResult(
        path=output / "Broken.py",
        syntax_ok=True,
        ruff_ok=False,
        mypy_ok=True,
        ruff_errors=["Broken.py:1:1: simulated ruff failure"],
    )

    def fake_validate_directory(
        files: dict[Path, str], **kwargs: object
    ) -> dict[Path, ValidationResult]:
        return {path: failure for path in files}

    monkeypatch.setattr(pipeline, "validate_directory", fake_validate_directory)
    runner = CliRunner()
    args = ["translate", str(source), "--output", str(output), "--no-llm", "--incremental"]

    for skipped in (False, True):
        result = runner.invoke(app, [*args, "--json"])
        assert result.exit_code == 1
        translated = json.loads(result.stdout)["files"][0]
        assert translated["skipped"] is skipped
        assert translated["validation"]["ok"] is False
        assert translated["validation"]["errors"] == failure.ruff_errors


def test_cli_translate_incremental_reports_skipped_files(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Sample.java").write_text("package com.example; public class Sample {}")
    output = tmp_path / "out"
    runner = CliRunner()

    first = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--output", str(output)],
    )
    assert first.exit_code == 0

    second = runner.invoke(
        app,
        [
            "translate",
            str(source),
            "--no-llm",
            "--no-validate",
            "--output",
            str(output),
            "--incremental",
        ],
    )

    assert second.exit_code == 0
    assert "1 files skipped, 0 re-translated" in second.output


def test_cli_dashboard_regenerates_from_state(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Sample.java").write_text("package com.example; public class Sample {}")
    output = tmp_path / "out"
    runner = CliRunner()

    translated = runner.invoke(
        app,
        ["translate", str(source), "--no-llm", "--no-validate", "--output", str(output)],
    )
    assert translated.exit_code == 0

    dashboard = tmp_path / "regenerated.html"
    result = runner.invoke(app, ["dashboard", str(output), "--output", str(dashboard)])

    assert result.exit_code == 0
    assert "Sample.java" in dashboard.read_text()


def test_cli_dashboard_missing_output_root_exits_without_traceback(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["dashboard", str(tmp_path / "missing")])

    assert result.exit_code == 1
    assert "output directory not found" in result.output
    assert "Traceback" not in result.output


def test_cli_dashboard_rejects_non_directory_output_root(tmp_path: Path) -> None:
    output_root = tmp_path / "state-file"
    output_root.write_text("{}")
    runner = CliRunner()

    result = runner.invoke(app, ["dashboard", str(output_root)])

    assert result.exit_code == 1
    assert "output path is not a directory" in result.output
    assert "Traceback" not in result.output


def test_cli_dashboard_missing_state_file_exits_without_traceback(tmp_path: Path) -> None:
    output_root = tmp_path / "out"
    output_root.mkdir()
    runner = CliRunner()

    result = runner.invoke(app, ["dashboard", str(output_root)])

    assert result.exit_code == 1
    assert "state file not found" in result.output
    assert "Traceback" not in result.output


def test_cli_dashboard_rejects_state_directory(tmp_path: Path) -> None:
    output_root = tmp_path / "out"
    output_root.mkdir()
    (output_root / ".j2py-state.json").mkdir()
    runner = CliRunner()

    result = runner.invoke(app, ["dashboard", str(output_root)])

    assert result.exit_code == 1
    assert "state file not found or is not a file" in result.output
    assert "Traceback" not in result.output


def test_cli_doctor_writes_json_and_html_assessment(tmp_path: Path) -> None:
    source = tmp_path / "src"
    java_root = source / "src" / "main" / "java"
    java_root.mkdir(parents=True)
    (source / "pom.xml").write_text(
        "<project><properties><maven.compiler.release>17</maven.compiler.release></properties></project>"
    )
    (java_root / "Sample.java").write_text("package com.example; public class Sample {}")
    json_path = tmp_path / "assessment.json"
    html_path = tmp_path / "assessment.html"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "assess",
            str(source),
            "--json",
            str(json_path),
            "--html",
            str(html_path),
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(json_path.read_text())
    assert payload["schema_version"] == 2
    assert payload["summary"]["files"] == 1
    assert payload["files"][0]["classes"][0]["name"] == "Sample"
    assert payload["project_structure"]["build_systems"] == ["maven"]
    assert payload["files"][0]["migration_readiness"]["bucket"] == "ready_to_translate"
    assert "Doctor assessment" in result.output
    assert "translate=1" in result.output
    assert "build=maven" in result.output
    html = html_path.read_text()
    assert "j2py doctor assessment" in html
    assert "Project Structure" in html


def test_cli_doctor_writes_config_suggestions(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Controller.java").write_text(
        """
        import org.springframework.web.bind.annotation.RestController;
        import com.external.PaymentClient;

        @RestController
        public class Controller {
            private PaymentClient client;
        }
        """,
    )
    suggestions_path = tmp_path / "j2py.suggested.yaml"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "assess",
            str(source),
            "--config-suggestions",
            str(suggestions_path),
        ],
    )

    assert result.exit_code == 0
    suggestions = suggestions_path.read_text()
    assert "config_suggestions:" in suggestions
    assert 'java_import: "com.external.PaymentClient"' in suggestions
    assert "Config suggestions" in result.output


def test_cli_doctor_gate_passes_ready_project(tmp_path: Path) -> None:
    source = tmp_path / "Ready.java"
    source.write_text("public class Ready {}")
    json_path = tmp_path / "gate.json"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "gate",
            str(source),
            "--profile",
            "one-zero",
            "--json",
            str(json_path),
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(json_path.read_text())
    assert payload["schema_version"] == DOCTOR_GATE_SCHEMA_VERSION
    assert payload["profile"] == "one-zero"
    assert payload["passed"] is True
    assert payload["failures"] == []
    assert "Doctor gate passed: profile=one-zero" in result.output


def test_cli_doctor_gate_fails_with_threshold_details(tmp_path: Path) -> None:
    source = tmp_path / "Risky.java"
    source.write_text(
        """
        public class Risky {
            public int half(int value) {
                return value / 2;
            }
        }
        """,
    )
    json_path = tmp_path / "gate.json"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "gate",
            str(source),
            "--profile",
            "strict",
            "--json",
            str(json_path),
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(json_path.read_text())
    failures = {item["check"]: item for item in payload["failures"]}
    assert payload["passed"] is False
    assert failures["semantic_warnings"]["actual"] >= 1
    assert failures["manual_port_files"]["actual"] == 1
    assert "Doctor gate failed: profile=strict" in result.output
    assert "semantic_warnings" in result.output
    assert "Traceback" not in result.output


def test_cli_doctor_gate_min_file_coverage_override_defaults_to_zero_allowed(
    tmp_path: Path,
) -> None:
    source = tmp_path / "Broken.java"
    source.write_text("public class Broken { public void broken( }")
    json_path = tmp_path / "gate.json"
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "gate",
            str(source),
            "--profile",
            "advisory",
            "--min-file-coverage",
            "1.0",
            "--json",
            str(json_path),
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(json_path.read_text())
    failures = {item["check"]: item for item in payload["failures"]}
    assert failures["files_below_coverage"]["actual"] == 1
    assert failures["files_below_coverage"]["threshold"] == 0
    assert failures["files_below_coverage"]["affected"][0]["path"] == "Broken.java"


def test_cli_doctor_gate_reports_sample_caveat(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "A.java").write_text("public class A {}")
    (source / "B.java").write_text("public class B {}")
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "gate",
            str(source),
            "--profile",
            "advisory",
            "--sample-limit",
            "1",
        ],
    )

    assert result.exit_code == 0
    assert "Doctor gate passed: profile=advisory" in result.output
    assert "sampled" in result.output


def test_cli_doctor_gate_rejects_unknown_profile(tmp_path: Path) -> None:
    source = tmp_path / "Ready.java"
    source.write_text("public class Ready {}")
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["doctor", "gate", str(source), "--profile", "unknown"],
    )

    assert result.exit_code == 2
    assert "unsupported doctor gate profile" in result.output
    assert "Traceback" not in result.output


def test_cli_doctor_advise_marks_markdown_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assessment = tmp_path / "assessment.json"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "src",
                "summary": {"files": 1},
                "files": [],
            },
        )
    )

    observed: dict[str, object] = {}

    def fake_advice_with_doctor_assessment(
        *,
        evidence: str,
        evidence_fingerprint: str,
        output_format: str,
        model: str | None,
        provider: str,
        base_url: str | None,
        use_cache: bool,
        max_evidence_items: int,
    ) -> str:
        observed["evidence_len"] = len(evidence)
        observed["evidence_fingerprint"] = evidence_fingerprint
        observed["output_format"] = output_format
        observed["provider"] = provider
        observed["model"] = model
        observed["use_cache"] = use_cache
        observed["max_evidence_items"] = max_evidence_items
        observed["base_url"] = base_url
        return "## Migration plan\n- Start with low-risk files."

    monkeypatch.setattr(
        "j2py.llm.client.advise_with_doctor_assessment",
        fake_advice_with_doctor_assessment,
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--provider",
            "anthropic",
            "--model",
            "claude-test",
            "--max-evidence-items",
            "5",
        ],
    )

    assert result.exit_code == 0
    assert "Start with low-risk files." in result.output
    assert observed["provider"] == "anthropic"
    assert observed["model"] == "claude-test"
    assert observed["output_format"] == "markdown"
    assert observed["max_evidence_items"] == 5
    assert observed["use_cache"] is True


def test_cli_doctor_advise_supports_json_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assessment = tmp_path / "assessment.json"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "src",
                "summary": {"files": 1},
                "files": [],
            },
        )
    )
    output = tmp_path / "advice.json"

    monkeypatch.setattr(
        "j2py.llm.client.advise_with_doctor_assessment",
        lambda **_: "## Migration plan\n- Start with the highest-priority files.",
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--provider",
            "anthropic",
            "--model",
            "claude-test",
            "--output-format",
            "json",
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0
    assert "Doctor advice JSON:" in result.output
    payload = json.loads(output.read_text())
    assert payload["provider"] == "anthropic"
    assert payload["model"] == "claude-test"
    assert payload["output_format"] == "json"
    assert payload["advice_markdown"].startswith("## Migration plan")


def test_cli_doctor_advise_outputs_to_nested_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assessment = tmp_path / "assessment.json"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "src",
                "summary": {"files": 1},
                "files": [],
            },
        )
    )
    output = tmp_path / "out" / "nested" / "advice.json"

    monkeypatch.setattr(
        "j2py.llm.client.advise_with_doctor_assessment",
        lambda **_: "## Migration plan\n- Start with the highest-priority files.",
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--provider",
            "anthropic",
            "--model",
            "claude-test",
            "--output-format",
            "json",
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0
    assert output.is_file()
    payload = json.loads(output.read_text())
    assert payload["provider"] == "anthropic"


def test_cli_doctor_advise_handles_retry_error_without_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    assessment = tmp_path / "assessment.json"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "src",
                "summary": {"files": 1},
                "files": [],
            },
        )
    )

    attempt = Mock()
    attempt.exception.return_value = RuntimeError("temporary failure")
    monkeypatch.setattr(
        "j2py.llm.client.advise_with_doctor_assessment",
        lambda **_: (_ for _ in ()).throw(RetryError(attempt)),
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--provider",
            "anthropic",
            "--model",
            "claude-test",
        ],
    )

    assert result.exit_code == 1
    assert "Error: RetryError" in result.output
    assert "Traceback" not in result.output


def test_cli_doctor_advise_halts_on_none_assessment_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assessment = tmp_path / "assessment.json"
    assessment.write_text("{}")

    monkeypatch.setattr("j2py.cli.doctor._load_assessment", lambda *args, **kwargs: (None, 0))

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--provider",
            "anthropic",
            "--model",
            "claude-test",
        ],
    )

    assert result.exit_code == 1
    assert "Traceback" not in result.output


def test_cli_doctor_advise_openai_compatible_endpoint_requires_explicit_model(
    tmp_path: Path,
) -> None:
    assessment = tmp_path / "assessment.json"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "src",
                "summary": {"files": 1},
                "files": [],
            },
        )
    )

    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--provider",
            "openai",
            "--llm-base-url",
            "https://provider.example/v1",
        ],
    )

    assert result.exit_code == 2
    assert "requires an explicit --model" in result.output


def test_cli_doctor_advise_rejects_invalid_output_format(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assessment = tmp_path / "assessment.json"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "src",
                "summary": {"files": 1},
                "files": [],
            },
        )
    )
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "doctor",
            "advise",
            str(assessment),
            "--output-format",
            "yaml",
        ],
    )

    assert result.exit_code == 2
    assert "unsupported output format" in result.output


def test_cli_doctor_diff_compares_assessments(tmp_path: Path) -> None:
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    diff_json = tmp_path / "diff.json"
    before.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "before-src",
                "summary": {
                    "files": 1,
                    "classes": 1,
                    "average_rule_coverage": 0.5,
                    "unresolved_imports": 1,
                    "average_risk_score": 30.0,
                    "max_risk_score": 30.0,
                    "min_risk_score": 30.0,
                    "readiness_distribution": [
                        {"bucket": "ready", "files": 0},
                        {"bucket": "requires_manual_fixes", "files": 1},
                        {"bucket": "not_ready", "files": 0},
                    ],
                },
                "unresolved_imports": [
                    {
                        "import": "com.external.PaymentClient",
                        "category": "external-import",
                        "reason": "missing",
                    }
                ],
                "files": [
                    {
                        "path": "Controller.java",
                        "parse_ok": True,
                        "risk_score": 30.0,
                        "risk_band": "medium",
                        "readiness_bucket": "requires_manual_fixes",
                        "risk_reasons": [
                            {"reason": "unresolved_imports", "count": 1, "weight": 1.0},
                        ],
                        "unresolved_imports": [{"import": "com.external.PaymentClient"}],
                        "translation": {
                            "rule_coverage": 0.5,
                            "semantic_warnings": [],
                            "unhandled": [],
                        },
                    }
                ],
            }
        )
    )
    after.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "after-src",
                "summary": {
                    "files": 1,
                    "classes": 1,
                    "average_rule_coverage": 0.75,
                    "unresolved_imports": 0,
                    "average_risk_score": 13.75,
                    "max_risk_score": 13.75,
                    "min_risk_score": 13.75,
                    "readiness_distribution": [
                        {"bucket": "ready", "files": 1},
                        {"bucket": "requires_manual_fixes", "files": 0},
                        {"bucket": "not_ready", "files": 0},
                    ],
                },
                "unresolved_imports": [],
                "files": [
                    {
                        "path": "Controller.java",
                        "parse_ok": True,
                        "risk_score": 13.75,
                        "risk_band": "low",
                        "readiness_bucket": "ready",
                        "risk_reasons": [],
                        "unresolved_imports": [],
                        "translation": {
                            "rule_coverage": 0.75,
                            "semantic_warnings": [],
                            "unhandled": [],
                        },
                    }
                ],
            }
        )
    )
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["doctor", "diff", str(before), str(after), "--json", str(diff_json)],
    )

    assert result.exit_code == 0
    assert "Unresolved imports: 1 removed, 0 added" in result.output
    payload = json.loads(diff_json.read_text())
    assert payload["summary_delta"]["unresolved_imports"] == -1


def test_cli_doctor_diff_fail_on_regression_exits_nonzero(tmp_path: Path) -> None:
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    base_file = {
        "path": "Controller.java",
        "parse_ok": True,
        "risk_score": 0.0,
        "risk_band": "low",
        "readiness_bucket": "ready",
        "migration_readiness": {"bucket": "ready_to_translate"},
        "unresolved_imports": [],
        "translation": {
            "rule_coverage": 1.0,
            "semantic_warnings": [],
            "unhandled": [],
            "validation": {"ok": True, "errors": []},
        },
    }
    before.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "before-src",
                "summary": {
                    "files": 1,
                    "average_rule_coverage": 1.0,
                    "average_risk_score": 0.0,
                    "max_risk_score": 0.0,
                    "min_risk_score": 0.0,
                    "readiness_distribution": [{"bucket": "ready", "files": 1}],
                    "migration_readiness_distribution": [
                        {"bucket": "ready_to_translate", "files": 1}
                    ],
                },
                "files": [base_file],
            }
        )
    )
    regressed_file = {
        **base_file,
        "parse_ok": False,
        "risk_score": 90.0,
        "risk_band": "critical",
        "readiness_bucket": "not_ready",
        "migration_readiness": {"bucket": "parse_blocked"},
        "translation": {
            "rule_coverage": 0.0,
            "semantic_warnings": [],
            "unhandled": [],
            "validation": {"ok": False, "errors": ["syntax"]},
        },
    }
    after.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "after-src",
                "summary": {
                    "files": 1,
                    "average_rule_coverage": 0.0,
                    "average_risk_score": 90.0,
                    "max_risk_score": 90.0,
                    "min_risk_score": 90.0,
                    "readiness_distribution": [{"bucket": "not_ready", "files": 1}],
                    "migration_readiness_distribution": [{"bucket": "parse_blocked", "files": 1}],
                },
                "files": [regressed_file],
            }
        )
    )
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["doctor", "diff", str(before), str(after), "--fail-on-regression"],
    )

    assert result.exit_code == 1
    assert "Regression summary: fail" in result.output
    assert "Top regressed files:" in result.output


def test_cli_doctor_diff_rejects_wrong_schema_version(tmp_path: Path) -> None:
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    before.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION - 1,
                "source": "before-src",
                "files": [],
                "summary": {"files": 0},
            }
        )
    )
    after.write_text(
        json.dumps(
            {
                "schema_version": DOCTOR_SCHEMA_VERSION,
                "source": "after-src",
                "files": [],
                "summary": {"files": 0},
            }
        )
    )
    runner = CliRunner()

    result = runner.invoke(app, ["doctor", "diff", str(before), str(after)])

    assert result.exit_code == 1
    # The console can wrap a long temporary path in the middle of the message.
    assert "unsupported doctor" in " ".join(result.output.split())
    assert "Traceback" not in result.output


def test_cli_doctor_diff_without_operands_reports_usage() -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["doctor", "diff"])

    assert result.exit_code == 2
    assert "doctor diff [OPTIONS] BEFORE_JSON AFTER_JSON" in result.output
    assert "source path not found" not in result.output


def test_cli_doctor_reports_missing_source_without_traceback(tmp_path: Path) -> None:
    source = tmp_path / "missing"
    json_path = tmp_path / "assessment.json"
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["doctor", "assess", str(source), "--json", str(json_path)],
    )

    assert result.exit_code == 1
    assert "source path not found" in result.output
    assert "Traceback" not in result.output
    assert not json_path.exists()


def test_cli_sarif_writes_report_from_doctor_assessment(tmp_path: Path) -> None:
    assessment = tmp_path / "assessment.json"
    output = tmp_path / "j2py.sarif"
    assessment.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "source": "src",
                "summary": {
                    "files": 1,
                    "classes": 1,
                    "parse_failures": 0,
                    "graph_warnings": 0,
                    "semantic_warnings": 0,
                    "unhandled_diagnostics": 0,
                    "todo_lines": 0,
                    "unresolved_imports": 1,
                    "average_rule_coverage": 0.0,
                    "average_risk_score": 0.0,
                    "max_risk_score": 0.0,
                    "min_risk_score": 0.0,
                    "readiness_distribution": [
                        {"bucket": "ready", "files": 0},
                        {"bucket": "requires_manual_fixes", "files": 1},
                        {"bucket": "not_ready", "files": 0},
                    ],
                    "top_risk_files": [],
                },
                "files": [
                    {
                        "path": "Sample.java",
                        "parse_ok": True,
                        "parse_errors": [],
                        "unresolved_imports": [
                            {
                                "import": "com.external.PaymentClient",
                                "category": "external-import",
                                "reason": "not covered by defaults",
                            }
                        ],
                        "translation": {
                            "semantic_warnings": [],
                            "unhandled": [],
                            "todos": [],
                            "validation": None,
                        },
                    }
                ],
            }
        )
    )
    runner = CliRunner()

    result = runner.invoke(app, ["sarif", str(assessment), "--output", str(output)])

    assert result.exit_code == 0
    assert "SARIF:" in result.output
    payload = json.loads(output.read_text())
    assert payload["version"] == "2.1.0"
    assert payload["runs"][0]["results"][0]["ruleId"] == "j2py.dependency.external-import"


def test_cli_compare_existing_python_skips_translation_and_opens_diff(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    python.write_text("class Sample:\n    pass\n")
    calls: list[list[str]] = []

    def fake_popen(args: list[str]) -> None:
        calls.append(args)

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java)])

    assert result.exit_code == 0
    assert "Skipping translation" in result.output
    assert calls == [["code", "--diff", str(java), str(python)]]


def test_cli_compare_missing_python_translates_without_llm_and_opens_diff(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text(
        """
        public class Sample {
            public String greet() {
                return "hello";
            }
        }
        """,
    )
    calls: list[list[str]] = []

    def fake_popen(args: list[str]) -> None:
        calls.append(args)

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--no-validate"])

    assert result.exit_code == 0
    assert python.exists()
    assert "Translating" in result.output
    assert calls == [["code", "--diff", str(java), str(python)]]


def test_cli_compare_auto_discovery_ignores_python_config(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    (tmp_path / "j2py_config.py").write_text(
        "raise RuntimeError('auto-discovered Python config executed')\n",
    )
    observed_target_python: list[str] = []

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed_target_python.append(cfg.target_python)
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--no-open", "--no-validate"])

    assert result.exit_code == 0
    assert python.exists()
    assert observed_target_python == ["3.11"]


def test_cli_compare_no_open_prints_paths_without_opening_editor(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    python.write_text("class Sample:\n    pass\n")
    calls: list[list[str]] = []

    def fake_popen(args: list[str]) -> None:
        calls.append(args)

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--no-open"])

    assert result.exit_code == 0
    assert f"Java:   {java}" in result.output
    assert f"Python: {python}" in result.output
    assert calls == []


def test_cli_compare_editor_not_found_prints_manual_diff_command(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    python.write_text("class Sample:\n    pass\n")

    def fake_popen(args: list[str]) -> None:
        raise FileNotFoundError

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--editor", "missing-code"])

    assert result.exit_code == 0
    assert "not found" in result.output
    assert "--diff" in result.output


def test_cli_compare_missing_source_exits_without_traceback(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(tmp_path / "Missing.java"), "--no-open"])

    assert result.exit_code == 1
    assert "source file not found" in result.output
    assert "Traceback" not in result.output


def test_cli_compare_rejects_output_directory(tmp_path: Path) -> None:
    java = tmp_path / "Sample.java"
    java.write_text("public class Sample {}")
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--output", str(tmp_path), "--no-open"])

    assert result.exit_code == 1
    assert "Python output path is a directory" in result.output


def test_cli_compare_editor_launch_os_error_prints_manual_diff_command(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    python.write_text("class Sample:\n    pass\n")

    def fake_popen(args: list[str]) -> None:
        raise PermissionError("permission denied")

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--editor", "blocked-code"])

    assert result.exit_code == 0
    assert "could not be launched" in result.output
    assert "permission denied" in result.output
    assert "--diff" in result.output


def test_cli_compare_generic_editor_omits_vscode_diff_flag(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    python.write_text("class Sample:\n    pass\n")
    calls: list[list[str]] = []

    def fake_popen(args: list[str]) -> None:
        calls.append(args)

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--editor", "vimdiff"])

    assert result.exit_code == 0
    assert calls == [["vimdiff", str(java), str(python)]]


def test_cli_compare_editor_accepts_extra_flags(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")
    python.write_text("class Sample:\n    pass\n")
    calls: list[list[str]] = []

    def fake_popen(args: list[str]) -> None:
        calls.append(args)

    monkeypatch.setattr("j2py.cli.compare.subprocess.Popen", fake_popen)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--editor", "code --wait"])

    assert result.exit_code == 0
    assert calls == [["code", "--wait", "--diff", str(java), str(python)]]


def test_cli_compare_editor_preserves_windows_backslashes(monkeypatch) -> None:
    monkeypatch.setattr(cli_compare.sys, "platform", "win32")

    args = cli_compare._diff_args(
        Path("Sample.java"),
        Path("Sample.py"),
        r'"C:\Program Files\Code\bin\code.cmd" --wait',
    )

    assert args == [
        r"C:\Program Files\Code\bin\code.cmd",
        "--wait",
        "--diff",
        "Sample.java",
        "Sample.py",
    ]


def test_cli_watch_auto_discovery_ignores_python_config(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    output = tmp_path / "Sample.py"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py_config.py").write_text(
        "raise RuntimeError('auto-discovered Python config executed')\n",
    )
    observed_target_python: list[str] = []

    def fake_run_watch_translation(
        source: Path,
        output: Path,
        cfg,
        llm: bool,
        model: str | None,
        llm_provider: str,
        validate: bool,
        validation_tier: str,
    ) -> None:
        observed_target_python.append(cfg.target_python)

    def stop_after_first_poll(interval: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("j2py.cli.watch.run_watch_translation", fake_run_watch_translation)
    monkeypatch.setattr("j2py.cli.watch.time.sleep", stop_after_first_poll)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "watch",
            str(source),
            "--output",
            str(output),
            "--no-llm",
            "--no-validate",
            "--poll-interval",
            "0.1",
        ],
    )

    assert result.exit_code == 0
    assert observed_target_python == ["3.11"]


def test_cli_watch_missing_source_exits_without_traceback(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "watch",
            str(tmp_path / "Missing.java"),
            "--output",
            str(tmp_path / "Missing.py"),
            "--no-llm",
            "--no-validate",
        ],
    )

    assert result.exit_code == 1
    assert "source path not found" in result.output
    assert "Traceback" not in result.output


def test_cli_watch_uses_configured_llm_defaults(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    output = tmp_path / "Sample.py"
    source.write_text("public class Sample {}")
    (tmp_path / "j2py.toml").write_text(
        """
llm_provider = "gemini"
model = "gemini-3.5-flash"
""",
    )
    observed: list[tuple[str | None, str]] = []

    def fake_run_watch_translation(
        source: Path,
        output: Path,
        cfg,
        llm: bool,
        model: str | None,
        llm_provider: str,
        validate: bool,
        validation_tier: str,
    ) -> None:
        observed.append((model, llm_provider))

    def stop_after_first_poll(interval: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("j2py.cli.watch.run_watch_translation", fake_run_watch_translation)
    monkeypatch.setattr("j2py.cli.watch.time.sleep", stop_after_first_poll)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "watch",
            str(source),
            "--output",
            str(output),
            "--no-validate",
            "--poll-interval",
            "0.1",
        ],
    )

    assert result.exit_code == 0
    assert observed == [("gemini-3.5-flash", "gemini")]


def test_cli_watch_defaults_to_lint_validation_tier(
    tmp_path: Path,
    monkeypatch,
) -> None:
    source = tmp_path / "Sample.java"
    output = tmp_path / "Sample.py"
    source.write_text("public class Sample {}")
    observed: list[str] = []

    def fake_run_watch_translation(
        source: Path,
        output: Path,
        cfg,
        llm: bool,
        model: str | None,
        llm_provider: str,
        validate: bool,
        validation_tier: str,
    ) -> None:
        observed.append(validation_tier)

    def stop_after_first_poll(interval: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("j2py.cli.watch.run_watch_translation", fake_run_watch_translation)
    monkeypatch.setattr("j2py.cli.watch.time.sleep", stop_after_first_poll)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "watch",
            str(source),
            "--output",
            str(output),
            "--no-llm",
            "--poll-interval",
            "0.1",
        ],
    )

    assert result.exit_code == 0
    assert observed == ["lint"]


def test_cli_compare_uses_config_when_translating_missing_python(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    config = tmp_path / "j2py_config.py"
    java.write_text("public class Sample {}")
    config.write_text(
        "\n".join(
            [
                "type_map = {'String': 'Text'}",
                "llm_provider = 'gemini'",
                "model = 'gemini-3.5-flash'",
            ],
        ),
    )
    observed_string_types: list[str] = []
    observed_validate: list[bool] = []
    observed_llm: list[tuple[str | None, str]] = []

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        observed_string_types.append(cfg.type_map["String"])
        observed_validate.append(validate)
        observed_llm.append((model, llm_provider))
        return pipeline.TranslationResult(
            source_path=path,
            python_source="class Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["compare", str(java), "--config", str(config), "--no-open"],
    )

    assert result.exit_code == 0
    assert python.exists()
    assert observed_string_types == ["Text"]
    assert observed_validate == [True]
    assert observed_llm == [("gemini-3.5-flash", "gemini")]


def test_cli_compare_writes_wiring_metadata_sidecar_when_configured(
    tmp_path: Path,
) -> None:
    java = tmp_path / "Orders.java"
    python = tmp_path / "Orders.py"
    config = tmp_path / "j2py_config.py"
    java.write_text(
        """
        @interface MappedController {}

        @MappedController
        public class Orders {
        }
        """,
    )
    config.write_text(
        "\n".join(
            [
                "from tests.fixtures.framework.reference_plugin import (",
                "    ReferenceFrameworkPlugin as _ReferenceFrameworkPlugin,",
                ")",
                "framework_plugins = [_ReferenceFrameworkPlugin()]",
                "emit_wiring_metadata = True",
            ],
        ),
    )
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["compare", str(java), "--config", str(config), "--no-open", "--no-validate"],
    )

    assert result.exit_code == 0
    assert python.exists()
    sidecar = python.with_suffix(".wiring.json")
    assert sidecar.exists()
    payload = json.loads(sidecar.read_text())
    assert payload["source"] == str(java)
    assert payload["output"] == str(python)
    assert payload["elements"][0]["metadata"] == {"controller": "Orders"}


def test_cli_compare_emits_vendored_dispatch_runtime_for_generated_python(
    tmp_path: Path,
    monkeypatch,
) -> None:
    java = tmp_path / "Sample.java"
    python = tmp_path / "Sample.py"
    java.write_text("public class Sample {}")

    def fake_translate_file(
        path: Path,
        *,
        cfg,
        use_llm: bool,
        model: str | None,
        llm_provider: str,
        validate: bool,
        **kwargs: object,
    ) -> pipeline.TranslationResult:
        return pipeline.TranslationResult(
            source_path=path,
            python_source="from j2py_runtime import overloaded\n\nclass Sample:\n    pass\n",
        )

    monkeypatch.setattr(pipeline, "translate_file", fake_translate_file)
    runner = CliRunner()

    result = runner.invoke(app, ["compare", str(java), "--no-open"])

    assert result.exit_code == 0
    assert "from j2py_runtime import overloaded" in python.read_text()
    runtime = tmp_path / "j2py_runtime.py"
    assert runtime.exists()
    assert "class overloaded" in runtime.read_text()


@pytest.fixture
def runtime_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, list[str]]:
    """Generate the original caller and helper together, before an upgrade."""
    from j2py.translate import runtime

    source = tmp_path / "src"
    source.mkdir()
    java = source / "Probe.java"
    java.write_bytes((FIXTURES / "java" / java.name).read_bytes())
    output = tmp_path / "out"
    args = [str(source), "-o", str(output), "--no-llm", "--no-validate"]
    args.extend(["--validation-tier", "lint"])
    earlier = "# previous generator\n" + runtime.runtime_module_source()
    with monkeypatch.context() as previous:
        previous.setattr(runtime, "runtime_module_source", lambda: earlier)
        result = CliRunner().invoke(app, ["translate", *args])
        assert result.exit_code == 0, result.output
    assert (output / "j2py_runtime.py").read_bytes() == earlier.encode()
    return java, output, args


def _runtime_upgrade(args: list[str], mode: str, monkeypatch: pytest.MonkeyPatch):
    def stop_watch(_: float) -> None:
        raise KeyboardInterrupt

    if mode == "watch":
        monkeypatch.setattr("j2py.cli.watch.time.sleep", stop_watch)
        return CliRunner().invoke(app, ["watch", *args])
    options = ["--json"] if mode == "json" else []
    return CliRunner().invoke(app, ["translate", *args, "--incremental", *options])


def _output_tree(root: Path) -> dict[Path, bytes]:
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("mode", ["json", "watch"])
@pytest.mark.parametrize("edited", [False, True])
def test_incremental_runtime_same_version_rule_change(
    runtime_project, monkeypatch, mode: str, edited: bool
) -> None:
    from j2py.translate.runtime import runtime_module_source

    _, output, args = runtime_project
    caller = output / "Probe.py"
    if edited:
        caller.write_text(caller.read_text() + "# reviewed caller\n")
    before = _output_tree(output)
    # Two builds can have the same package version but different built-in rules.
    monkeypatch.setattr(pipeline, "_translator_fingerprint", lambda _root: "a" * 64)
    translated = Mock(wraps=pipeline._translate_parsed_file)
    monkeypatch.setattr(pipeline, "_translate_parsed_file", translated)
    preview = CliRunner().invoke(app, ["translate", *args, "--incremental", "--dry-run", "--json"])
    assert preview.exit_code == 0, preview.output
    assert _output_tree(output) == before
    if not edited:
        assert json.loads(preview.output)["translated"] == 1
        assert json.loads(preview.output)["skipped"] == 0

    translated.reset_mock()
    result = _runtime_upgrade(args, mode, monkeypatch)
    if edited:
        assert result.exit_code == 1, result.output
        assert "Probe.py" in result.output
        assert _output_tree(output) == before
        return
    assert result.exit_code == 0, result.output
    translated.assert_called_once()
    assert caller.read_text() == (FIXTURES / "python" / "Probe.py").read_text()
    assert (output / "j2py_runtime.py").read_text() == runtime_module_source()
    repeat = _runtime_upgrade(args, "json", monkeypatch)
    assert repeat.exit_code == 0, repeat.output
    assert json.loads(repeat.output)["skipped"] == 1


@pytest.mark.parametrize("mode", ["text", "json", "watch"])
def test_incremental_runtime_upgrade(runtime_project, monkeypatch, mode: str) -> None:
    from j2py.translate.runtime import runtime_module_source

    java, output, args = runtime_project
    helper = output / "j2py_runtime.py"
    state = output / ".j2py-state.json"
    original = _output_tree(output)
    java.write_text(java.read_text().replace("n + 1", "n + 2"))
    preview = CliRunner().invoke(app, ["translate", *args, "--incremental", "--dry-run", "--json"])
    assert preview.exit_code == 0
    assert _output_tree(output) == original

    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 0, result.output
    assert helper.read_bytes() == runtime_module_source().encode()
    assert json.loads(state.read_text())["runtime"] == {
        "output_path": helper.name,
        "output_sha256": hashlib.sha256(helper.read_bytes()).hexdigest(),
    }
    if mode == "json":
        assert json.loads(result.output)["translated"] == 1
    # Check the generated pair in a fresh interpreter that can only find the local helper.
    expected = (FIXTURES / "python" / "Probe.py").read_text().replace("n + 1", "n + 2")
    assert (output / "Probe.py").read_text() == expected
    run = subprocess.run(
        [
            sys.executable,
            "-B",
            "-S",
            "-c",
            "from Probe import Probe; print(Probe.bump(3), Probe.half(-5), Probe.length('😀'))",
        ],
        cwd=output,
        capture_output=True,
        text=True,
        check=True,
    )
    assert run.stdout.strip() == "5 -2 2"


@pytest.mark.parametrize("mode", ["text", "json", "watch"])
@pytest.mark.parametrize("edited", ["class", "helper", "both"])
def test_incremental_runtime_conflicts_protect_whole_batch(
    runtime_project, monkeypatch, mode: str, edited: str
) -> None:
    java, output, args = runtime_project
    java.write_text(java.read_text().replace("n + 1", "n + 2"))
    (java.parent / "Other.java").write_text("class Other {}")
    conflicts = []
    if edited in {"class", "both"}:
        (output / "Probe.py").write_text("# reviewed caller\n")
        conflicts.append("Probe.py")
    if edited in {"helper", "both"}:
        (output / "j2py_runtime.py").write_text("# reviewed helper\n")
        conflicts.append("j2py_runtime.py")

    before = _output_tree(output)
    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 1
    assert _output_tree(output) == before
    if mode == "json":
        assert json.loads(result.output)["conflicts"] == conflicts
    else:
        assert all(path in result.output for path in conflicts)
    assert "fresh output directory" in result.output
    assert "--overwrite-edits" in result.output


def test_incremental_runtime_warns_when_watch_and_translate_schedule_differ(
    runtime_project, monkeypatch
) -> None:
    _, output, args = runtime_project
    caller = output / "Probe.py"
    caller.write_text(caller.read_text() + "# reviewed caller\n")
    (output / "j2py_runtime.py").write_text("# reviewed helper\n")
    before = _output_tree(output)

    # Both default tiers affect the incremental fingerprint, even with --no-validate.
    defaults = args[: args.index("--validation-tier")]
    watch = _runtime_upgrade(defaults, "watch", monkeypatch)
    lint = _runtime_upgrade(args, "json", monkeypatch)
    full = _runtime_upgrade(defaults, "json", monkeypatch)
    assert watch.exit_code == lint.exit_code == full.exit_code == 1
    assert _output_tree(output) == before
    assert "j2py_runtime.py" in watch.output and "Probe.py" not in watch.output
    assert json.loads(lint.output)["conflicts"] == ["j2py_runtime.py"]
    assert json.loads(full.output)["conflicts"] == ["Probe.py", "j2py_runtime.py"]
    for warning in (watch.output, json.loads(full.output)["error"]):
        assert "without --overwrite-edits" in warning
        assert "--validation-tier" in warning
        assert "every file scheduled for regeneration" in warning


@pytest.mark.parametrize(
    "record",
    ["absent", "legacy", "wrong-version", "wrong-path", "bad-hash", "truncated", "invalid"],
)
def test_incremental_runtime_requires_trusted_record(
    runtime_project, monkeypatch, record: str
) -> None:
    _, output, args = runtime_project
    state = output / ".j2py-state.json"
    data = json.loads(state.read_text())
    if record == "absent":
        state.unlink()
    elif record == "truncated":
        state.write_text('{"files":')
    else:
        if record == "invalid":
            data["files"] = []
        elif record == "legacy":
            data.pop("runtime", None)
        elif record == "wrong-version":
            data["version"] = "0.4.0"
        elif record == "wrong-path":
            data["runtime"]["output_path"] = "other/j2py_runtime.py"
        else:
            data["runtime"]["output_sha256"] = 42
        state.write_text(json.dumps(data))
    before = _output_tree(output)
    result = _runtime_upgrade(args, "json", monkeypatch)
    assert result.exit_code == 1
    assert _output_tree(output) == before
    error = json.loads(result.output)
    assert "j2py_runtime.py" in error["conflicts"]
    assert "fresh output directory" in error["error"]
    assert "compare" in error["error"]


@pytest.mark.parametrize(
    ("mode", "field"),
    [
        ("json", "output_path"),
        ("watch", "output_path"),
        ("preview", "output_path"),
        ("json", "confidence"),
        ("json", "evidence"),
        ("json", "output_sha256"),
    ],
)
def test_incremental_runtime_invalid_state_entry_stops_before_any_write(
    runtime_project, monkeypatch, mode: str, field: str
) -> None:
    _, output, args = runtime_project
    state = output / ".j2py-state.json"
    data = json.loads(state.read_text())
    data["files"]["Probe.java"][field] = ["Probe.py"]
    state.write_text(json.dumps(data))
    before = _output_tree(output)
    if mode == "preview":
        args = [*args, "--dry-run", "--review-report", str(output / "review.json")]
        mode = "json"
    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 1
    assert _output_tree(output) == before
    if mode == "json":
        assert state.name in json.loads(result.output)["conflicts"]
    else:
        assert state.name in result.output


def test_incremental_runtime_missing_for_skipped_caller_is_generated(runtime_project) -> None:
    from j2py.translate.runtime import runtime_module_source

    _, output, args = runtime_project
    helper = output / "j2py_runtime.py"
    helper.unlink()
    result = CliRunner().invoke(app, ["translate", *args, "--incremental", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["skipped"] == 1
    assert helper.read_bytes() == runtime_module_source().encode()
    state = json.loads((output / ".j2py-state.json").read_text())
    assert state["runtime"]["output_sha256"] == hashlib.sha256(helper.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("mode", "package", "statement", "required"),
    [
        ("json", "", "from .j2py_runtime import _j2py_idiv", True),
        ("watch", "p", "from ..j2py_runtime import _j2py_idiv", True),
        ("json", "p.q", "from ... import j2py_runtime as rt", True),
        ("json", "p", "from .j2py_runtime import _j2py_idiv", False),
    ],
)
def test_incremental_runtime_package_relative_import(
    runtime_project, monkeypatch, mode: str, package: str, statement: str, required: bool
) -> None:
    from j2py.translate.runtime import runtime_module_source

    java, output, args = runtime_project
    if package:
        java.write_text(f"package {package};\n" + java.read_text())
        assert _runtime_upgrade(args, "json", monkeypatch).exit_code == 0
    caller = output.joinpath(*package.split(".")) / "Probe.py"
    caller.write_text(f"{statement}\n# reviewed package import\n")
    previous = caller.read_bytes()
    helper = output / "j2py_runtime.py"
    helper.unlink()

    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 0, result.output
    assert caller.read_bytes() == previous
    if mode == "json":
        assert json.loads(result.output)["skipped"] == 1
    assert helper.exists() == required
    state = json.loads((output / ".j2py-state.json").read_text())
    if required:
        assert helper.read_bytes() == runtime_module_source().encode()
        assert state["runtime"]["output_sha256"] == hashlib.sha256(helper.read_bytes()).hexdigest()
    else:
        assert "runtime" not in state


@pytest.mark.parametrize(
    ("mode", "field", "damage"),
    [
        ("json", "validation", "missing"),
        ("json", "validation", {"syntax_ok": "false", "ruff_ok": True, "mypy_ok": True}),
        ("json", "validation", {"syntax_errors": "wrong type"}),
        ("watch", "findings", [{}]),
        ("json", "structure", {"unexpected": 1}),
        ("watch", "warnings", [None]),
        ("json", "handled", "bad"),
    ],
)
def test_incremental_runtime_rejects_damaged_cached_evidence(
    runtime_project, monkeypatch, mode: str, field: str, damage: object
) -> None:
    _, output, args = runtime_project
    state = output / ".j2py-state.json"
    data = json.loads(state.read_text())
    evidence = data["files"]["Probe.java"]["evidence"]
    if damage == "missing":
        del evidence[field]
    else:
        evidence[field] = damage
    state.write_text(json.dumps(data))
    before = _output_tree(output)

    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 1 and _output_tree(output) == before
    if mode == "json":
        assert state.name in json.loads(result.output)["conflicts"]
    else:
        assert state.name in result.output


@pytest.mark.parametrize(
    ("mode", "target", "overwrite", "link"),
    [
        ("json", "j2py_runtime.py", False, "symlink"),
        ("watch", "Probe.py", False, "symlink"),
        ("json", "Probe.py", True, "symlink"),
        ("json", "reviewed.json", True, "hardlink"),
    ],
)
def test_incremental_runtime_rejects_linked_wiring_sidecar_before_writing(
    runtime_project, cfg, monkeypatch, mode: str, target: str, overwrite: bool, link: str
) -> None:
    from tests.fixtures.framework.reference_plugin import ReferenceFrameworkPlugin

    java, output, args = runtime_project
    cfg = cfg.model_copy(
        update={"framework_plugins": [ReferenceFrameworkPlugin()], "emit_wiring_metadata": True}
    )
    for command in ("translate", "watch"):
        monkeypatch.setattr(f"j2py.cli.{command}.load_config", lambda *_: cfg)
    orders = java.parent / "Orders.java"
    orders.write_text("@MappedController public class Orders {}")
    assert _runtime_upgrade(args, "json", monkeypatch).exit_code == 0
    sidecar = output / "Orders.wiring.json"
    assert json.loads(sidecar.read_text())["elements"]
    sidecar.unlink()
    if link == "hardlink":
        (output / target).write_text("reviewed\n")
        sidecar.hardlink_to(output / target)
    else:
        sidecar.symlink_to(output / target)
    caller = output / "Probe.py"
    caller.write_text(caller.read_text() + "# reviewed caller\n")
    orders.write_text("@MappedController public class Orders { int id; }")
    before = _output_tree(output)

    if overwrite:
        args = [*args, "--overwrite-edits"]
    result = _runtime_upgrade(args, mode, monkeypatch)
    assert _output_tree(output) == before and sidecar.samefile(output / target)
    assert result.exit_code == 1, result.output
    if mode == "json":
        assert sidecar.name in json.loads(result.output)["conflicts"]
    else:
        assert sidecar.name in result.output


@pytest.mark.parametrize("enabled", [False, True])
def test_incremental_runtime_same_version_wiring_schema_change(
    runtime_project, cfg, monkeypatch, enabled: bool
) -> None:
    from tests.fixtures.framework.reference_plugin import ReferenceFrameworkPlugin

    java, output, args = runtime_project
    cfg = cfg.model_copy(
        update={"framework_plugins": [ReferenceFrameworkPlugin()], "emit_wiring_metadata": enabled}
    )
    monkeypatch.setattr("j2py.cli.translate.load_config", lambda *_: cfg)
    (java.parent / "Orders.java").write_text("@MappedController public class Orders {}")
    assert _runtime_upgrade(args, "json", monkeypatch).exit_code == 0
    sidecar = output / "Orders.wiring.json"
    schema = pipeline.WIRING_METADATA_SCHEMA_VERSION
    if enabled:
        assert json.loads(sidecar.read_text())["schema_version"] == schema

    monkeypatch.setattr(pipeline, "WIRING_METADATA_SCHEMA_VERSION", schema + 1)
    result = _runtime_upgrade(args, "json", monkeypatch)
    assert result.exit_code == 0, result.output
    if enabled:
        assert json.loads(sidecar.read_text())["schema_version"] == schema + 1
    else:
        assert not sidecar.exists()
        assert json.loads(result.output)["skipped"] == 2
    repeat = _runtime_upgrade(args, "json", monkeypatch)
    assert repeat.exit_code == 0, repeat.output
    assert json.loads(repeat.output)["skipped"] == 2


def test_incremental_runtime_unused_never_adopts_edits(runtime_project) -> None:
    _, output, args = runtime_project
    helper = output / "j2py_runtime.py"
    caller = output / "Probe.py"
    original = caller.read_bytes()
    caller.write_text("# from j2py_runtime import _j2py_idiv\n")
    helper.write_text("# edited helper\n")
    command = ["translate", *args, "--incremental", "--json"]
    skipped = CliRunner().invoke(app, command)
    assert skipped.exit_code == 0 and json.loads(skipped.output)["skipped"] == 1
    assert helper.read_text() == "# edited helper\n"
    caller.write_bytes(original)
    before = _output_tree(output)
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 1 and _output_tree(output) == before
    assert CliRunner().invoke(app, [*command, "--overwrite-edits"]).exit_code == 0
    assert helper.read_text() != "# edited helper\n"


def test_incremental_runtime_unused_retains_only_an_existing_generation(runtime_project) -> None:
    java, output, args = runtime_project
    helper = output / "j2py_runtime.py"
    state = output / ".j2py-state.json"
    original = helper.read_bytes()
    previous = json.loads(state.read_text())["runtime"]
    java.write_text('class Probe { String s = "from j2py_runtime import foo"; }')
    command = ["translate", *args, "--incremental", "--json"]
    assert CliRunner().invoke(app, command).exit_code == 0
    assert helper.read_bytes() == original
    assert json.loads(state.read_text())["runtime"] == previous
    java.write_bytes((FIXTURES / "java" / java.name).read_bytes())
    assert CliRunner().invoke(app, command).exit_code == 0
    assert helper.read_bytes() != original


def test_incremental_runtime_skipped_import_needs_helper_without_adopting_edits(
    runtime_project, monkeypatch
) -> None:
    from j2py.translate import runtime

    _, output, args = runtime_project
    helper = output / "j2py_runtime.py"
    (output / "Probe.py").write_text("import j2py_runtime as rt\n")
    # Observing an identical file does not establish who generated it.
    helper.write_bytes(runtime.runtime_module_source().encode())
    command = ["translate", *args, "--incremental", "--json"]
    assert CliRunner().invoke(app, command).exit_code == 0
    before = _output_tree(output)
    monkeypatch.setattr(runtime, "runtime_module_source", lambda: "# next helper\n")
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 1
    assert json.loads(result.output)["conflicts"] == [helper.name]
    assert _output_tree(output) == before


@pytest.mark.parametrize("unsafe", ["symlink", "dangling", "hardlink", "collision", "state"])
def test_incremental_runtime_refuses_unsafe_targets(runtime_project, unsafe: str) -> None:
    java, output, args = runtime_project
    helper = output / "j2py_runtime.py"
    external = output.parent / "unrelated.py"
    if unsafe == "collision":
        (java.parent / "j2py_runtime.java").write_text("class j2py_runtime {}")
    elif unsafe == "state":
        state = output / ".j2py-state.json"
        state.rename(external)
        state.symlink_to(external)
    else:
        helper.rename(external)
        if unsafe == "hardlink":
            helper.hardlink_to(external)
        else:
            helper.symlink_to(external)
            if unsafe == "dangling":
                external.unlink()
    (java.parent / "Other.java").write_text("class Other {}")
    before = _output_tree(output.parent)
    result = CliRunner().invoke(app, ["translate", *args, "--incremental", "--overwrite-edits"])
    assert result.exit_code == 1
    assert _output_tree(output.parent) == before


@pytest.mark.parametrize(
    ("option", "name", "preview"),
    [
        ("--report", "j2py_runtime.py", False),
        ("--dashboard", "Probe.py", False),
        ("--review-report", ".j2py-state.json", False),
        ("--report", "Other.py", False),
        ("--review-report", "j2py_runtime.py", True),
        ("--review-report", "Probe.py", True),
        ("--review-report", ".j2py-state.json", True),
    ],
)
def test_incremental_runtime_protects_generated_paths_from_reports(
    runtime_project, option: str, name: str, preview: bool
) -> None:
    java, output, args = runtime_project
    (java.parent / "Other.java").write_text("class Other {}")
    before = _output_tree(output)
    target = output / ".." / output.name / name
    command = ["translate", *args, "--incremental", "--json", option, str(target)]
    command.append("--dry-run" if preview else "--overwrite-edits")
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 1
    assert _output_tree(output) == before
    assert name in json.loads(result.output)["conflicts"]


def test_incremental_runtime_report_preserves_an_edited_stale_class(runtime_project) -> None:
    java, output, args = runtime_project
    removed = java.parent / "j2py_runtime.java"
    removed.write_text("package pkg; public class j2py_runtime {}")
    runner = CliRunner()
    command = ["translate", *args, "--incremental", "--json"]
    first = runner.invoke(app, command)
    assert first.exit_code == 0, first.output
    nested = output / "pkg" / "j2py_runtime.py"
    assert nested.is_file() and (output / "j2py_runtime.py").is_file()
    nested.write_text("# reviewed Python for a class no longer present in Java\n")
    removed.unlink()
    before = _output_tree(output)
    preview = runner.invoke(app, [*command, "--dry-run", "--review-report", str(nested)])
    assert preview.exit_code == 1, preview.output
    assert json.loads(preview.output)["conflicts"] == ["pkg/j2py_runtime.py"]
    assert _output_tree(output) == before


@pytest.mark.parametrize("damage", ["empty", "null", "pass", "omitted", "errors"])
def test_incremental_runtime_never_forgets_a_failed_validation(
    runtime_project, monkeypatch, damage: str
) -> None:
    _, output, args = runtime_project
    args = [arg for arg in args if arg != "--no-validate"]

    def failed(sources, **kwargs):
        return {
            path: ValidationResult(
                path=path,
                tier="lint",
                syntax_ok=True,
                ruff_errors=["first lint failure", "second lint failure"],
                mypy_skipped_reason="tier",
            )
            for path in sources
        }

    monkeypatch.setattr(pipeline, "validate_directory", failed)
    command = ["translate", *args, "--incremental"]
    runner = CliRunner()
    first = runner.invoke(app, command)
    assert first.exit_code == 1, first.output
    state = output / ".j2py-state.json"
    saved = json.loads(state.read_text())
    entry = saved["files"]["Probe.java"]
    assert entry["validation_ok"] is False
    checks = entry["evidence"]["validation"]
    assert checks["ruff_errors"] == ["first lint failure", "second lint failure"]
    if damage == "empty":
        entry["evidence"]["validation"] = {}
    elif damage == "null":
        entry["evidence"]["validation"] = None
    elif damage == "omitted":
        del checks["ruff_ok"]
    else:
        checks["ruff_ok"] = True
        if damage == "errors":
            entry.update(validation_ok=True, ruff_ok=True)
        else:
            checks["ruff_errors"] = []
    state.write_text(json.dumps(saved))
    before = _output_tree(output)
    result = runner.invoke(app, [*command, "--json"])
    assert result.exit_code == 1, result.output
    assert state.name in json.loads(result.output)["conflicts"]
    assert _output_tree(output) == before


def test_incremental_runtime_review_report_cannot_replace_wiring_metadata(
    runtime_project, monkeypatch, cfg
) -> None:
    from tests.fixtures.framework.reference_plugin import ReferenceFrameworkPlugin

    java, output, args = runtime_project
    cfg = cfg.model_copy(
        update={"framework_plugins": [ReferenceFrameworkPlugin()], "emit_wiring_metadata": True}
    )
    monkeypatch.setattr("j2py.cli.translate.load_config", lambda *_: cfg)
    (java.parent / "Orders.java").write_text("@MappedController public class Orders {}")
    runner = CliRunner()
    command = ["translate", *args, "--incremental", "--json"]
    assert runner.invoke(app, command).exit_code == 0
    sidecar = output / "Orders.wiring.json"
    assert json.loads(sidecar.read_text())["elements"]
    before = _output_tree(output)
    preview = runner.invoke(app, [*command, "--dry-run", "--review-report", str(sidecar)])
    assert preview.exit_code == 1, preview.output
    assert _output_tree(output) == before
    assert json.loads(preview.output)["conflicts"] == [sidecar.name]


@pytest.mark.parametrize("mode", ["json", "watch"])
def test_incremental_runtime_collision_stops_before_upgrading_the_helper(
    runtime_project, monkeypatch, mode: str
) -> None:
    java, output, args = runtime_project
    for name in ("Left", "Right"):
        directory = java.parent / name
        directory.mkdir()
        (directory / "Model.java").write_text(f"package p; class {name} {{}}")
    before = _output_tree(output)
    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 1, result.output
    assert _output_tree(output) == before
    assert "p/Model.py" in result.output


@pytest.mark.parametrize("mode", ["json", "watch"])
def test_incremental_runtime_tracks_the_java_bytes_used_for_generation(
    runtime_project, monkeypatch, mode: str
) -> None:
    java, output, args = runtime_project
    current = java.read_text().replace("n + 1", "n + 2")
    newer = current.replace("n + 2", "n + 3") + "\n// edited while translating\n"
    java.write_text(current)
    translate = pipeline._translate_parsed_file

    def edit_during_translation(*args, **kwargs):
        result = translate(*args, **kwargs)
        java.write_text(newer)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "_translate_parsed_file", edit_during_translation)
        result = _runtime_upgrade(args, mode, patch)
    assert result.exit_code == 0, result.output
    caller = output / "Probe.py"
    assert "n + 2" in caller.read_text() and java.read_text() == newer
    state = json.loads((output / ".j2py-state.json").read_bytes())
    assert state["files"]["Probe.java"]["sha256"] == hashlib.sha256(current.encode()).hexdigest()
    assert state["files"]["Probe.java"]["loc"] == len(current.splitlines())
    assert _runtime_upgrade(args, mode, monkeypatch).exit_code == 0
    assert "n + 3" in caller.read_text()


@pytest.mark.parametrize("preview", [False, True])
def test_incremental_runtime_reports_protect_java_inputs(runtime_project, preview: bool) -> None:
    java, output, args = runtime_project
    before = _output_tree(output.parent)
    command = ["translate", *args, "--incremental", "--json", "--review-report", str(java)]
    if preview:
        command.append("--dry-run")
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 1, result.output
    assert _output_tree(output.parent) == before
    assert str(java) in json.loads(result.output)["conflicts"]


def test_incremental_runtime_rejects_colliding_reports(runtime_project) -> None:
    _, output, args = runtime_project
    before = _output_tree(output)
    report = str(output / "reports.html")
    result = CliRunner().invoke(
        app,
        ["translate", *args, "--incremental", "--json", "--dashboard", report, "--report", report],
    )
    assert result.exit_code == 1, result.output
    assert _output_tree(output) == before
    assert json.loads(result.output)["conflicts"] == ["reports.html"]


def test_incremental_runtime_does_not_skip_a_mismatched_output_path(
    runtime_project, monkeypatch
) -> None:
    _, output, args = runtime_project
    state = output / ".j2py-state.json"
    saved = json.loads(state.read_bytes())
    saved["files"]["Probe.java"]["output_path"] = "other/Probe.py"
    state.write_text(json.dumps(saved))
    before = _output_tree(output)
    result = _runtime_upgrade(args, "json", monkeypatch)
    assert result.exit_code == 1, result.output
    assert "Probe.py" in json.loads(result.output)["conflicts"]
    assert _output_tree(output) == before


@pytest.mark.parametrize("link", ["symlink", "dangling", "hardlink", "directory"])
def test_incremental_runtime_rejects_linked_reports_before_writing(
    runtime_project, link: str
) -> None:
    _, output, args = runtime_project
    folder = output.parent / "outside"
    folder.mkdir()
    external = folder / "review.json"
    if link != "dangling":
        external.write_text("unrelated\n")
    report = output / "review.json"
    if link == "directory":
        (output / "reports").symlink_to(folder)
        report = output / "reports" / external.name
    elif link == "hardlink":
        report.hardlink_to(external)
    else:
        report.symlink_to(external)
    before = _output_tree(output.parent)
    result = CliRunner().invoke(
        app, ["translate", *args, "--incremental", "--review-report", str(report)]
    )
    assert result.exit_code == 1
    assert _output_tree(output.parent) == before
    assert report.name in result.output


def test_incremental_runtime_rejects_report_directory_link_outside_output(runtime_project) -> None:
    _, output, args = runtime_project
    project = output.parent / "project"
    project.mkdir()
    nested = output.rename(project / output.name)
    args[args.index("-o") + 1] = str(nested)
    outside = project.parent / "outside"
    outside.mkdir()
    alias = project.parent / "alias"
    alias.symlink_to(outside)
    before = _output_tree(project.parent)
    result = CliRunner().invoke(
        app, ["translate", *args, "--incremental", "--report", str(alias / "report.html")]
    )
    assert result.exit_code == 1
    assert _output_tree(project.parent) == before


def test_incremental_runtime_allows_separate_reports(runtime_project) -> None:
    _, output, args = runtime_project
    report = output / "reports" / "translation.html"
    dashboard = output / ".." / "dashboard.html"
    dashboard.write_text("old dashboard")
    review = output.parent / "review.json"
    command = ["translate", *args, "--incremental", "--review-report", str(review)]
    runner = CliRunner()
    before = _output_tree(output)
    assert runner.invoke(app, [*command, "--dry-run"]).exit_code == 0
    assert _output_tree(output) == before and json.loads(review.read_text())["files"]
    result = runner.invoke(app, [*command, "--report", str(report), "--dashboard", str(dashboard)])
    assert result.exit_code == 0, result.output
    assert "Probe.java" in report.read_text() and "Probe.java" in dashboard.read_text()
    assert json.loads(review.read_text())["files"]


@pytest.mark.parametrize(("mode", "blocked"), [("json", "p"), ("watch", "p/q")])
def test_incremental_runtime_refuses_blocked_package_directories(
    runtime_project, monkeypatch, mode: str, blocked: str
) -> None:
    java, output, args = runtime_project
    (java.parent / "B.java").write_text("package p.q; class B {}")
    ancestor = output / blocked
    ancestor.parent.mkdir(parents=True, exist_ok=True)
    ancestor.write_text("unrelated file\n")
    before = _output_tree(output)
    if mode == "json":
        args = [*args, "--overwrite-edits"]
    result = _runtime_upgrade(args, mode, monkeypatch)
    assert result.exit_code == 1
    assert _output_tree(output) == before
    relative = str(Path("p/q/B.py"))
    if mode == "json":
        assert json.loads(result.output)["conflicts"] == [relative]
    else:
        assert relative in result.output


def test_incremental_runtime_stale_alias_is_never_removable(runtime_project) -> None:
    from j2py.state import stale_outputs

    _, output, _ = runtime_project
    helper = output / "j2py_runtime.py"
    (output / "Old.py").hardlink_to(helper)
    state = output / ".j2py-state.json"
    data = json.loads(state.read_text())
    data["stale_outputs"] = {"Old.py": hashlib.sha256(helper.read_bytes()).hexdigest()}
    state.write_text(json.dumps(data))
    assert "Old.py" not in stale_outputs(output, {output / "Probe.py"})


@pytest.mark.parametrize("failed", ["j2py_runtime.py", ".j2py-state.json"])
def test_incremental_runtime_interrupted_write_preserves_state(
    runtime_project, monkeypatch, failed: str
) -> None:
    java, output, args = runtime_project
    java.write_text(java.read_text().replace("n + 1", "n + 2"))
    before = _output_tree(output)
    replace = Path.replace

    def interrupt(staged: Path, destination: Path) -> Path:
        if destination == output / failed:
            raise OSError("interrupted replacement")
        return replace(staged, destination)

    monkeypatch.setattr(Path, "replace", interrupt)
    result = CliRunner().invoke(app, ["translate", *args, "--incremental", "--overwrite-edits"])
    assert result.exit_code != 0
    assert (output / ".j2py-state.json").read_bytes() == before[Path(".j2py-state.json")]
    assert set(output.iterdir()) == {output / path for path in before}
    if failed == "j2py_runtime.py":
        assert _output_tree(output) == before


def test_incremental_runtime_reads_the_packaged_source_as_utf8(
    runtime_project, monkeypatch
) -> None:
    from j2py.translate import runtime

    _, output, args = runtime_project
    packaged = Path(runtime.__file__).with_name("j2py_runtime.py")
    read_text = Path.read_text

    def local_read(path: Path, *args: object, **kwargs: object) -> str:
        if path == packaged and not args and "encoding" not in kwargs:
            return read_text(path, encoding="ascii")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", local_read)
    result = CliRunner().invoke(app, ["translate", *args, "--incremental", "--json"])
    assert result.exit_code == 0, result.exception
    assert (output / packaged.name).read_bytes() == read_text(packaged, encoding="utf-8").encode()


@pytest.mark.parametrize("name", ["Probe.py", "j2py_runtime.py", ".j2py-state.json"])
def test_incremental_runtime_never_reads_link_targets(
    runtime_project, monkeypatch, name: str
) -> None:
    _, output, args = runtime_project
    linked = output / name
    target = output.parent / "unrelated"
    linked.rename(target)
    linked.symlink_to(target)
    original = target.read_bytes()
    opened = Path.open

    def guard(path: Path, *args, **kwargs):
        if path in (linked, target):
            pytest.fail(f"followed output link {name}")
        return opened(path, *args, **kwargs)

    with monkeypatch.context() as protected:
        protected.setattr(Path, "open", guard)
        result = CliRunner().invoke(app, ["translate", *args, "--incremental", "--json"])
    assert result.exit_code == 1
    assert name in json.loads(result.output)["conflicts"]
    assert linked.is_symlink() and target.read_bytes() == original


@pytest.mark.parametrize("mode", ["text", "json", "watch", "legacy"])
def test_incremental_preserves_python_edits(
    tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop_watch(_: float) -> None:
        raise KeyboardInterrupt

    if mode == "watch":
        monkeypatch.setattr("j2py.cli.watch.time.sleep", stop_watch)
    source = tmp_path / "src"
    source.mkdir()
    output = tmp_path / "out"
    for name in ("A", "B"):
        (source / f"{name}.java").write_text(f"public class {name} {{}}")
    runner = CliRunner()
    args = [str(source), "--output", str(output), "--no-llm", "--no-validate"]
    translate = ["translate", *args, "--incremental"]
    assert runner.invoke(app, translate).exit_code == 0
    state = output / ".j2py-state.json"
    if mode == "legacy":
        data = json.loads(state.read_text())
        data["files"]["B.java"].pop("output_sha256", None)
        state.write_text(json.dumps(data))
    original = state.read_bytes()
    edited = output / "B.py"
    edited.write_text("# reviewer edit\n")
    (source / "B.java").write_text("public class B {} // changed")
    (source / "A.java").write_text("public class A { int count; }")
    first = output / "A.py"
    before = first.read_bytes()
    command = ["watch", *args] if mode == "watch" else translate
    if mode == "json":
        command = [*translate, "--json"]
    result = runner.invoke(app, command)
    assert result.exit_code == 1
    assert "B.py" in result.output
    if mode == "json":
        assert json.loads(result.output)["conflicts"] == ["B.py"]
    assert edited.read_text() == "# reviewer edit\n"
    assert first.read_bytes() == before
    assert state.read_bytes() == original
    assert runner.invoke(app, [*translate, "--overwrite-edits"]).exit_code == 0
    assert "reviewer edit" not in edited.read_text()
    (source / "A.java").write_text("public class A {}")
    assert runner.invoke(app, translate).exit_code == 0
    assert "count" not in first.read_text()


def test_incremental_reads_generated_utf8_on_non_utf8_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Sample.java").write_text("public class Sample {}")
    output = tmp_path / "out"
    runner = CliRunner()
    args = [
        "translate",
        str(source),
        "-o",
        str(output),
        "--incremental",
        "--no-llm",
        "--no-validate",
    ]
    assert runner.invoke(app, args).exit_code == 0
    generated = output / "Sample.py"
    generated.write_text("# Ý\n", encoding="utf-8")
    read_text = Path.read_text

    def local_read(path: Path, *args: object, **kwargs: object) -> str:
        if path == generated and not args and "encoding" not in kwargs:
            return read_text(path, encoding="cp1252")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", local_read)
    result = runner.invoke(app, [*args, "--dry-run"])
    assert result.exit_code == 0
    assert "Ý" in result.output


def test_incremental_translation_inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import j2py

    source = tmp_path / "src"
    source.mkdir()
    (source / "Price.java").write_text("class Price { public int getPrice() { return 2; } }")
    output = tmp_path / "out"
    config = tmp_path / "cfg.yaml"
    config.write_text("snake_case_methods: true\n")
    runner = CliRunner()

    def run(dest: Path) -> str:
        result = runner.invoke(
            app,
            [
                "translate",
                str(source),
                "-o",
                str(dest),
                "--config",
                str(config),
                "--no-llm",
                "--no-validate",
                "--incremental",
            ],
        )
        assert result.exit_code == 0, result.output
        return result.output

    run(output)
    assert "1 files skipped" in run(output)
    config.write_text("snake_case_methods: false\n")
    assert "1 re-translated" in run(output)
    run(tmp_path / "clean")
    assert (output / "Price.py").read_bytes() == (tmp_path / "clean/Price.py").read_bytes()
    assert "getPrice" in (output / "Price.py").read_text()
    monkeypatch.setattr(j2py, "__version__", "next")
    assert "1 re-translated" in run(output)
    state = output / ".j2py-state.json"
    data = json.loads(state.read_text())
    del data["files"]["Price.java"]["input_fingerprint"]
    state.write_text(json.dumps(data))
    assert "1 re-translated" in run(output)


@pytest.mark.parametrize("tier", ["full", "lint"])
def test_incremental_refreshes_legacy_checks_without_retranslating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tier: str
) -> None:
    from j2py.validate import checks

    source = tmp_path / "src"
    source.mkdir()
    for name in ("Original", "Reviewed"):
        (source / f"{name}.java").write_text(f"public class {name} {{}}")
    out = tmp_path / "out"
    args = ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    args.extend(["--validation-tier", tier])
    runner = CliRunner()
    monkeypatch.setattr(checks, "_tool_available", lambda tool: True)
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kw: (True, []))
    assert runner.invoke(app, args).exit_code == 0

    # Simulate a saved pass from before directory checks retained every failure.
    state = out / ".j2py-state.json"
    legacy = json.loads(state.read_text())
    for entry in legacy["files"].values():
        entry["evidence"].pop("validation_revision", None)
    original = legacy["files"]["Original.java"]
    original["used_llm"] = True
    state.write_text(json.dumps(legacy))
    before = state.read_bytes()
    reviewed = out / "Reviewed.py"
    reviewed.write_text("# reviewer edit\n")
    calls = []

    def failed_check(path: Path, **kwargs: object) -> tuple[bool, list[str]]:
        calls.append(sorted(file.name for file in path.rglob("*.py")))
        issue = "error: bad type" if tier == "full" else "F821 undefined name"
        return False, [f"{path / 'Original.py'}:1: {issue}"]

    tool = "mypy" if tier == "full" else "ruff"
    monkeypatch.setattr(checks, f"_run_{tool}", failed_check)
    preview = runner.invoke(app, [*args, "--dry-run"])
    assert preview.exit_code == 1, preview.output
    assert state.read_bytes() == before
    staged = ["Original.py", "Reviewed.py"] if tier == "full" else ["Original.py"]
    assert calls == [staged]
    calls.clear()
    for _ in range(2):
        result = runner.invoke(app, args)
        assert result.exit_code == 1, result.output
        payload, _ = json.JSONDecoder().raw_decode(result.output)
        assert (payload["skipped"], payload["translated"]) == (2, 0)
        files = {Path(item["file"]).name: item for item in payload["files"]}
        assert files["Reviewed.java"]["validation"] is None
        assert files["Original.java"]["validation"][tool] is False
        assert files["Original.java"]["confidence"] == pipeline.REVIEW_REQUIRED_CONFIDENCE_CAP
        assert files["Original.java"]["used_llm"] is True
    assert calls == [staged]
    assert reviewed.read_text() == "# reviewer edit\n"
    saved = json.loads(state.read_text())["files"]
    assert saved["Reviewed.java"] == legacy["files"]["Reviewed.java"]
    refreshed = saved["Original.java"]
    assert refreshed["validation_ok"] is False
    assert refreshed[f"{tool}_ok"] is False
    assert refreshed["evidence"]["validation"][f"{tool}_errors"]
    for key in ("translated_at", "input_fingerprint", "output_sha256", "used_llm"):
        assert refreshed[key] == original[key]


@pytest.mark.parametrize("dependency", ["current", "edited", "invalid"])
def test_incremental_recheck_keeps_sibling_type_information(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dependency: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MYPY_CACHE_DIR", str(tmp_path / "mypy"))
    monkeypatch.delenv("J2PY_VALIDATE_DAEMON", raising=False)
    source = tmp_path / "src"
    source.mkdir()
    (source / "Caller.java").write_text(
        "package local; import local.Provider; public class Caller {"
        " public int value() { return new Provider().letter(); } }"
    )
    (source / "Provider.java").write_text(
        "package local; public class Provider { public char letter() { return 'a'; } }"
    )
    cfg = tmp_path / "project.yml"
    cfg.write_text("import_map:\n  local.Provider: from Provider import Provider\n")
    out = tmp_path / "out"
    args = ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    args.extend(["--config", str(cfg)])
    runner = CliRunner()
    first = runner.invoke(app, args)
    # Java widens a char to int. The Python provider returns str, so mypy
    # must see Provider.py to catch the incompatible return in Caller.py.
    assert first.exit_code == 1, first.output
    state = out / ".j2py-state.json"
    original = json.loads(state.read_text())
    caller = original["files"]["Caller.java"]
    errors = caller["evidence"]["validation"]["mypy_errors"]
    assert len(errors) == 1 and "return-value" in errors[0]
    caller["evidence"].pop("validation_revision")
    state.write_text(json.dumps(original))
    provider = out / "local" / "Provider.py"
    if dependency == "edited":
        provider.write_text(provider.read_text() + "\n# reviewed\n")
    elif dependency == "invalid":
        provider.write_text("def invalid(:\n")
    before = provider.read_bytes()

    refreshed = runner.invoke(app, args)
    assert refreshed.exit_code == 1, refreshed.output
    payload, _ = json.JSONDecoder().raw_decode(refreshed.output)
    assert (payload["translated"], payload["skipped"]) == (0, 2)
    files = {Path(f["file"]).name: f for f in payload["files"]}
    assert files["Caller.java"]["validation"]["mypy"] is False
    if dependency != "current":
        assert files["Provider.java"]["validation"] is None
    saved = json.loads(state.read_text())["files"]
    assert saved["Provider.java"] == original["files"]["Provider.java"]
    assert provider.read_bytes() == before
    updated = saved["Caller.java"]["evidence"]
    if dependency == "invalid":
        assert updated["validation_revision"] is None
        assert "incomplete" in " ".join(updated["validation"]["mypy_errors"])
    else:
        assert updated["validation"]["mypy_errors"] == errors
        assert updated["validation_revision"] is not None


@pytest.mark.parametrize("mode", ["disabled", "syntax", "unavailable"])
def test_incremental_legacy_checks_respect_skipped_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from j2py.validate import checks

    source = tmp_path / "src"
    source.mkdir()
    (source / "Code.java").write_text("public class Code {}")
    out = tmp_path / "out"
    args = ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    if mode == "disabled":
        args.append("--no-validate")
    elif mode == "syntax":
        args.extend(["--validation-tier", "syntax"])
    runner = CliRunner()
    monkeypatch.setattr(checks, "_tool_available", lambda tool: True)
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kw: (True, []))
    assert runner.invoke(app, args).exit_code == 0
    state = out / ".j2py-state.json"
    legacy = json.loads(state.read_text())
    entry = legacy["files"]["Code.java"]
    entry["evidence"].pop("validation_revision", None)
    entry["confidence"] = 0.37
    state.write_text(json.dumps(legacy))

    monkeypatch.setattr(checks, "_tool_available", lambda tool: tool != "mypy")
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    item = json.loads(result.output)["files"][0]
    assert item["skipped"] and item["confidence"] == 0.37
    if mode != "unavailable":
        assert json.loads(state.read_text()) == legacy
        return
    assert item["validation"]["skipped"] == ["mypy"]
    # An unavailable tool has supplied no replacement evidence. Retry once installed.
    monkeypatch.setattr(checks, "_tool_available", lambda tool: True)
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kw: (False, []))
    assert runner.invoke(app, args).exit_code == 1


@pytest.mark.parametrize("tool", ["ruff", "mypy"])
@pytest.mark.parametrize("change", ["none", "version", "mid-run", "java", "python", "tier"])
def test_incremental_retries_missing_checker_and_keeps_prior_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, change: str
) -> None:
    import j2py
    from j2py.validate import checks

    source = tmp_path / "src"
    source.mkdir()
    (source / "Code.java").write_text("public class Code {}")
    out = tmp_path / "out"
    args = ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    runner = CliRunner()
    monkeypatch.setattr(checks, "_tool_available", lambda name: name != tool)
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kw: (True, []))
    assert runner.invoke(app, args).exit_code == 0

    def failed_check(path: Path, **kwargs: object) -> tuple[bool, list[str]]:
        return False, [f"{path / 'Code.py'}:1: error: bad type"]

    monkeypatch.setattr(checks, "_tool_available", lambda name: True)
    monkeypatch.setattr(checks, f"_run_{tool}", failed_check)
    failed = runner.invoke(app, args)
    assert failed.exit_code == 1, failed.output
    state = out / ".j2py-state.json"
    legacy = json.loads(state.read_text())
    evidence = legacy["files"]["Code.java"]["evidence"]
    evidence.pop("validation_revision", None)
    if tool == "ruff":
        evidence["validation"]["ruff_errors"] = []
    if change == "python":
        # A previous translator emitted different Python from this Java source.
        from j2py.state import sha256_file

        old_output = out / "Code.py"
        old_output.write_text("# previous translator\n" + old_output.read_text())
        legacy["files"]["Code.java"]["output_sha256"] = sha256_file(old_output)
    state.write_text(json.dumps(legacy))
    if change in {"version", "python", "mid-run"}:
        monkeypatch.setattr(j2py, "__version__", "next")
        if change == "mid-run":
            validate_batch = pipeline.validate_directory

            def validate_after_edit(*args, **kwargs):
                (source / "Code.java").write_text("public class Code { int next; }")
                return validate_batch(*args, **kwargs)

            monkeypatch.setattr(pipeline, "validate_directory", validate_after_edit)
    elif change == "java":
        (source / "Code.java").write_text("public class Code {}\n")
    elif change == "tier":
        args.extend(["--validation-tier", "syntax"])
    monkeypatch.setattr(checks, "_tool_available", lambda name: name != tool)
    missing = runner.invoke(app, args)
    payload, _ = json.JSONDecoder().raw_decode(missing.output)
    assert payload["translated"] == (0 if change == "none" else 1)
    validation = payload["files"][0]["validation"]
    if change in {"java", "python", "tier"}:
        assert missing.exit_code == 0, missing.output
        assert not validation["errors"]
        return
    assert missing.exit_code == 1, missing.output
    assert payload["files"][0]["confidence"] == pipeline.REVIEW_REQUIRED_CONFIDENCE_CAP
    if change in {"version", "mid-run"}:
        current = json.loads(state.read_text())["files"]["Code.java"]
        old = legacy["files"]["Code.java"]
        assert current["input_fingerprint"] != old["input_fingerprint"]
        assert current["sha256"] == old["sha256"]
        assert current["output_sha256"] == old["output_sha256"]
    assert validation["skipped"] == [tool]
    if tool == "ruff":
        assert validation["errors"] == ["ruff previously failed without usable diagnostics"]
    else:
        assert validation["errors"] == [f"{out / 'Code.py'}:1: error: bad type"]
    assert json.loads(state.read_text())["files"]["Code.java"]["validation_ok"] is False
    monkeypatch.setattr(checks, "_tool_available", lambda name: True)
    monkeypatch.setattr(checks, f"_run_{tool}", lambda path, **kw: (True, []))
    assert runner.invoke(app, args).exit_code == 0


def test_directory_checks_real_package_imports_without_an_import_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MYPY_CACHE_DIR", str(tmp_path / "mypy"))
    monkeypatch.delenv("J2PY_VALIDATE_DAEMON", raising=False)
    source = tmp_path / "src"
    source.mkdir()
    (source / "Caller.java").write_text(
        "package local; public class Caller {"
        " public int value() { return new Provider().letter(); } }"
    )
    (source / "Provider.java").write_text(
        "package local; public class Provider { public char letter() { return 'a'; } }"
    )
    out = tmp_path / "out"
    result = CliRunner().invoke(
        app, ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    )
    assert "from local.Provider import Provider" in (out / "local" / "Caller.py").read_text()
    assert result.exit_code == 1, result.output
    payload, _ = json.JSONDecoder().raw_decode(result.output)
    files = {Path(f["file"]).name: f for f in payload["files"]}
    assert files["Provider.java"]["validation"]["ok"]
    assert any("return-value" in e for e in files["Caller.java"]["validation"]["errors"])


@pytest.mark.parametrize("package_import", [True, False])
def test_incremental_refreshes_checks_when_an_edited_sibling_changes_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, package_import: bool
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MYPY_CACHE_DIR", str(tmp_path / "mypy"))
    monkeypatch.delenv("J2PY_VALIDATE_DAEMON", raising=False)
    source = tmp_path / "src"
    source.mkdir()
    out = tmp_path / "out"
    args = ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    if not package_import:
        cfg = tmp_path / "project.yml"
        cfg.write_text("import_map:\n  local.Provider: from Provider import Provider\n")
        args.extend(["--config", str(cfg)])
    extra = "" if package_import else "import local.Provider;"
    (source / "Caller.java").write_text(
        f"package local; {extra} public class Caller {{"
        " public int value() { return new Provider().letter(); } }"
    )
    (source / "Provider.java").write_text(
        "package local; public class Provider { public int letter() { return 1; } }"
    )
    runner = CliRunner()
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    state = out / ".j2py-state.json"
    original = json.loads(state.read_text())["files"]
    caller = out / "local" / "Caller.py"
    provider = out / "local" / "Provider.py"
    old_provider = provider.read_bytes()
    caller_snapshot = caller.read_bytes(), caller.stat().st_mtime_ns
    bad = b"class Provider:\n    def letter(self) -> str:\n        return 'a'\n"
    provider.write_bytes(bad)
    before = state.read_bytes()
    for mode in (["--dry-run"], [], []):
        result = runner.invoke(app, [*args, *mode])
        assert result.exit_code == 1, result.output
        if mode:
            assert state.read_bytes() == before
            continue
        payload, _ = json.JSONDecoder().raw_decode(result.output)
        assert (payload["translated"], payload["skipped"]) == (0, 2)
        files = {Path(f["file"]).name: f for f in payload["files"]}
        assert files["Provider.java"]["validation"] is None
        validation = files["Caller.java"]["validation"]
        assert validation["mypy"] is False
        assert any("return-value" in error for error in validation["errors"])
        saved = json.loads(state.read_text())["files"]
        assert saved["Provider.java"] == original["Provider.java"]
        assert saved["Caller.java"]["mypy_ok"] is False
    assert provider.read_bytes() == bad
    provider.write_bytes(old_provider)
    restored = runner.invoke(app, args)
    assert restored.exit_code == 0, restored.output
    assert json.loads(state.read_text())["files"]["Caller.java"]["mypy_ok"] is True
    assert (caller.read_bytes(), caller.stat().st_mtime_ns) == caller_snapshot

    # An unavailable checker must retain today's dependency error even when
    # the last completed check was green. The state must still be readable.
    from j2py.validate import checks

    monkeypatch.setattr(checks, "_tool_available", lambda name: name != "mypy")
    provider.write_text("def invalid(:\n")
    for _ in range(2):
        missing = runner.invoke(app, args)
        assert missing.exit_code == 1, missing.output
        files = json.loads(state.read_text())["files"]
        evidence = files["Caller.java"]["evidence"]
        assert evidence["validation_revision"] is None
        assert len(evidence["validation"]["mypy_errors"]) == 1
        assert "dependency syntax" in evidence["validation"]["mypy_errors"][0]
        assert files["Provider.java"] == original["Provider.java"]
    provider.write_bytes(old_provider)
    monkeypatch.setattr(checks, "_tool_available", lambda name: True)
    assert runner.invoke(app, args).exit_code == 0
    assert (caller.read_bytes(), caller.stat().st_mtime_ns) == caller_snapshot


def test_incremental_runtime_change_refreshes_validation_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from j2py.translate import runtime
    from j2py.validate import checks

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("J2PY_VALIDATE_DAEMON", raising=False)
    monkeypatch.setenv("MYPY_CACHE_DIR", str(tmp_path / "mypy"))
    source = tmp_path / "src"
    source.mkdir()
    (source / "Probe.java").write_text(
        "public class Probe { public int bump(int n) { return n + 1; } }"
    )
    out = tmp_path / "out"
    args = ["translate", str(source), "-o", str(out), "--no-llm", "--incremental", "--json"]
    runner = CliRunner()
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    caller = out / "Probe.py"
    previous = caller.read_bytes(), caller.stat().st_mtime_ns
    state = out / ".j2py-state.json"
    stub = tmp_path / "replacement"
    stub.mkdir()
    helper = stub / "j2py_runtime.py"
    helper.write_text("def _j2py_signed(value: int, bits: int) -> str:\n    return str(value)\n")
    env = checks._mypy_environment()
    monkeypatch.setattr(runtime, "runtime_module_source", lambda: helper.read_text())
    monkeypatch.setattr(checks, "_mypy_environment", lambda: {**env, "MYPYPATH": str(stub)})
    result = runner.invoke(app, args)
    assert result.exit_code == 1, result.output
    data, _ = json.JSONDecoder().raw_decode(result.output)
    assert (data["translated"], data["skipped"]) == (0, 1)
    assert any("return-value" in e for e in data["files"][0]["validation"]["errors"])
    assert json.loads(state.read_text())["files"]["Probe.java"]["mypy_ok"] is False
    assert (caller.read_bytes(), caller.stat().st_mtime_ns) == previous
    assert (out / helper.name).read_bytes() == helper.read_bytes()


def test_incremental_retries_incomplete_validation_on_unchanged_outputs(tmp_path, monkeypatch):
    from j2py.validate import checks

    src = tmp_path / "src"
    src.mkdir()
    (src / "Example.java").write_text("public class Example {}")
    out = tmp_path / "out"
    args = ["translate", str(src), "-o", str(out), "--incremental", "--no-llm", "--json"]
    runner = CliRunner()
    monkeypatch.setattr(checks, "_run_ruff", lambda path: (True, []))
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kw: (False, []))
    assert runner.invoke(app, args).exit_code == 1
    monkeypatch.setattr(checks, "_run_mypy", lambda path, **kw: (True, []))
    retried = runner.invoke(app, args)
    assert retried.exit_code == 0, retried.output
    item = json.loads(retried.stdout)["files"][0]
    assert item["skipped"] and item["validation"]["mypy"]


def test_incremental_keeps_review_evidence(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "Code.java").write_text(
        "public class Code { public int next(char c) { return c + 1; } }"
    )
    out = tmp_path / "out"
    dashboard = tmp_path / "dashboard.html"
    args = [
        "translate",
        str(source),
        "-o",
        str(out),
        "--no-llm",
        "--incremental",
        "--dashboard",
        str(dashboard),
        "--validation-tier",
        "syntax",
    ]
    runner = CliRunner()
    first = json.loads(runner.invoke(app, [*args, "--json"]).output)["files"][0]
    assert first["semantic_warnings"]
    second = json.loads(runner.invoke(app, [*args, "--json"]).output)["files"][0]
    assert second == {**first, "skipped": True}
    assert "warnings=1" in runner.invoke(app, args).output
    assert '"semantic_warning_count": 1' in dashboard.read_text()
    state = out / ".j2py-state.json"
    data = json.loads(state.read_text())
    del data["files"]["Code.java"]["evidence"]
    state.write_text(json.dumps(data))
    assert "1 re-translated" in runner.invoke(app, args).output


@pytest.mark.parametrize("change", ["delete", "rename", "package"])
@pytest.mark.parametrize("edited", [True, False])
def test_stale_output_policy(tmp_path: Path, change: str, edited: bool) -> None:
    source = tmp_path / "src"
    source.mkdir()
    java = source / "Old.java"
    java.write_text("public class Old {}")
    output = tmp_path / "out"
    runner = CliRunner()
    args = [
        "translate",
        str(source),
        "-o",
        str(output),
        "--incremental",
        "--no-llm",
        "--no-validate",
        "--json",
    ]
    assert runner.invoke(app, args).exit_code == 0
    old = output / "Old.py"
    untracked = output / "Other.py"
    untracked.write_text("# mine")
    if edited:
        old.write_text("# reviewed")
    if change == "package":
        java.write_text("package moved; public class Old {}")
    else:
        java.unlink()
        if change == "rename":
            (source / "New.java").write_text("public class New {}")
    state = output / ".j2py-state.json"
    before = state.read_bytes()
    preview = runner.invoke(app, [*args, "--dry-run"])
    assert json.loads(preview.output)["stale_outputs"] == {
        "Old.py": "edited" if edited else "clean"
    }
    assert state.read_bytes() == before
    assert runner.invoke(app, args).exit_code == 0
    assert old.exists()
    if change != "delete":
        assert (output / ("New.py" if change == "rename" else "moved/Old.py")).is_file()
    assert runner.invoke(app, [*args, "--remove-stale", "Other.py"]).exit_code == 1
    result = runner.invoke(app, [*args, "--remove-stale", "Old.py"])
    if edited:
        assert result.exit_code == 1
        assert old.read_text() == "# reviewed"
    else:
        assert result.exit_code == 0
        assert not old.exists()
    assert untracked.read_text() == "# mine"


def test_stale_case_only_rename_and_live_alias(tmp_path: Path) -> None:
    from j2py.state import stale_outputs, state_path

    old = tmp_path / "Old.py"
    old.write_text("original")
    state_path(tmp_path).write_text(json.dumps({"stale_outputs": {"Old.py": "original"}}))
    new = tmp_path / "old.py"
    if new.exists():
        assert not stale_outputs(tmp_path, {new})
    else:
        new.write_text("new")
        assert stale_outputs(tmp_path, {new}) == {"Old.py": "original"}
    alias = tmp_path / "alias.py"
    alias.hardlink_to(old)
    assert not stale_outputs(tmp_path, {alias})
