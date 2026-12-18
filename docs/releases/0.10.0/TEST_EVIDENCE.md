# 0.10.0 test inventory

Use `make release-check` to repeat the release gate. The implementation baseline is ad0fee5. Local performance measurements use the same revision with candidate metadata.

| Claim | Evidence |
|---|---|
| Incremental safety, invalidation and retained diagnostics | `tests/test_pipeline.py`, `tests/cli/test_main.py` and [the migration safety epic](https://github.com/tomanizer/j2py/issues/850) |
| Signed operations, nulls, UTF-16 and bounds | `tests/targets/test_translation_targets.py` executes the translated Probe fixture. `tests/translate/test_rule_layer_known_gaps.py` covers additional boundary inputs. |
| Generated structure and behavioural checks | `tests/translate/skeleton/`, `tests/equivalence/` and the Java/Python behaviour corpus |
| Review and reporting | `tests/test_doctor.py` and `tests/test_sarif.py` |
| Spring scaffolding | `tests/integration/test_petclinic_smoke.py` and `tests/wire/test_fastapi_target.py` |
| JDBC mapping and explicit boundaries | `tests/translate/test_jdbc_sqlalchemy_calls.py`, `tests/translate/test_jdbc_row_mapper.py`, `tests/translate/test_platform_imports.py::test_raw_jdbc_fixture_preserves_boundaries_without_java_imports` and `tests/fixtures/java/RawJdbcBoundary.java` |
| Distribution dependencies | `tests/packaging/test_pyproject_dependencies.py` |

The default pytest configuration in `pyproject.toml` excludes `live_llm`. The provider exercise in `tests/llm/test_e2e_llm.py` is explicitly marked `live_llm`. Catalog checks establish default model availability only.
