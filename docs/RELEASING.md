# Releasing j2py

## PyPI package name

Publish this project as `j2py-converter`.

The import package and console script remain `j2py`, but the `j2py` PyPI distribution
name is already owned by an unrelated Jupyter notebook converter.

Gemini support is published as the optional `gemini` extra:

```bash
pip install "j2py-converter[gemini]"
```

Keep `google-genai` out of core dependencies so the default install remains the
Anthropic path only; keep the repository `dev` extra able to run live Gemini probes and
harvest workflows.

## Beta/pre-release checklist

1. Verify the release version in `pyproject.toml` and `j2py/__init__.py`.
2. Move changelog entries from `## Unreleased` to the release heading.
3. Create or update `docs/releases/<version>/` for the version being published. Use the
   fixed release-evidence filenames documented in [Release records](releases/README.md),
   then make sure the release notes do not claim more than the release gates prove.
   Regenerate performance evidence with:

   ```bash
   make perf-baseline
   ```

   Copy the generated `corpus-reports/perf/PERFORMANCE_BASELINE.md` into the release
   directory after reviewing the local environment block and timings.
4. Review the built-in LLM default models (ADR 0026):

   ```bash
   make llm-default-check
   ```

   It lists the Anthropic and OpenAI model catalogs (using `ANTHROPIC_API_KEY` or an
   `ant auth login` profile, and `OPENAI_API_KEY`; a provider without credentials is
   skipped) and exits non-zero when a newer
   Sonnet or GPT Sol model than the default exists, or a default has left the catalog.
   Bump `DEFAULT_MODELS` / `DEFAULT_OPENAI_MODEL` in `j2py/llm/client.py` with docs and
   changelog updates, or record why the current default stays.
5. Audit release-facing docs, comments, examples, and generated-output snippets for
   obvious LLM artifacts, inflated marketing language, unexplained generated boilerplate,
   and other wording that does not match maintainer-owned evidence.
6. Run:

   ```bash
   make release-check
   ```

7. Open and merge the release PR.
8. Create a GitHub release tag, for example `v0.7.0`.
9. Confirm PyPI trusted publishing remains configured for:

   - Owner/repository: `tomanizer/j2py`
   - Workflow: `.github/workflows/publish.yml`
   - Environment: `pypi`
   - PyPI project: `j2py-converter`

10. Publish the GitHub release. The `Publish` workflow builds, checks, and uploads the
   wheel/sdist to PyPI.

## Local package checks

`make release-check` runs:

- lock file consistency (`uv lock --check`)
- lint (ruff check + format check)
- strict type check
- normal pytest suite
- future target xfail suite
- Java/Python behavior-equivalence tests
- Spring PetClinic translate -> sidecar -> wire -> FastAPI smoke test
- version consistency (`pyproject.toml` vs `j2py.__version__`)
- import and CLI smoke test
- fresh `dist/` cleanup before building release artifacts
- wheel and sdist build
- sdist hygiene guard that checks the selected project paths and rejects local
  agent state, caches, corpus clones, reports, VS Code build output, VSIX files
  and `node_modules`
- `twine check dist/*.whl dist/*.tar.gz`

Keep the source distribution's [explicit selection](https://hatch.pypa.io/latest/config/build/#explicit-selection)
in `tool.hatch.build.targets.sdist.only-include`. Paths start at the project
root. A bare pattern such as `tests` can also match copies in a local cache.
To check an existing archive without rebuilding or clearing `dist/`, run
`uv run python scripts/packaging/check_sdist_hygiene.py path/to/archive.tar.gz`
from the checkout used to build it. Leave the shared uv cache in place.

The publish workflow runs `make release-test` on Python 3.11 and 3.12 with the `test` and
`spring` extras, then builds and validates distributions once on Python 3.11. Local
`make release-check` also builds the wheel/sdist and runs `twine check`; the publish
workflow keeps that distribution step in a separate `release-dist` job so PyPI upload only
depends on one checked artifact set.

`make release-check` intentionally avoids live LLM calls. It requires the normal local
release prerequisites instead: a synced uv environment, a JDK for `make test-behavior`,
and the optional Spring dependencies used by `make test-spring-smoke`.
