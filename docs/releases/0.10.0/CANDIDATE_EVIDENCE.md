# 0.10.0 candidate evidence

The release candidate uses the implementation at ad0fee5 with 0.10.0 metadata. Run `make release-check` for the release gates. The package checks cover `tests/packaging/test_pyproject_dependencies.py`, archive hygiene and Twine validation of `j2py_converter-0.10.0-py3-none-any.whl` and `j2py_converter-0.10.0.tar.gz`.

## Clean core install smoke

Installed the candidate wheel outside the checkout in a fresh Python 3.11 environment. Verified version 0.10.0, absence of FastAPI and `j2py --help`. Translated Probe.java with incremental mode, no validation and no LLM. Compiled the output and ran the generated code. The mixed string a😀b measured four units and incrementing 2147483647 returned -2147483648.

## Clean Spring extra install smoke

A separate Python 3.11 environment with the spring extra passed `j2py-wire --help`. Translated SpringWiringController, SpringJdbcConfiguration and JdbcTemplateSqlAlchemyScaffold with the wiring plugin. Generated and compiled FastAPI wiring. Validation found zero errors and one expected `missing-session-factory` warning.

Create the GitHub release tag only after the final release PR is green and merged.
