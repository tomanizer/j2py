# j2py 0.9.0 Release Notes

0.9.0 is a beta minor release after 0.8.1. It keeps the same product boundary:
j2py translates Java source into reviewable Python, records deterministic evidence, and
uses explicit sidecars for optional application wiring. It does not become a JVM,
Spring container, JDBC bridge, Hibernate runtime, or automatic full-application migration
tool.

## Headline

j2py 0.9.0 makes `j2py doctor` a command group with dependency-boundary triage: it
indexes project symbols, classifies every import, reads Maven dependency metadata
without running Maven, and reports which extra files a translation slice needs and which
external types need stubs. The release also adds tiered output validation, a
crash-resilience fuzz gate, faster directory scheduling, one versioned wiring sidecar
contract, and a batch of rule-layer correctness fixes found through the benchmark
corpora.

## Upgrade Notes

- **`j2py doctor` now takes a subcommand.** Replace `j2py doctor <path> ...` with
  `j2py doctor assess <path> ...`. The other subcommands are `gate`, `diff`, and
  `advise`. The bare 0.8.1 form now fails with `No such command`.
- `j2py-wire` subcommands share one exit-code contract: `0` clean, `1` warnings only,
  `2` errors. Scripts that treated any non-zero exit as failure should allow `1` where
  warning-only output is acceptable.
- Framework lowering modules moved from `j2py.translate.*` to `j2py.framework_plugins`.
  These modules were internal; code that imported them directly must update imports.
  Public imports, including `j2py.wire.schema`, remain compatible.
- The default Anthropic model is `claude-sonnet-5` (ADR 0026). Pin `model` in
  project config if you need a specific model.
- All other CLI options and `TranslationConfig` fields are additive.

## What Users Get

- **Dependency-boundary triage in `j2py doctor assess`.** New `dependency_registry`,
  `translation_closure`, and `stub_candidates` JSON sections, with matching HTML,
  `doctor diff`, and SARIF output. Closure and stub output is advisory and does not
  change translation. See [Doctor](../../DOCTOR.md) and [SARIF](../../SARIF.md).
- **CI-style doctor gates.** `j2py doctor gate` applies deterministic threshold profiles,
  and `j2py doctor diff --fail-on-regression` compares two assessments.
- **Tiered validation.** `--validation-tier syntax|lint|full` and the
  `validation_tier` / `validation_use_mypy_daemon` config keys trade validation depth
  for speed. See [CLI](../../CLI.md) and [Configuration](../../CONFIGURATION.md).
- **Rule-layer correctness fixes** for defaultless switch expressions, `for`-initializer
  update expressions, comments inside binary expressions, collection allocation-hint
  constructors, quote-bearing character literals, Guava precondition static imports,
  and numeric/map receiver typing.
- **Safer incremental runs.** Files with missing state entries are retranslated instead
  of being reported as perfect-confidence skips.
- **Faster directory translation** through dependency-counting scheduling and parallel
  parse/symbol extraction.
- **One wiring sidecar contract** in `j2py.wiring_contract`, with translator-written
  sidecars round-tripping through the `j2py-wire` loader. See [Wiring](../../WIRING.md).
- **A fifth external case study:** Guava `Strings`. See
  [Guava base Strings](../../CASE_STUDY_GUAVA_BASE_STRINGS.md).

## Evidence Map

The full claim-to-evidence inventory is tracked in
`docs/releases/0.9.0/TEST_EVIDENCE.md`
([0.9.0 release test coverage inventory](TEST_EVIDENCE.md)).

| Claim | Evidence |
|---|---|
| Core CLI workflow | `j2py --help`, [Getting Started](../../GETTING_STARTED.md), [CLI](../../CLI.md) |
| Rule-layer review artifacts | [Output Review](../../OUTPUT_REVIEW.md), `j2py translate --report`, `j2py dashboard`, `j2py compare` |
| Project assessment | `j2py doctor assess --json --html`, [Doctor](../../DOCTOR.md), [SARIF](../../SARIF.md) |
| Translator robustness | `tests/translate/test_crash_resilience.py` |
| Spring sidecars and FastAPI wiring | [Spring Conversion Guide](../../SPRING_CONVERSION.md), `make test-spring-smoke` |
| Additional wiring targets | [Wiring](../../WIRING.md), [Wiring targets](../../developer/WIRING_TARGETS.md), `tests/wire/` |
| External case studies | [java-semver](../../CASE_STUDY_JSEMVER.md), [Commons Text CaseUtils](../../CASE_STUDY_COMMONS_TEXT_CASEUTILS.md), [Commons Codec Hex](../../CASE_STUDY_COMMONS_CODEC_HEX.md), [Commons Lang tuple](../../CASE_STUDY_COMMONS_LANG_TUPLE.md), [Guava base Strings](../../CASE_STUDY_GUAVA_BASE_STRINGS.md) |
| Release gate | `make release-check`, [Releasing](../../RELEASING.md) |

## Start Here

Core install:

```bash
pip install j2py-converter
j2py --help
```

Spring/FastAPI/SQLAlchemy trial install:

```bash
pip install "j2py-converter[spring]"
j2py-wire --help
```

First workflow:

1. Read [Getting Started](../../GETTING_STARTED.md).
2. Run `j2py doctor assess` on the source tree.
3. Translate with `--no-llm` first.
4. Review generated Python, diagnostics, and reports.
5. Add project config only where the target Python runtime policy is explicit.
6. For Spring slices, follow [Spring Conversion Guide](../../SPRING_CONVERSION.md).

## Quality Evidence

Release validation is recorded through:

- `make release-check`
- focused release-record and documentation tests
- case-study and equivalence fixtures that run in the normal release gate; the
  equivalence surface floor records 120 of 152 tracked public methods in Commons Lang
  and Guava as verified against literal oracles
- committed dense corpus baselines for Guava, Commons Lang, Jackson, Caffeine, and
  Spring, gated against drift in CI
- `docs/releases/0.9.0/PERFORMANCE_BASELINE.md`
  ([0.9.0 performance baseline](PERFORMANCE_BASELINE.md))
- package build and clean-environment install smoke; see
  `docs/releases/0.9.0/CANDIDATE_EVIDENCE.md`
  ([0.9.0 release candidate checklist](CANDIDATE_EVIDENCE.md))

Corpus rule-layer coverage measures how much Java syntax the rule layer handles, not
runtime equivalence. Do not claim broader runtime support than these gates prove.

## Known Limits

- j2py output remains a reviewable migration scaffold. Production correctness still
  requires project tests and human review.
- Runtime equivalence evidence is bounded to the case studies, behavior corpus, and
  literal-oracle equivalence tests listed above.
- Framework behavior is not enabled by default. Spring/FastAPI/SQLAlchemy support
  requires explicit configuration and project-owned runtime wiring.
- `j2py-wire` emits scaffolding and validation findings; it does not own sessions,
  credentials, auth, transactions, migrations, deployment, or persistence policy. The
  SQLAlchemy target binds JDBC wrappers to one connection and does not yet model
  multiple datasources.
- JDBC support lowers reviewable call shapes and metadata; it does not provide a native
  JDBC runtime, driver bridge, connection pool, or transaction policy.
- Doctor Maven metadata is read from `pom.xml` only, without dependency resolution;
  property-based versions are recorded as unknown, and Gradle build files are detected
  but their dependency declarations are not parsed.
- Cross-file static imports from libraries that are not part of the translated set are
  emitted as qualified fallbacks with a warning.
- Complex framework behavior remains manual: Spring Security, AOP proxy semantics,
  WebFlux/reactive behavior, full JPA relationship semantics, JPQL, generated keys,
  batch updates, stored procedures, and vendor-specific SQL behavior.
- LLM completion is optional and provider-dependent. Release gates remain useful without
  live LLM calls.

## Release Tone

Use specific evidence-backed wording. Avoid broad claims such as "automatic Spring
migration", "drop-in runtime", "seamless conversion", or "enterprise-ready" unless a
future release adds evidence for those claims.
