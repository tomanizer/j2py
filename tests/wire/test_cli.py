"""CLI smoke tests for j2py-wire."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from j2py.wire.cli import app


def test_j2py_wire_list_empty_directory_exits_zero(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["list", str(tmp_path)])

    assert result.exit_code == 0
    assert "No wiring sidecars found" in result.output


def test_j2py_wire_list_reports_sidecars_and_elements(tmp_path: Path) -> None:
    sidecar = tmp_path / "nested" / "owner_controller.wiring.json"
    sidecar.parent.mkdir()
    sidecar.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": "src/OwnerController.java",
                "output": "translated/owner_controller.py",
                "elements": [
                    {
                        "plugin": "spring-wiring",
                        "kind": "class",
                        "java_name": "OwnerController",
                        "python_name": "OwnerController",
                        "annotations": [],
                        "metadata": {
                            "spring": {
                                "profile_version": 1,
                                "role": "controller",
                            },
                        },
                    },
                    {
                        "plugin": "spring-wiring",
                        "kind": "method",
                        "java_name": "findOwner",
                        "python_name": "find_owner",
                        "annotations": [],
                        "metadata": {},
                    },
                ],
            },
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(app, ["list", str(tmp_path)])

    assert result.exit_code == 0
    assert "Found 1 wiring sidecar(s) with 2 element(s)." in result.output
    assert "translated/owner_controller.py: 2 element(s)" in result.output
    assert "Spring metadata elements: 1" in result.output


def test_j2py_wire_list_reports_malformed_sidecar(tmp_path: Path) -> None:
    (tmp_path / "bad.wiring.json").write_text("{", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(app, ["list", str(tmp_path)])

    assert result.exit_code == 2
    assert "malformed JSON" in result.output


def test_j2py_wire_ingest_clean_run_exits_zero(tmp_path: Path) -> None:
    xml = tmp_path / "beans.xml"
    xml.write_text(
        '<beans><bean id="ownerService" class="com.example.OwnerService"/></beans>',
        encoding="utf-8",
    )
    output = tmp_path / "translated"
    runner = CliRunner()

    result = runner.invoke(app, ["ingest", str(xml), "--output", str(output)])

    assert result.exit_code == 0
    assert "wrote" in result.output
    assert (output / "beans.wiring.json").exists()


def test_j2py_wire_ingest_warning_run_exits_one_and_writes_sidecar(tmp_path: Path) -> None:
    xml = tmp_path / "beans.xml"
    xml.write_text(
        '<beans profile="dev"><bean id="ownerService" class="com.example.OwnerService"/></beans>',
        encoding="utf-8",
    )
    output = tmp_path / "translated"
    runner = CliRunner()

    result = runner.invoke(app, ["ingest", str(xml), "--output", str(output)])

    assert result.exit_code == 1
    assert "profile='dev'" in result.output
    assert (output / "beans.wiring.json").exists()


def test_j2py_wire_ingest_error_run_exits_two(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["ingest", str(tmp_path / "missing.xml"), "--output", str(tmp_path / "translated")],
    )

    assert result.exit_code == 2
    assert "Cannot read file" in result.output


def test_j2py_wire_generate_fastapi_writes_router_and_app(tmp_path: Path) -> None:
    translated = tmp_path / "translated"
    translated.mkdir()
    module = translated / "owner_controller.py"
    module.write_text("class OwnerController:\n    pass\n", encoding="utf-8")
    module.with_suffix(".wiring.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": "OwnerController.java",
                "output": str(module),
                "elements": [
                    {
                        "plugin": "spring-wiring",
                        "kind": "class",
                        "java_name": "OwnerController",
                        "python_name": "OwnerController",
                        "annotations": [],
                        "metadata": {
                            "spring": {
                                "profile_version": 1,
                                "role": "controller",
                                "router_prefix": "/owners",
                            },
                        },
                    },
                ],
            },
        ),
        encoding="utf-8",
    )
    output = tmp_path / "wiring"
    runner = CliRunner()

    result = runner.invoke(
        app,
        ["generate", str(translated), "--target", "fastapi", "--output", str(output)],
    )

    assert result.exit_code == 0
    assert "generated" in result.output
    assert (output / "owner_controller_wiring.py").exists()
    assert (output / "app_wiring.py").exists()


def test_j2py_wire_validate_clean_run_exits_zero(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["validate", str(tmp_path), "--format", "json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == {"errors": 0, "findings": [], "warnings": 0}


def test_j2py_wire_validate_outputs_json_and_warning_exit(tmp_path: Path) -> None:
    translated = tmp_path / "translated"
    translated.mkdir()
    module = translated / "owner_controller.py"
    module.write_text(
        "\n".join(
            [
                "class OwnerRepository:",
                "    def __init__(self, session):",
                "        self.session = session",
                "class OwnerController:",
                "    def __init__(self, owner_repository):",
                "        self.owner_repository = owner_repository",
            ],
        )
        + "\n",
        encoding="utf-8",
    )
    module.with_suffix(".wiring.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": "OwnerController.java",
                "output": str(module),
                "elements": [
                    {
                        "plugin": "spring-wiring",
                        "kind": "class",
                        "java_name": "OwnerController",
                        "python_name": "OwnerController",
                        "annotations": [],
                        "metadata": {
                            "spring": {
                                "profile_version": 1,
                                "role": "controller",
                                "router_prefix": "/owners",
                            },
                        },
                    },
                    {
                        "plugin": "spring-wiring",
                        "kind": "field",
                        "java_name": "ownerRepository",
                        "python_name": "owner_repository",
                        "annotations": [],
                        "metadata": {
                            "spring": {
                                "profile_version": 1,
                                "inject": {
                                    "name": "owner_repository",
                                    "java_name": "ownerRepository",
                                    "type": "OwnerRepository",
                                    "source": "field",
                                    "required": True,
                                    "qualifier": None,
                                },
                            },
                        },
                    },
                ],
            },
        ),
        encoding="utf-8",
    )
    wiring = tmp_path / "wiring"
    runner = CliRunner()
    generated = runner.invoke(
        app,
        ["generate", str(translated), "--output", str(wiring)],
    )
    assert generated.exit_code == 0

    result = runner.invoke(
        app,
        [
            "validate",
            str(translated),
            "--wiring-dir",
            str(wiring),
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["errors"] == 0
    assert payload["warnings"] == 1
    assert payload["findings"][0]["code"] == "missing-session-factory"


def test_j2py_wire_validate_error_run_exits_two(tmp_path: Path) -> None:
    translated = tmp_path / "translated"
    translated.mkdir()
    module = translated / "owner_controller.py"
    module.write_text("class OwnerController:\n    pass\n", encoding="utf-8")
    module.with_suffix(".wiring.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": "OwnerController.java",
                "output": str(module),
                "elements": [
                    {
                        "plugin": "spring-wiring",
                        "kind": "class",
                        "java_name": "OwnerController",
                        "python_name": "OwnerController",
                        "annotations": [],
                        "metadata": {
                            "spring": {
                                "profile_version": 99,
                                "role": "controller",
                                "router_prefix": "/owners",
                            },
                        },
                    },
                ],
            },
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(app, ["validate", str(translated), "--format", "json"])

    assert result.exit_code == 2
    payload = json.loads(result.output)
    assert payload["errors"] >= 1
    assert any(finding["code"] == "spring-profile" for finding in payload["findings"])
