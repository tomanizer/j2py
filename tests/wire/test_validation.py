"""Tests for j2py-wire validation checks."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

import j2py.pipeline as pipeline
import j2py.wire.validation as validation_module
from j2py.framework_plugins.spring import SpringWiringPlugin
from j2py.pipeline import translate_file
from j2py.wire.loader import load_wiring_sidecars
from j2py.wire.targets.fastapi import FastAPITarget
from j2py.wire.validation import (
    MissingProviderCheck,
    MissingSessionFactoryCheck,
    OrphanControllerCheck,
    ProviderFunctionCheck,
    RouteHandlerCheck,
    RouteParameterCheck,
    SpringBeanDefinitionCheck,
    SpringProfileCheck,
    UnresolvedImportCheck,
    ValidationContext,
    validate_fastapi_wiring,
    validation_exit_code,
)
from tests.translate.skeleton.helpers import CFG, FIXTURES


def _spring_cfg():
    return CFG.model_copy(
        update={
            "annotation_map_preset": "spring",
            "framework_plugins": [SpringWiringPlugin()],
            "emit_wiring_metadata": True,
        },
    )


def test_validate_real_petclinic_sidecar_reports_only_session_stub(tmp_path: Path) -> None:
    translated_root = tmp_path / "translated"
    translated_root.mkdir()
    output = translated_root / "owner_controller.py"
    fixture = FIXTURES / "java" / "PetClinicOwnerController.java"
    result = translate_file(fixture, cfg=_spring_cfg(), use_llm=False, validate=False)
    result.output_path = output
    output.write_text(result.python_source, encoding="utf-8")
    assert pipeline.write_wiring_metadata_sidecar(result) is not None
    load_result = load_wiring_sidecars(translated_root)
    wiring_dir = tmp_path / "wiring"
    FastAPITarget(translated_root=translated_root).generate(load_result.sidecars, wiring_dir)

    findings = validate_fastapi_wiring(
        ValidationContext(translated_root, wiring_dir, load_result.sidecars),
    )

    assert validation_exit_code(findings) == 1
    assert {finding.code for finding in findings} == {"missing-session-factory"}


def test_spring_profile_check_reports_invalid_profile(tmp_path: Path) -> None:
    context = _context(tmp_path)
    payload = _payload(context.translated_root / "owner_controller.py")
    payload["elements"][0]["metadata"]["spring"]["profile_version"] = 99
    _write_sidecar(context.translated_root, payload)
    context = _loaded_context(context)

    findings = SpringProfileCheck().run(context)

    assert findings
    assert findings[0].severity == "error"
    assert findings[0].code == "spring-profile"


def test_spring_bean_definition_check_reports_duplicate_names(tmp_path: Path) -> None:
    context = _context(tmp_path)
    payload = _payload(context.translated_root / "app_config.py")
    payload["elements"] = [
        _bean_element("ownerService", "owner_service", name="ownerService"),
        _bean_element("duplicateOwnerService", "duplicate_owner_service", name="ownerService"),
    ]
    _write_sidecar(context.translated_root, payload)
    context = _loaded_context(context)

    findings = SpringBeanDefinitionCheck().run(context)

    assert len(findings) == 2
    assert {finding.code for finding in findings} == {"spring-bean"}
    assert {finding.severity for finding in findings} == {"error"}
    assert all(
        "Duplicate Spring bean name 'ownerService'" in finding.message for finding in findings
    )


def test_spring_bean_definition_check_reports_unresolved_dependencies(tmp_path: Path) -> None:
    context = _context(tmp_path)
    payload = _payload(context.translated_root / "app_config.py")
    payload["elements"] = [
        _bean_element(
            "ownerService",
            "owner_service",
            name="ownerService",
            dependencies=[
                {
                    "name": "owner_repository",
                    "java_name": "ownerRepository",
                    "type": "OwnerRepository",
                    "java_type": "OwnerRepository",
                    "source": "parameter",
                },
            ],
        ),
        _component_element("OwnerRepository", "OwnerRepository", component_name="owner_repository"),
    ]
    _write_sidecar(context.translated_root, payload)
    context = _loaded_context(context)

    findings = SpringBeanDefinitionCheck().run(context)

    assert findings == []

    payload["elements"] = [
        _bean_element(
            "ownerService",
            "owner_service",
            name="ownerService",
            dependencies=[
                {
                    "name": "missing_client",
                    "java_name": "missingClient",
                    "type": "MissingClient",
                    "java_type": "MissingClient",
                    "source": "parameter",
                },
            ],
        ),
    ]
    _write_sidecar(context.translated_root, payload)
    context = _loaded_context(context)

    findings = SpringBeanDefinitionCheck().run(context)

    assert len(findings) == 1
    assert findings[0].code == "spring-bean"
    assert findings[0].severity == "warning"
    assert "unresolved provider 'missing_client'" in findings[0].message


def test_spring_bean_definition_check_resolves_camel_case_provider_against_snake_case_dep(
    tmp_path: Path,
) -> None:
    # Provider name is camelCase (Spring default from Java class name);
    # dependency name is snake_case (from _parameter_dependencies / param.py_name).
    # Without normalisation this would always warn as unresolved.
    context = _context(tmp_path)
    payload = _payload(context.translated_root / "app_config.py")
    payload["elements"] = [
        _bean_element(
            "ownerService",
            "owner_service",
            name="ownerService",
            dependencies=[
                {
                    "name": "owner_repository",
                    "java_name": "ownerRepository",
                    "type": "OwnerRepository",
                    "java_type": "OwnerRepository",
                    "source": "parameter",
                },
            ],
        ),
        _component_element("OwnerRepository", "owner_repository", component_name="ownerRepository"),
    ]
    _write_sidecar(context.translated_root, payload)
    context = _loaded_context(context)

    findings = SpringBeanDefinitionCheck().run(context)

    assert findings == [], (
        "camelCase provider 'ownerRepository' should resolve against snake_case "
        "dependency 'owner_repository' after normalisation"
    )


def test_missing_provider_check_reports_injected_dependency_without_provider(
    tmp_path: Path,
) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router.write_text(
        router.read_text(encoding="utf-8").replace("def get_owner_repository", "def missing"),
        encoding="utf-8",
    )

    findings = MissingProviderCheck().run(context)

    assert findings
    assert findings[0].code == "missing-provider"
    assert findings[0].severity == "error"


def test_missing_provider_check_ignores_comment_only_provider_name(
    tmp_path: Path,
) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router.write_text(
        router.read_text(encoding="utf-8").replace(
            "\n\ndef get_owner_repository(session: Session = Depends(get_session)) "
            "-> OwnerRepository:\n    return OwnerRepository(session)\n\n",
            "\n\n# def get_owner_repository(session: Session = Depends(get_session)) "
            "-> OwnerRepository:\n#     return OwnerRepository(session)\n\n",
        ),
        encoding="utf-8",
    )

    findings = MissingProviderCheck().run(context)

    assert findings
    assert findings[0].code == "missing-provider"
    assert "owner_repository" in findings[0].message


def test_missing_provider_check_finds_decorated_multiline_provider(
    tmp_path: Path,
) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router.write_text(
        router.read_text(encoding="utf-8").replace(
            "\n\ndef get_owner_repository(session: Session = Depends(get_session)) "
            "-> OwnerRepository:\n    return OwnerRepository(session)\n\n",
            "\n\n@provider_decorator\n"
            "def get_owner_repository(\n"
            "    session: Session = Depends(get_session),\n"
            ") -> OwnerRepository:\n"
            "    return OwnerRepository(session)\n\n",
        ),
        encoding="utf-8",
    )

    findings = MissingProviderCheck().run(context)

    assert findings == []


def test_validate_fastapi_wiring_reports_single_syntax_error(
    tmp_path: Path,
) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router.write_text("def broken(:\n", encoding="utf-8")

    findings = validate_fastapi_wiring(context)

    assert len(findings) == 1
    assert findings[0].code == "python-syntax"
    assert findings[0].severity == "error"
    assert "not valid Python" in findings[0].message


def test_validation_context_parses_wiring_file_once_per_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router_source = router.read_text(encoding="utf-8")
    real_parse = validation_module.ast.parse
    parsed_sources: list[str] = []

    def counting_parse(source: str, *args: object, **kwargs: object) -> ast.AST:
        parsed_sources.append(source)
        return real_parse(source, *args, **kwargs)

    monkeypatch.setattr(validation_module.ast, "parse", counting_parse)

    validate_fastapi_wiring(context)

    assert parsed_sources.count(router_source) == 1


def test_unresolved_import_check_reports_missing_translated_module(tmp_path: Path) -> None:
    context = _generated_context(tmp_path)
    (context.translated_root / "owner_controller.py").unlink()

    findings = UnresolvedImportCheck().run(context)

    assert findings
    assert findings[0].code == "unresolved-import"
    assert "owner_controller" in findings[0].message


def test_unresolved_import_check_does_not_allow_sqlalchemy_core_by_default(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    context.wiring_dir.mkdir()
    (context.wiring_dir / "manual.py").write_text(
        "from sqlalchemy.engine import Connection\n",
        encoding="utf-8",
    )

    findings = UnresolvedImportCheck().run(context)

    assert findings
    assert findings[0].code == "unresolved-import"
    assert "sqlalchemy.engine" in findings[0].message


def test_unresolved_import_check_honors_explicit_empty_allowlist(tmp_path: Path) -> None:
    context = _context(tmp_path)
    context.wiring_dir.mkdir()
    (context.wiring_dir / "manual.py").write_text(
        "from __future__ import annotations\n",
        encoding="utf-8",
    )

    findings = UnresolvedImportCheck(set()).run(context)

    assert findings
    assert findings[0].code == "unresolved-import"
    assert "__future__" in findings[0].message


def test_route_handler_check_reports_missing_controller_method(tmp_path: Path) -> None:
    context = _generated_context(tmp_path)
    module = context.translated_root / "owner_controller.py"
    module.write_text(module.read_text(encoding="utf-8").replace("def find_owner", "def missing"))

    findings = RouteHandlerCheck().run(context)

    assert findings
    assert findings[0].code == "route-handler"
    assert findings[0].severity == "warning"


def test_route_handler_check_accepts_async_controller_method(tmp_path: Path) -> None:
    context = _generated_context(tmp_path)
    module = context.translated_root / "owner_controller.py"
    module.write_text(
        module.read_text(encoding="utf-8").replace(
            "    def find_owner", "    async def find_owner"
        ),
        encoding="utf-8",
    )

    findings = RouteHandlerCheck().run(context)

    assert findings == []


def test_route_parameter_check_reports_signature_mismatch(tmp_path: Path) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router.write_text(router.read_text(encoding="utf-8").replace("owner_id: int,", ""))

    findings = RouteParameterCheck().run(context)

    assert findings
    assert findings[0].code == "route-parameter"
    assert "owner_id" in findings[0].message


def test_route_parameter_check_accepts_async_route_handler(tmp_path: Path) -> None:
    context = _generated_context(tmp_path)
    router = context.wiring_dir / "owner_controller_wiring.py"
    router.write_text(
        router.read_text(encoding="utf-8").replace("def find_owner(", "async def find_owner("),
        encoding="utf-8",
    )

    findings = RouteParameterCheck().run(context)

    assert findings == []


def test_provider_function_check_skips_missing_providers_file_without_parsing(
    tmp_path: Path,
) -> None:
    context = _generated_context(tmp_path)
    providers_file = context.wiring_dir / validation_module.PROVIDERS_FILENAME
    assert not providers_file.exists()

    findings = ProviderFunctionCheck().run(context)

    assert findings == []
    assert providers_file not in context._python_trees


def test_missing_session_factory_check_reports_stub(tmp_path: Path) -> None:
    context = _generated_context(tmp_path)

    findings = MissingSessionFactoryCheck().run(context)

    assert findings
    assert findings[0].code == "missing-session-factory"


def test_orphan_controller_check_reports_missing_wiring_file(tmp_path: Path) -> None:
    context = _context(tmp_path)
    _write_sidecar(
        context.translated_root,
        _payload(context.translated_root / "owner_controller.py"),
    )
    context = _loaded_context(context)

    findings = OrphanControllerCheck().run(context)

    assert findings
    assert findings[0].code == "orphan-controller"
    assert findings[0].severity == "error"


def _generated_context(tmp_path: Path) -> ValidationContext:
    context = _context(tmp_path)
    _write_translated_module(context.translated_root)
    _write_sidecar(
        context.translated_root,
        _payload(context.translated_root / "owner_controller.py"),
    )
    context = _loaded_context(context)
    FastAPITarget(translated_root=context.translated_root).generate(
        context.sidecars,
        context.wiring_dir,
    )
    return context


def _context(tmp_path: Path) -> ValidationContext:
    translated_root = tmp_path / "translated"
    wiring_dir = tmp_path / "wiring"
    translated_root.mkdir()
    return ValidationContext(translated_root=translated_root, wiring_dir=wiring_dir, sidecars=[])


def _loaded_context(context: ValidationContext) -> ValidationContext:
    load_result = load_wiring_sidecars(context.translated_root)
    assert load_result.diagnostics == []
    return ValidationContext(
        translated_root=context.translated_root,
        wiring_dir=context.wiring_dir,
        sidecars=load_result.sidecars,
    )


def _write_translated_module(translated_root: Path) -> None:
    (translated_root / "owner_controller.py").write_text(
        "\n".join(
            [
                "class OwnerRepository:",
                "    def __init__(self, session):",
                "        self.session = session",
                "",
                "class OwnerRequest:",
                "    pass",
                "",
                "class OwnerController:",
                "    def __init__(self, owner_repository):",
                "        self.owner_repository = owner_repository",
                "    def find_owner(self, owner_id):",
                "        return owner_id",
                "    def create_owner(self, request):",
                "        return request",
            ],
        )
        + "\n",
        encoding="utf-8",
    )


def _write_sidecar(translated_root: Path, payload: dict[str, object]) -> None:
    (translated_root / "owner_controller.wiring.json").write_text(
        json.dumps(payload),
        encoding="utf-8",
    )


def _payload(module: Path) -> dict[str, object]:
    return {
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
            {
                "plugin": "spring-wiring",
                "kind": "method",
                "java_name": "findOwner",
                "python_name": "find_owner",
                "annotations": [],
                "metadata": {
                    "spring": {
                        "profile_version": 1,
                        "route": {
                            "http_method": "GET",
                            "path": "/{owner_id}",
                            "handler": "find_owner",
                            "status_code": 200,
                            "parameters": [
                                {
                                    "name": "owner_id",
                                    "java_name": "ownerId",
                                    "source": "path",
                                    "python_type": "int",
                                    "required": True,
                                },
                            ],
                            "request_body": None,
                        },
                    },
                },
            },
            {
                "plugin": "spring-wiring",
                "kind": "method",
                "java_name": "createOwner",
                "python_name": "create_owner",
                "annotations": [],
                "metadata": {
                    "spring": {
                        "profile_version": 1,
                        "route": {
                            "http_method": "POST",
                            "path": "",
                            "handler": "create_owner",
                            "status_code": 201,
                            "parameters": [],
                            "request_body": {
                                "name": "request",
                                "java_name": "request",
                                "python_type": "OwnerRequest",
                                "required": True,
                            },
                        },
                    },
                },
            },
        ],
    }


def _bean_element(
    java_name: str,
    python_name: str,
    *,
    name: str,
    dependencies: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "plugin": "spring-wiring",
        "kind": "method",
        "java_name": java_name,
        "python_name": python_name,
        "annotations": [],
        "metadata": {
            "spring": {
                "profile_version": 1,
                "bean": {
                    "name": name,
                    "java_name": java_name,
                    "python_name": python_name,
                    "java_type": "OwnerService",
                    "python_type": "OwnerService",
                    "source_location": {
                        "line": 4,
                        "column": 4,
                        "end_line": 6,
                        "end_column": 5,
                    },
                    "dependencies": dependencies or [],
                    "constructor_args": [],
                    "factory_methods": [],
                    "qualifier": None,
                    "primary": False,
                    "lazy": None,
                    "init_method": "",
                    "destroy_method": "",
                    "unsupported": [],
                },
            },
        },
    }


def _component_element(
    java_name: str,
    python_name: str,
    *,
    component_name: str,
) -> dict[str, object]:
    return {
        "plugin": "spring-wiring",
        "kind": "class",
        "java_name": java_name,
        "python_name": python_name,
        "annotations": [],
        "metadata": {
            "spring": {
                "profile_version": 1,
                "role": "repository",
                "component_name": component_name,
            },
        },
    }
