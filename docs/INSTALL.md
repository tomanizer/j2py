# Installation

j2py is published as the beta Python package `j2py-converter`. The import package and
CLI command are both `j2py`.

## User install

Install the latest beta:

```bash
pip install --pre j2py-converter
j2py --help
```

Run a self-contained rule-only smoke translation:

```bash
mkdir -p /tmp/j2py-smoke/src/main/java/demo
cat > /tmp/j2py-smoke/src/main/java/demo/HelloWorld.java <<'JAVA'
package demo;

public class HelloWorld {
    private final String name;

    public HelloWorld(String name) {
        this.name = name;
    }

    public String greeting() {
        return "Hello, " + name;
    }
}
JAVA

j2py translate /tmp/j2py-smoke/src/main/java \
  --output /tmp/j2py-smoke/translated_py \
  --no-llm \
  --no-validate

python -m py_compile /tmp/j2py-smoke/translated_py/demo/HelloWorld.py
```

The generated file lives under `translated_py/demo/` because j2py preserves package
relative paths. `--no-validate` keeps this first smoke independent of the validation
extra; install `j2py-converter[validate]` when you want ruff and mypy checks.

Use extras only when you need the matching feature:

```bash
pip install --pre "j2py-converter[yaml]"      # YAML config files
pip install --pre "j2py-converter[validate]"  # ruff + mypy validation
pip install --pre "j2py-converter[gemini]"    # Gemini LLM provider
pip install --pre "j2py-converter[openai]"    # OpenAI-compatible LLM providers
pip install --pre "j2py-converter[spring]"    # opt-in Spring/FastAPI/SQLAlchemy path
```

The `spring` extra installs FastAPI, HTTPX, SQLAlchemy, and pydantic-settings for
Spring-to-Python migration flows. It does not enable Spring handling by itself. Spring
marker mapping, framework plugins, wiring metadata, and downstream `j2py-wire` commands
remain explicit runtime choices.

After installing the Spring extra, verify the optional runtime imports:

```bash
j2py-wire --help
python -c "import fastapi, sqlalchemy, httpx, pydantic_settings"
```

The base package includes the Anthropic client. LLM translation needs provider
credentials. For Anthropic, either sign in once with the Anthropic CLI, which stores a
profile under `~/.config/anthropic/` that j2py picks up automatically:

```bash
ant auth login
```

or export API keys:

```bash
export ANTHROPIC_API_KEY=...
export GEMINI_API_KEY=...
export OPENAI_API_KEY=...
export OPENAI_BASE_URL=https://openai-compatible.example/v1  # optional
```

An exported `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`) takes precedence over an
`ant auth login` profile, following the Anthropic SDK order. If the key is stale, unset it
to fall back to the profile; `ant auth status` shows which credential is active.

Rule-only translation, `j2py doctor`, and corpus scoreboards do not call live LLM APIs.

## Local development

From a clone:

```bash
uv sync --locked
make check
```

For optional live provider probes or harvest commands, use the dev environment because the
`dev` extra includes optional provider SDKs:

```bash
uv sync --locked --extra dev
```

For local Spring migration work, include the Spring extra explicitly:

```bash
uv sync --locked --extra spring
uv run --extra spring j2py translate src/main/java --config j2py_config.py --output translated_py
```

The Spring workflow usually also runs `j2py-wire` and the optional smoke test:

```bash
uv run --extra spring j2py-wire --help
uv run --extra spring --extra test pytest tests/integration/test_petclinic_smoke.py -m spring_smoke
```

See [Spring conversion](SPRING_CONVERSION.md) for the full translate -> sidecar ->
`j2py-wire` -> FastAPI smoke path.

Fresh worktrees may need to build the project before the first `uv run`. If the local
`uv` cache is cold, that build resolves backend dependencies such as `hatchling` from
PyPI. In network-restricted environments, pre-warm the cache from the main checkout or
run with an approved temporary cache:

```bash
uv sync --locked --extra dev --extra test --extra validate
UV_CACHE_DIR=/private/tmp/j2py-uv-cache uv run --extra test python -c "import j2py"
```

## JDK Requirements

Static `j2py verify`, `j2py doctor` and the ordinary rule-layer tests run
without a JDK. So do reviewed case comparisons and standalone pytest replay.
Install a local JDK with `java` and `javac` on your path for
[trusted JVM reference capture](GETTING_STARTED.md#verify-a-static-method)
or run the behaviour corpus from a checkout.

```bash
make test-behavior
```

## Corpus Checkouts

Dense corpus checks use external Java repositories under `.corpus/`. Clone them once in
the main checkout:

```bash
make corpus-clone-all
```

In git worktrees, reuse the main checkout's corpus directory:

```bash
export J2PY_CORPUS_ROOT=/path/to/main/j2py
make corpus-guava-dense-check
```

Do not reclone corpora in every worktree unless you intentionally want separate
checkouts.

## Common Problems

`Validation: ruff, mypy not installed`

Install the validation extra or run with `--no-validate`:

```bash
pip install --pre "j2py-converter[validate]"
j2py translate SomeClass.java --no-validate
```

`--llm-provider gemini` fails with an install hint

Install the Gemini extra:

```bash
pip install --pre "j2py-converter[gemini]"
```

`--llm-provider openai` fails with an install hint

Install the OpenAI-compatible provider extra:

```bash
pip install --pre "j2py-converter[openai]"
```

`--llm-provider openai` says a model is required

Anthropic, Gemini, and OpenAI's own API have built-in defaults (`claude-sonnet-5-5`,
`gemini-3.5-flash`, and `gpt-6.2-sol`). Other OpenAI-compatible endpoints, selected with
`OPENAI_BASE_URL`, `llm_base_url`, or `--llm-base-url`, do not. Pass the endpoint's model
or deployment ID explicitly:

```bash
j2py translate SomeClass.java --llm-provider openai --model provider-model-id
```

For non-default endpoints, also set `OPENAI_BASE_URL`, `llm_base_url` in config, or
`--llm-base-url` on the command line.

YAML config fails to load

Install the YAML extra:

```bash
pip install --pre "j2py-converter[yaml]"
```

Generated Spring settings or SQLAlchemy modules fail to import

Install the Spring extra in the environment where you import or test generated Spring
outputs:

```bash
pip install --pre "j2py-converter[spring]"
uv sync --locked --extra spring
```

Installing the extra does not change default `j2py translate` behavior. Enable Spring
translation policy explicitly with `annotation_map_preset: spring`, a trusted Python
config that registers framework plugins, and `emit_wiring_metadata = True` when sidecars
are needed.

No `.java` files found

`j2py translate`, `j2py analyze`, and `j2py doctor` expect either one Java file or a
directory tree containing `.java` files.

Corpus check cannot find external source files

Run `make corpus-clone-all` in the main checkout, then set `J2PY_CORPUS_ROOT` in the
worktree before running dense checks.

Fresh worktree benchmark run fails while fetching `hatchling`

This is dependency bootstrap, not a corpus failure. Warm the `uv` cache from the main
checkout with `uv sync --locked --extra dev --extra test --extra validate`, or rerun with
an approved network-capable cache path such as `UV_CACHE_DIR=/private/tmp/j2py-uv-cache`.

`watch` extra seems unused

The current `j2py watch` command polls file hashes and does not require an extra package.
The `watch` optional dependency remains reserved for future watcher implementations.

## Next Steps

- [Getting started](GETTING_STARTED.md)
- [CLI reference](CLI.md)
- [Configuration](CONFIGURATION.md)
- [Spring conversion](SPRING_CONVERSION.md)
- [Corpus scoreboard](CORPUS_SCOREBOARD.md)
