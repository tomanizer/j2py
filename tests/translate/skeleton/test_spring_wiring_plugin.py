"""Tests for Spring wiring metadata plugin emission."""

from __future__ import annotations

import json
from pathlib import Path

import j2py.pipeline as pipeline
from j2py.config.loader import ConfigLoader
from j2py.framework_plugins.spring import SpringWiringPlugin
from j2py.pipeline import translate_file
from j2py.wire.loader import load_wiring_sidecars
from tests.translate.skeleton.helpers import (
    CFG,
    FIXTURES,
    assert_module_executes,
    translate_source_with_diagnostics,
)


def _spring_cfg():
    return CFG.model_copy(
        update={
            "annotation_map_preset": "spring",
            "framework_plugins": [SpringWiringPlugin()],
            "emit_wiring_metadata": True,
        },
    )


def _metadata_by_kind(source: str):
    result = translate_source_with_diagnostics(source, cfg=_spring_cfg())
    return result, {
        (record.kind, record.java_name): record.metadata["spring"]
        for record in result.diagnostics.framework_metadata
    }


def test_python_config_loads_spring_wiring_plugin() -> None:
    cfg = (
        ConfigLoader()
        .add_defaults()
        .add_file(FIXTURES / "framework" / "spring_wiring_plugin_config.py")
        .build()
    )

    assert cfg.annotation_map_preset == "spring"
    assert cfg.emit_wiring_metadata is True
    assert len(cfg.framework_plugins) == 1
    assert isinstance(cfg.framework_plugins[0], SpringWiringPlugin)


def test_controller_class_emits_role_and_router_prefix_metadata() -> None:
    result, metadata = _metadata_by_kind(
        """
        @interface RestController {}
        @interface RequestMapping {
            String value();
        }

        @RestController
        @RequestMapping("/owners")
        public class OwnerController {
        }
        """,
    )

    assert metadata[("class", "OwnerController")] == {
        "profile_version": 1,
        "role": "controller",
        "component_name": "ownerController",
        "router_prefix": "/owners",
    }
    assert "@rest_controller" in result.source
    assert '@request_mapping("/owners")' in result.source
    assert "# @RestController" not in result.source
    assert_module_executes(result.source)


def test_component_name_uses_spring_decapitalize_rules() -> None:
    _result, metadata = _metadata_by_kind(
        """
        @interface Service {}
        @interface Component { String value(); }

        @Service
        public class URLService {
        }

        @Component("explicitName")
        public class NamedComponent {
        }
        """,
    )

    assert metadata[("class", "URLService")]["component_name"] == "URLService"
    assert metadata[("class", "NamedComponent")]["component_name"] == "explicitName"


def test_http_method_annotations_emit_route_metadata() -> None:
    _result, metadata = _metadata_by_kind(
        """
        @interface GetMapping { String value(); }
        @interface PostMapping { String value(); }
        @interface PutMapping { String value(); }
        @interface DeleteMapping { String value(); }
        @interface RequestMapping {
            String value();
            RequestMethod method() default RequestMethod.GET;
        }
        enum RequestMethod { GET }

        public class OwnerController {
            @GetMapping("/{ownerId}")
            public String findOwner() { return "ok"; }

            @PostMapping("")
            public String createOwner() { return "ok"; }

            @PutMapping("/{ownerId}")
            public String updateOwner() { return "ok"; }

            @DeleteMapping("/{ownerId}")
            public void deleteOwner() {}

            @RequestMapping(value = "/search", method = RequestMethod.GET)
            public String searchOwners() { return "ok"; }

            @RequestMapping("/any")
            public String anyOwners() { return "ok"; }
        }
        """,
    )

    assert metadata[("method", "findOwner")]["route"]["http_method"] == "GET"
    assert metadata[("method", "findOwner")]["route"]["path"] == "/{owner_id}"
    assert metadata[("method", "createOwner")]["route"]["http_method"] == "POST"
    assert metadata[("method", "createOwner")]["route"]["path"] == ""
    assert metadata[("method", "updateOwner")]["route"]["http_method"] == "PUT"
    assert metadata[("method", "deleteOwner")]["route"]["http_method"] == "DELETE"
    assert metadata[("method", "searchOwners")]["route"]["http_method"] == "GET"
    assert metadata[("method", "searchOwners")]["route"]["path"] == "/search"
    assert metadata[("method", "anyOwners")]["route"]["http_method"] == "REQUEST"


def test_route_parameters_request_body_and_response_status_are_metadata() -> None:
    result, metadata = _metadata_by_kind(
        """
        @interface PostMapping { String value(); }
        @interface ResponseStatus { HttpStatus value(); }
        @interface PathVariable { String value(); }
        @interface RequestParam {
            String value();
            boolean required() default true;
        }
        @interface RequestBody {}
        enum HttpStatus { CREATED }
        class Owner {}
        class OwnerForm {}

        public class OwnerController {
            @PostMapping("/{ownerId:[0-9]+}")
            @ResponseStatus(HttpStatus.UNPROCESSABLE_ENTITY)
            public Owner createOwner(
                @PathVariable("ownerId") int ownerId,
                @RequestParam(value = "lastName", required = Boolean.FALSE) String lastName,
                @RequestBody OwnerForm form,
                String sort
            ) {
                return null;
            }
        }
        """,
    )

    route = metadata[("method", "createOwner")]["route"]
    assert route["path"] == "/{owner_id:[0-9]+}"
    assert route["status_code"] == 422
    assert route["parameters"] == [
        {
            "name": "owner_id",
            "java_name": "ownerId",
            "source": "path",
            "python_type": "int",
            "required": True,
        },
        {
            "name": "last_name",
            "java_name": "lastName",
            "source": "query",
            "python_type": "str",
            "required": False,
        },
        {
            "name": "sort",
            "java_name": "sort",
            "source": "unknown",
            "python_type": "str",
            "required": True,
        },
    ]
    assert route["request_body"] == {
        "name": "form",
        "java_name": "form",
        "python_type": "OwnerForm",
        "required": True,
    }
    assert "@response_status(422)" in result.source


def test_autowired_field_injection_emits_metadata_and_init_param() -> None:
    result, metadata = _metadata_by_kind(
        """
        @interface Autowired {}
        @interface Qualifier { String value(); }
        interface OwnerService {}

        public class OwnerController {
            @Autowired
            @Qualifier("ownerService")
            private OwnerService ownerService;
        }
        """,
    )

    assert metadata[("field", "ownerService")] == {
        "profile_version": 1,
        "inject": {
            "name": "owner_service",
            "java_name": "ownerService",
            "type": "OwnerService",
            "source": "field",
            "required": True,
            "qualifier": "ownerService",
        },
    }
    assert "def __init__(self, owner_service: OwnerService) -> None:" in result.source
    assert "# @Autowired" in result.source
    assert '# @Qualifier("ownerService")' in result.source


def test_qualifier_without_autowired_does_not_claim_field() -> None:
    result = translate_source_with_diagnostics(
        """
        @interface Qualifier { String value(); }
        interface OwnerService {}

        public class OwnerController {
            @Qualifier("ownerService")
            private OwnerService ownerService;
        }
        """,
        cfg=_spring_cfg(),
    )

    assert result.diagnostics.framework_metadata == []
    assert "# @Qualifier" in result.source


def test_jdbc_bean_methods_emit_topology_metadata_and_boundary_warning() -> None:
    result = translate_source_with_diagnostics(
        """
        @interface Bean {
            String value() default "";
        }

        interface DataSource {}
        interface JdbcTemplate {}
        interface Environment {}

        class DataSourceBuilder {
            static DataSourceBuilder create() { return new DataSourceBuilder(); }
            DataSourceBuilder url(String url) { return this; }
            DataSourceBuilder username(String username) { return this; }
            DataSource build() { return null; }
        }

        public class JdbcConfig {
            private Environment env;

            @Bean
            public DataSource dataSource() {
                return DataSourceBuilder.create()
                    .url(env.getProperty("app.datasource.url"))
                    .username(env.getProperty("app.datasource.username"))
                    .build();
            }

            @Bean("jdbcTemplate")
            public JdbcTemplate jdbcTemplate(DataSource dataSource) {
                return new JdbcTemplate(dataSource);
            }
        }
        """,
        cfg=_spring_cfg(),
    )

    metadata = {
        (record.kind, record.java_name): record.metadata["spring"]["jdbc_bean"]
        for record in result.diagnostics.framework_metadata
        if "jdbc_bean" in record.metadata["spring"]
    }

    data_source = metadata[("method", "dataSource")]
    assert data_source["name"] == "dataSource"
    assert data_source["python_name"] == "data_source"
    assert data_source["java_type"] == "DataSource"
    assert data_source["python_type"] == "DataSource"
    assert data_source["source_location"]["line"] > 0
    assert data_source["dependencies"] == []
    assert {prop["target"]: prop["key"] for prop in data_source["properties"]} == {
        "url": "app.datasource.url",
        "username": "app.datasource.username",
    }
    assert any(call["name"] == "build" for call in data_source["method_calls"])

    jdbc_template = metadata[("method", "jdbcTemplate")]
    assert jdbc_template["name"] == "jdbcTemplate"
    assert jdbc_template["python_name"] == "jdbc_template"
    assert jdbc_template["dependencies"] == [
        {
            "name": "data_source",
            "java_name": "dataSource",
            "type": "DataSource",
            "java_type": "DataSource",
            "source": "parameter",
        },
    ]
    assert jdbc_template["constructor_args"] == [
        {
            "type": "JdbcTemplate",
            "arguments": [{"kind": "identifier", "value": "data_source"}],
        },
    ]
    assert any(
        warning.category == "spring-jdbc-boundary"
        and "wire an equivalent SQLAlchemy Engine, Connection, or Session" in warning.reason
        for warning in result.diagnostics.warnings
    )
    assert "# @Bean" in result.source


def test_general_bean_methods_emit_definition_metadata_without_jdbc_claim() -> None:
    result = translate_source_with_diagnostics(
        """
        @interface Bean {
            String value() default "";
            String name() default "";
            String initMethod() default "";
            String destroyMethod() default "";
        }
        @interface Primary {}
        @interface Lazy { boolean value() default true; }
        @interface Qualifier { String value(); }

        interface OwnerRepository {}
        class OwnerService {
            OwnerService(OwnerRepository ownerRepository, String mode) {}
        }
        class AuditClientFactory {
            static AuditClient create(OwnerRepository ownerRepository) { return null; }
        }
        class AuditClient {}

        public class AppConfig {
            @Bean(name = "ownerService", initMethod = "start", destroyMethod = "stop")
            @Primary
            @Lazy(false)
            @Qualifier("owner")
            public OwnerService ownerService(OwnerRepository ownerRepository) {
                return new OwnerService(ownerRepository, "primary");
            }

            @Bean
            public AuditClient auditClient(OwnerRepository ownerRepository) {
                return AuditClientFactory.create(ownerRepository);
            }
        }
        """,
        cfg=_spring_cfg(),
    )

    beans = {
        record.java_name: record.metadata["spring"]["bean"]
        for record in result.diagnostics.framework_metadata
        if "bean" in record.metadata["spring"]
    }
    assert set(beans) == {"ownerService", "auditClient"}
    owner_service = beans["ownerService"]
    assert owner_service["name"] == "ownerService"
    assert owner_service["java_name"] == "ownerService"
    assert owner_service["python_name"] == "owner_service"
    assert owner_service["java_type"] == "OwnerService"
    assert owner_service["python_type"] == "OwnerService"
    assert owner_service["source_location"]["line"] > 0
    assert owner_service["dependencies"] == [
        {
            "name": "owner_repository",
            "java_name": "ownerRepository",
            "type": "OwnerRepository",
            "java_type": "OwnerRepository",
            "source": "parameter",
        },
    ]
    assert owner_service["constructor_args"] == [
        {
            "type": "OwnerService",
            "arguments": [
                {"kind": "identifier", "value": "owner_repository"},
                {"kind": "string", "value": "primary"},
            ],
        },
    ]
    assert owner_service["factory_methods"] == []
    assert owner_service["qualifier"] == "owner"
    assert owner_service["primary"] is True
    assert owner_service["lazy"] is False
    assert owner_service["init_method"] == "start"
    assert owner_service["destroy_method"] == "stop"
    assert owner_service["unsupported"] == []

    audit_client = beans["auditClient"]
    assert audit_client["name"] == "auditClient"
    assert audit_client["factory_methods"] == [
        {"name": "create", "arguments": [{"kind": "identifier", "value": "owner_repository"}]},
    ]
    assert "jdbc_bean" not in next(
        record.metadata["spring"]
        for record in result.diagnostics.framework_metadata
        if record.java_name == "ownerService"
    )


def test_spring_wiring_plugin_writes_real_sidecar_payload(tmp_path: Path) -> None:
    fixture = FIXTURES / "java" / "SpringWiringController.java"
    output = tmp_path / "spring_wiring_controller.py"
    result = translate_file(fixture, cfg=_spring_cfg(), use_llm=False, validate=False)
    result.output_path = output

    sidecar = pipeline.write_wiring_metadata_sidecar(result)

    assert sidecar is not None
    assert sidecar == output.with_suffix(".wiring.json")
    assert_module_executes(result.python_source)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    elements = payload["elements"]
    assert payload["schema_version"] == 1
    assert all(set(element["metadata"]) == {"spring"} for element in elements)

    class_element = next(element for element in elements if element["kind"] == "class")
    assert class_element["plugin"] == "spring-wiring"
    assert class_element["metadata"]["spring"]["role"] == "controller"
    assert class_element["metadata"]["spring"]["router_prefix"] == "/owners"

    field_element = next(element for element in elements if element["kind"] == "field")
    assert field_element["metadata"]["spring"]["inject"]["name"] == "owner_service"
    assert field_element["metadata"]["spring"]["inject"]["qualifier"] == "ownerService"

    route_elements = {
        element["java_name"]: element["metadata"]["spring"]["route"]
        for element in elements
        if element["kind"] == "method"
    }
    assert route_elements["findOwner"]["path"] == "/{owner_id}"
    assert route_elements["findOwner"]["parameters"][0]["source"] == "path"
    assert route_elements["findOwner"]["parameters"][1]["source"] == "query"
    assert route_elements["createOwner"]["status_code"] == 201
    assert route_elements["createOwner"]["request_body"]["python_type"] == "OwnerForm"
    assert route_elements["updateOwner"]["request_body"]["name"] == "form"
    assert route_elements["deleteOwner"]["http_method"] == "DELETE"


def test_spring_wiring_sidecar_round_trips_through_wire_loader(tmp_path: Path) -> None:
    fixture = FIXTURES / "java" / "SpringWiringController.java"
    output = tmp_path / "spring_wiring_controller.py"
    result = translate_file(fixture, cfg=_spring_cfg(), use_llm=False, validate=False)
    result.output_path = output

    sidecar = pipeline.write_wiring_metadata_sidecar(result)

    assert sidecar is not None
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    loaded = load_wiring_sidecars(tmp_path)

    assert loaded.diagnostics == []
    assert len(loaded.sidecars) == 1
    assert loaded.sidecars[0].model_dump(mode="json") == payload
    assert loaded.sidecars[0].elements[0].spring["role"] == "controller"


def test_spring_jdbc_configuration_writes_real_sidecar_payload(tmp_path: Path) -> None:
    fixture = FIXTURES / "java" / "SpringJdbcConfiguration.java"
    output = tmp_path / "spring_jdbc_configuration.py"
    result = translate_file(fixture, cfg=_spring_cfg(), use_llm=False, validate=False)
    result.output_path = output

    sidecar = pipeline.write_wiring_metadata_sidecar(result)

    assert sidecar is not None
    assert sidecar == output.with_suffix(".wiring.json")
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    elements = payload["elements"]
    class_element = next(element for element in elements if element["kind"] == "class")
    assert class_element["metadata"]["spring"]["role"] == "configuration"

    jdbc_beans = {
        element["java_name"]: element["metadata"]["spring"]["jdbc_bean"]
        for element in elements
        if "jdbc_bean" in element["metadata"]["spring"]
    }
    beans = {
        element["java_name"]: element["metadata"]["spring"]["bean"]
        for element in elements
        if "bean" in element["metadata"]["spring"]
    }
    assert set(jdbc_beans) == {
        "dataSource",
        "jdbcTemplate",
        "namedParameterJdbcTemplate",
        "transactionManager",
    }
    assert set(beans) == set(jdbc_beans)
    assert beans["jdbcTemplate"]["name"] == "jdbcTemplate"
    assert beans["jdbcTemplate"]["dependencies"][0]["name"] == "data_source"
    assert beans["jdbcTemplate"]["unsupported"] == []
    assert jdbc_beans["dataSource"]["python_name"] == "data_source"
    assert {prop["target"]: prop["key"] for prop in jdbc_beans["dataSource"]["properties"]} == {
        "url": "app.datasource.url",
        "username": "app.datasource.username",
        "driver": "app.datasource.driver-class-name",
    }
    assert jdbc_beans["jdbcTemplate"]["dependencies"][0]["name"] == "data_source"
    assert jdbc_beans["namedParameterJdbcTemplate"]["dependencies"][0]["type"] == "JdbcTemplate"
    assert jdbc_beans["transactionManager"]["constructor_args"][0]["type"] == (
        "DataSourceTransactionManager"
    )
    assert all(bean["source_location"]["line"] > 0 for bean in jdbc_beans.values())


def test_spring_jdbc_migration_smoke_fixture_links_beans_to_sqlalchemy_scaffold(
    tmp_path: Path,
) -> None:
    fixture = FIXTURES / "java" / "SpringJdbcMigrationSmoke.java"
    output = tmp_path / "spring_jdbc_migration_smoke.py"
    result = translate_file(fixture, cfg=_spring_cfg(), use_llm=False, validate=False)
    result.output_path = output

    sidecar = pipeline.write_wiring_metadata_sidecar(result)

    assert sidecar is not None
    assert "from sqlalchemy import text" in result.python_source
    assert "class JdbcTemplate(Protocol):" in result.python_source
    assert (
        "self.jdbc_template_connection.execute("
        "text('update owners set first_name = :p1 where id = :p2'), "
        "{'p1': first_name, 'p2': id_}).rowcount"
    ) in result.python_source
    assert (
        "self.jdbc_template_connection.execute("
        "text('select first_name from owners where id = :p1'), "
        "{'p1': id_}).scalar_one()"
    ) in result.python_source

    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    jdbc_beans = {
        element["java_name"]: element["metadata"]["spring"]["jdbc_bean"]
        for element in payload["elements"]
        if "jdbc_bean" in element["metadata"]["spring"]
    }
    assert set(jdbc_beans) == {"dataSource", "jdbcTemplate", "transactionManager"}
    assert {prop["target"]: prop["key"] for prop in jdbc_beans["dataSource"]["properties"]} == {
        "url": "app.datasource.url",
        "username": "app.datasource.username",
    }
    assert jdbc_beans["jdbcTemplate"]["dependencies"][0]["name"] == "data_source"
    assert jdbc_beans["transactionManager"]["dependencies"][0]["name"] == "data_source"


def test_petclinic_owner_controller_fixture_emits_wiring_contract(tmp_path: Path) -> None:
    fixture = FIXTURES / "java" / "PetClinicOwnerController.java"
    output = tmp_path / "owner_controller.py"
    result = translate_file(fixture, cfg=_spring_cfg(), use_llm=False, validate=False)
    result.output_path = output

    sidecar = pipeline.write_wiring_metadata_sidecar(result)

    assert sidecar is not None
    assert sidecar == output.with_suffix(".wiring.json")
    assert_module_executes(result.python_source)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    elements = payload["elements"]
    assert payload["schema_version"] == 1
    assert set(payload) == {"elements", "output", "schema_version", "source"}
    assert all(set(element["metadata"]) == {"spring"} for element in elements)

    class_element = next(
        element
        for element in elements
        if element["kind"] == "class" and element["java_name"] == "OwnerController"
    )
    assert class_element["plugin"] == "spring-wiring"
    assert class_element["metadata"]["spring"]["role"] == "controller"
    assert class_element["metadata"]["spring"]["router_prefix"] == "/owners"

    field_element = next(
        element
        for element in elements
        if element["kind"] == "field" and element["java_name"] == "ownerRepository"
    )
    assert field_element["metadata"]["spring"]["inject"] == {
        "name": "owner_repository",
        "java_name": "ownerRepository",
        "type": "OwnerRepository",
        "source": "field",
        "required": True,
        "qualifier": None,
    }

    routes = {
        element["java_name"]: element["metadata"]["spring"]["route"]
        for element in elements
        if element["kind"] == "method"
    }
    assert routes["findOwners"] == {
        "http_method": "GET",
        "path": "",
        "handler": "find_owners",
        "status_code": 200,
        "parameters": [
            {
                "name": "last_name",
                "java_name": "lastName",
                "source": "query",
                "python_type": "str",
                "required": False,
            },
        ],
        "request_body": None,
    }
    assert routes["findOwner"]["http_method"] == "GET"
    assert routes["findOwner"]["path"] == "/{owner_id}"
    assert routes["findOwner"]["parameters"] == [
        {
            "name": "owner_id",
            "java_name": "ownerId",
            "source": "path",
            "python_type": "int",
            "required": True,
        },
    ]
    assert routes["createOwner"]["http_method"] == "POST"
    assert routes["createOwner"]["path"] == ""
    assert routes["createOwner"]["status_code"] == 201
    assert routes["createOwner"]["request_body"] == {
        "name": "request",
        "java_name": "request",
        "python_type": "OwnerRequest",
        "required": True,
    }
