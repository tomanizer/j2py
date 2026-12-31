# Equivalence testing — design and phased plan

To check your own Java, start with the [worked example](GETTING_STARTED.md#verify-a-static-method)
or [verify a file or directory](#verify-a-file-or-directory). Reference capture
and pytest export are opt-in. See [ADR 0014](decisions/0014-equivalence-differential-testing.md)
for the oracle design and [ADR 0029](decisions/0029-method-verification-isolation.md)
for execution limits.

**What is running now.** `tests/equivalence/` is live and runs in `make check` (no JDK,
no LLM). The current surface covers Commons-Lang fixtures (`BooleanUtils`, `CharUtils`,
`NumberUtils`, and focused `StringUtils` literal-oracle checks), Guava `Strings`, plus a
Guava-style `GuavaPrecedenceMath` fixture that exercises the Phase-1 operator-precedence
exit criterion. The harness infrastructure lives in `tests/equivalence/harness.py`
(translate → load → stub) and `tests/equivalence/comparator.py` (normalisation spec —
float approximation, integer overflow semantics, exception mapping). Overloaded methods
that are now backed by deterministic dispatcher behavior are included in the public
surface. Skipped rows are explicit fixture-level exclusions. Use the commands
below for current counts. The [December audit](decisions/AUDIT-2026-12-17.md)
records the baseline. Contract tests without a surface marker do not count
towards exercised signatures.

```bash
make test-equivalence         # just the equivalence gate
make equivalence-report       # equivalence gate + fixture/library-wide surface report
make harvest-equivalence TEST_SOURCE=... TARGET_CLASS=... JAVA_FIXTURE=... WRITE=/tmp/draft.py
make check                    # includes equivalence (along with all other tests)
```

Sections 1–10 record the original design, experiments and fixture metrics.
The [method verification workflow](#method-verification-workflow) describes
the shipped commands and the limits of their evidence.

## 1. Problem and goals

**Problem.** Node coverage and syntax success cannot see silent behavioural bugs.
An earlier translation of Guava `MinMaxPriorityQueue` changed `(oldCapacity + 1) * 2` to
`old_capacity + 1 * 2` (22 → 12) while scoring full coverage, valid syntax, zero
warnings.

**Goal.** A gate that, on real library code, runs translated Python and the original Java
on the same inputs and flags every behavioural divergence — and that runs cheaply enough
to gate every commit.

**Non-goals.**
- Proving equivalence (undecidable). We produce strong, input-bounded evidence.
- Verifying untranslatable surface (reflection, JNI, threads, time, randomness, I/O).
  These are explicitly bucketed and counted, not tested.
- Replacing node-coverage scoreboards. Those stay as **breadth** metrics; this adds the
  **correctness** metric.

## 2. Core principle: the transpiler must not grade its own homework

A unit test is an equivalence check only if its oracle is **independent of j2py**. If the
same transpiler produces both the code under test and the expected value, a single bug can
corrupt both sides and cancel:

```
// Java production:  int grow(int x) { return (x + 1) * 2; }

assertEquals(22,        grow(10));   // literal oracle   → assert grow(10) == 22  → FAILS (bug caught)
assertEquals((x+1)*2,   grow(x));    // expression oracle → x + 1*2 == x + 1*2     → PASSES (bug hidden)
```

Two independence requirements follow:

- **Oracle values come from Java, not from re-transpiled expressions.** Literals are
  already JVM-independent. Computed expecteds must be folded to JVM-captured constants or
  dropped.
- **The assertion/harness layer is a trusted hand-written shim**, deterministic and
  independently tested, never routed through the rule layer or LLM. It is the harness's
  single trust anchor and carries an outsized test burden.

## 3. Architecture — two speeds

```
        ┌──────────────────── ORACLE PASS (slow, needs JDK + corpus build) ─────────────────┐
        │  upstream JUnit suite                                                              │
        │       │ run under Java, instrumented                                               │
        │       ▼                                                                            │
        │  capture: expected constants + (method, args→result) tuples + method coverage      │
        │       │                                                                            │
        │       ▼                                                                            │
        │  golden vectors  ──────────────────────────► committed JSON fixtures               │
        └────────────────────────────────────────────────────────────────────────────────-─┘
                                              │
        ┌───────────────── VERIFICATION PASS (fast, CPython only, every commit) ─────────────┐
        │  harvested test scaffold (j2py) + JUnit→pytest shim (trusted)                       │
        │       │ run against translated Python, asserts use golden constants                 │
        │       ▼                                                                            │
        │  pass / DIVERGENCE  ──────────────────────► equivalence-verified surface metric     │
        └────────────────────────────────────────────────────────────────────────────────-─┘
```

The diagram proposes an instrumented Java suite and automatic fixture refresh.
Current PRs run ordinary literal-oracle pytest without a JVM. The separate
[behaviour corpus](BEHAVIOR_CORPUS.md) needs a JDK. On-demand JVM capture
operates on selected methods, without a nightly refresh.

## 4. Components

| Component | Responsibility | Trust level |
|---|---|---|
| **Test harvester** | Select cleanly-translatable upstream unit tests; classify each by oracle type (literal vs expression) and testability (pure vs excluded). | Normal |
| **JUnit→pytest shim** | Fixed mapping of assertion/lifecycle constructs. Deterministic, hand-written, independently unit-tested, never LLM-routed. | **Trusted (max)** |
| **Oracle runner** | Run the instrumented Java suite; capture expected constants, optional arg→result tuples, and Java method coverage. | Normal |
| **Correspondence manifest** | Emitted by j2py at translation time: `Java FQN + signature → Python module + qualname`. Links oracle to verifier. | Normal |
| **Dependency resolver / stubber** | Make a translated class importable in isolation: translate its dependency closure, or inject stubs for helpers the tested methods don't exercise, and supply any reference the translation left unimported. Surfaced as mandatory by the tracer bullet (§8). | Normal |
| **Comparator / normalizer** | The written equivalence relation: numeric/overflow, collection ordering, exception mapping, null/None. | High |
| **Surface metric** | Compute verified fixture-surface %, library-wide %, and the untestable bucket. | Normal |

## 5. Test tiers and the dropped-expression decision

| Tier | Example | Treatment |
|---|---|---|
| **Literal-oracle** | `assertEquals(3, IntMath.log2(8))` | Translate directly. Oracle is JVM-independent. **Phase 1.** |
| **Expression-oracle** | `assertEquals((x+1)*2, grow(x))` | **Dropped initially.** Build JVM constant-folding *only if* coverage shows important methods unverified (ADR 0014 §5). |
| **Excluded** | needs Mockito / reflection / I/O / threads / time | Not harvested; counted in the untestable bucket. |
| **Fuzzed (additive)** | generated inputs over a pure method | Property-based; oracle = direct Java invocation. Secondary breadth source. |

Rationale for dropping expression-oracle first: it removes the correlated-failure risk
with zero extra infrastructure, and keeps the first verified-surface number honest. The
fold step is demand-driven — we let coverage data, not speculation, justify the cost.

## 6. Semantic traps the comparator must encode

These are real Java↔Python differences; surfacing them is the point of the gate, not a
nuisance. Each is a normalization rule (or a confirmed translation bug):

- **Integer width / overflow** — Java `int`/`long` wrap at 2³¹-1/2⁶³-1; Python ints are
  unbounded. Decide per ADR follow-up whether the comparator models Java modular
  arithmetic or treats every overflow divergence as a j2py bug to fix.
- **Integer division and `%` sign** — already a known rule-layer bug class.
- **char/byte arithmetic, float formatting, NaN.**
- **Unordered collections** — `HashMap`/`HashSet` iteration order differs; compare as
  map/set, not sequence.
- **Exceptions** — compare mapped exception *class* (`IllegalArgumentException` ↔
  `ValueError`) and optionally message, not just return values.
- **null vs None, autoboxing identity, String.hashCode order effects.**

The comparator is a reviewable spec module — it documents what "equivalent" means.

## 7. Phased plan

### Phase 0 — Bridge (cheap, immediate)
Mechanically mine known bug-class patterns (parenthesized arithmetic, compound int-div,
enum/static refs) from the real corpora into the **existing** `tests/fixtures/behavior/`
corpus as small `main`-wrapped programs. No new infrastructure; immediately widens the
runtime gate around classes we already know fail. Bridges to the real harness.

### Phase 1 — Walk: literal-oracle harvest on the pure surface
Target **dependency-light pure utility classes** — the tracer bullet (§8) showed even a
coverage=1.0 class is unimportable until its cross-class dependencies are resolved, and
that Guava's math tests are mostly expression-oracle (`BigInteger` cross-checks), so
**Commons-Lang `CharUtils`/`NumberUtils`/`StringUtils` are better first targets than Guava
math**.

**Done:**
- ✅ Harness infrastructure (`tests/equivalence/harness.py`): `translate_rule_layer`,
  `load_translated_module`, `install_stub_class`, `install_java_lang_stubs`
- ✅ `CharUtils` fixture + 1,622 literal-oracle assertions running in `make check`
- ✅ `equivalence` pytest marker registered and excluded from `behavior`/`live_llm` filter
- ✅ Generalised dependency stubber: `install_stub_class(fqn, name, stub)` replaces the
  hardcoded `install_array_utils_stub_package`; `install_java_lang_stubs()` covers the
  10 module chains needed by `NumberUtils`
- ✅ `NumberUtils` fixture with structural and behavioral literal-oracle assertions
- ✅ Comparator normalization module (`tests/equivalence/comparator.py`): integer overflow
  spec, float approximation helpers, exception mapping helper — independently unit-tested
- ✅ Guava-style operator-precedence fixture: `GuavaPrecedenceMath` catches the
  `(a+b)*c -> a+b*c` regression at the equivalence level with literal-oracle assertions
- ✅ Literal-oracle draft harvester (`tools/harvest/harvest_equivalence_tests.py`),
  with `make harvest-equivalence`, for conservative upstream JUnit-to-pytest draft
  generation against declared static fixture methods
- ✅ CharUtils overload coverage, NumberUtils min/max/isNumber, create-family methods,
  BigDecimal conversions, `createNumber`, plus new BooleanUtils and Guava Strings
  fixture coverage are now represented in the public-surface floor. The current floor is
  a verified fixture surface of **120/152 public signatures**; the paired pinned
  library-wide denominator is **118/11057 public signatures** across the Commons Lang and
  Guava source roots.

**Remaining:**
- Emit the correspondence manifest from the translator (Java FQN → Python qualname map)
  — Phase 2 prerequisite; not blocking current gate

### Phase 2 — Measure and decide on folding
- ✅ Add Java method-coverage capture to the oracle pass.
- ✅ Report verified fixture-surface % per library, the paired library-wide denominator,
  and the untestable bucket.
- **Decision gate:** if coverage shows important methods unverified *because* their tests
  were expression-oracle, build the JVM constant-folding step. Otherwise, don't.

### Phase 3 — Run: scale and golden vectors
- Generalize input handling to value objects/records; expand record-replay across whole
  suites.
- Freeze golden vectors as committed fixtures so the every-commit path is CPython-only.
- Make verified fixture and library-wide surfaces headline scoreboards alongside node
  coverage.
- Add property-based fuzzing as the additive breadth source.

## 8. Tracer-bullet validation (2026-06-14)

Before committing to the harness build, the loop was proven end-to-end by hand on one real
class: Commons-Lang `CharUtils` translated rule-layer-only, with six literal-oracle
assertions hand-ported from `CharUtilsTest.java` and run as pytest.

Under the production config (`add_defaults().build()`) `CharUtils` scores **coverage ≈
0.67**, and *all* of the unhandled third is overload manual-dispatch (`toChar`,
`toIntValue`, … — loud, by-design `NotImplementedError` fallbacks). Crucially, the two
**silent** bugs below live in the *handled* 67% — counted as success, emitted wrong. That
is the whole thesis: handled ≠ correct, and node coverage cannot see it.

**Result: 3 pass / 3 fail.** Correct translations passed (`compare`, `isAscii`,
`isAsciiNumeric`); three real divergences were caught:

| Method | Divergence |
|---|---|
| `isAsciiAlpha` | `NameError` — sibling static methods called as **bare unqualified names** (`is_ascii_alpha_upper(ch)` instead of `CharUtils.is_ascii_alpha_upper(ch)`) |
| `toIntValue` | `NotImplementedError: j2py overload dispatch required` — overload group falls back to a runtime-raising stub |
| `toChar` | same overload-dispatch stub (legitimate where Java types erase to the same Python type; see open question 1) |

**Obstacles the harness must handle (the real payoff — found by doing, not guessing):**

1. **Dependency closure is mandatory.** `CharUtils` will not import without
   `ArrayUtils.setAll`; single-file translation is not runnable in isolation.
2. **Unresolved references are emitted without imports.** The translation referenced
   `array_utils.set_all(...)` but emitted no `import` for it.
3. **Rule-layer-only ≠ importable for real classes — but the cause is dependencies, not
   coverage.** The earlier "needs LLM" conclusion from `StringUtils` was an output-size
   artifact (9.6k LOC exceeds the LLM token budget), not a general truth. `CharUtils`
   imports from rule-layer output alone once its one dependency is stubbed, despite scoring
   only ~0.67 (the unhandled third is all overload manual-dispatch, which does not block
   the non-overloaded tested methods).
4. **Overloaded methods raise at runtime**, so any harvested test hitting one fails on the
   stub, not on logic. Exclude overloaded methods from the first surface or resolve dispatch.

The first manual check translated `CharUtils`, stubbed `ArrayUtils` and ran six
ported assertions. The maintained fixture now lives under `tests/fixtures/equivalence/`.

## 9. Metrics (the new scoreboard)

Per library, per run:
- **Verified fixture surface %** — public methods with at least one passing differential
  test divided by all public Java method signatures in the measured fixture files.
- **Library-wide surface %** — verified non-synthetic fixture methods present in the
  pinned source checkout divided by all public Java method signatures in that library's
  configured source roots.
- **Untestable bucket** — count and reasons (reflection / threads / time / random / I/O).
- **Inputs per method** — count distinct typed inputs and retain the provenance
  of overlapping cases. Repeated inputs add no breadth.
- **Divergences** — keep reproducible cases and link the corresponding issue.

The implemented report publishes both fixture denominators and the library-wide
denominator:

- **Verified fixture public surface %** — public Java method signatures with at least one
  passing literal-oracle pytest item divided by all public Java method signatures in the
  fixture.
- **Verified testable surface %** — the same numerator ÷ public signatures minus the
  explicitly untestable bucket.
- **Verified library surface %** — verified non-synthetic fixture method signatures that
  exist in the pinned library source checkout divided by all public Java method
  signatures in that library's configured source roots.

Run `make equivalence-report` to generate `corpus-reports/equivalence-surface.json` and
print the fixture and library-wide tables. The target also checks the generated report
against the checked-in fixture-surface ratchet floor at
`tests/fixtures/equivalence/equivalence-surface-floor.json`. CI writes the same JSON
artifact from the Python 3.11 test job, checks it against that floor, and uploads the
artifact. Tests opt into the numerator with
`@pytest.mark.equivalence_surface("<Fixture>.java", "<Class.method(Signature)>")`; the
pytest hook records only markers from passing test items, so strict xfail divergences and
failed assertions do not inflate the metric.

### Ratchet workflow

The floor enforces both verified method counts and the verified public/testable ratios for
the total surface and each library. A PR can increase the denominator by adding measured
surface, but it must either add enough passing literal-oracle tests to preserve the floor
or intentionally update the floor after review.

To raise the floor after new equivalence tests land:

```bash
make equivalence-report
uv run --extra dev python scripts/equivalence/check_surface_floor.py \
  corpus-reports/equivalence-surface.json --update-floor
git diff tests/fixtures/equivalence/equivalence-surface-floor.json
```

Do not lower the floor in ordinary feature work. If the measured Java fixture surface
changes for a legitimate reason, call that out in the PR and keep the generated
`equivalence-surface.json` artifact as evidence.

Current surface snapshot:

Fixture surface by library:

| Library | Verified fixture / fixture public | Fixture public surface | Verified / testable | Untestable |
|---|---:|---:|---:|---:|
| `commons-lang` | 109/141 | 77.3% | 109/141 (77.3%) | 0 |
| `guava` | 11/11 | 100.0% | 11/11 (100.0%) | 0 |
| **Total** | 120/152 | 78.9% | 120/152 (78.9%) | 0 |

Library-wide denominator:

| Library | Verified library methods | Library public methods | Library-wide surface | Source |
|---|---:|---:|---:|---|
| `commons-lang` | 109 | 3301 | 3.3% | `commons-lang-dense` checkout, 249 files |
| `guava` | 9 | 7756 | 0.1% | `guava-dense` checkout, 614 files |
| **Total** | 118 | 11057 | 1.1% | all pinned checkouts |

By fixture:

| Fixture | Verified / fixture public | Fixture public surface | Verified / testable | Untestable |
|---|---:|---:|---:|---:|
| `BooleanUtils.java` | 15/46 | 32.6% | 15/46 (32.6%) | 0 |
| `CharUtils.java` | 23/23 | 100.0% | 23/23 (100.0%) | 0 |
| `GuavaPrecedenceMath.java` | 2/2 | 100.0% | 2/2 (100.0%) | 0 |
| `NumberUtils.java` | 60/61 | 98.4% | 60/61 (98.4%) | 0 |
| `StringUtils.java` | 11/11 | 100.0% | 11/11 (100.0%) | 0 |
| `Strings.java` | 9/9 | 100.0% | 9/9 (100.0%) | 0 |
| **Total** | 120/152 | 78.9% | 120/152 (78.9%) | 0 |

## 10. Open questions

1. **Overflow semantics** — comparator models Java modular arithmetic, or every overflow
   divergence is a j2py bug to fix? (Affects whether translated output is idiomatic
   Python or width-faithful.)
2. **Expression-oracle folding** — confirmed deferred (ADR 0014 §5); revisit only on
   Phase 2 coverage evidence.
3. **Assertion-library surface** — Guava/Jackson use Truth/AssertJ; decide shim coverage
   vs. restricting harvest to plain JUnit assertions.
4. **Fixture refresh cadence** — nightly vs. on-translation-change; who owns the JDK
   oracle environment in CI.

## Method verification workflow

Start with the [six audit inputs](decisions/AUDIT-2026-12-17.md) and extend the
existing literal-oracle and behaviour harnesses. Preserve Java signature, input,
expected value or exception, observed result and source/output digests per case.
Keep matching, divergent, untested and blocked results distinct. Record human
acceptance separately so approval cannot erase a discrepancy.

[Method verification](#verify-one-method) compares literal cases and reviewed
synthetic cases with one translated method and exports a pytest regression. Require
explicit consent and isolation for executing project code. Ordinary assessment
must remain static. Changing either implementation invalidates prior evidence.

### Method evidence and replay contract v1 (#868)

This design extends [ADR 0014](decisions/0014-equivalence-differential-testing.md).
The executable example lives in `tests/equivalence/test_guava_precedence_math.py`.
It runs a trusted fixture. Opt-in [method verification](#verify-one-method) exports a
pytest regression (#869, #884). No new code runs during translation, assessment or review.

#### One case, one observation

Keep a replay case independent of any run. For the existing precedence fixture,
the complete literal payload is

```json
{
  "schema": "j2py.method.v1",
  "signature": "com.google.common.math.GuavaPrecedenceMath#expandedCapacity(I)I",
  "inputs": [["int", "10"]],
  "expected": ["return", "int", "22"],
  "origin": ["literal", "tests/equivalence/test_guava_precedence_math.py", "test_expanded_capacity_literal_oracles"]
}
```

Use the Java binary owner name (including nested-class `$`), a hash separator,
the original method name and the erased JVM method descriptor including return
type. Resolve types before recording. Ambiguous overloads are blocked. Python
names and line numbers can change independently of the Java signature.

V1 targets pure static methods. Keep positional arguments in declaration order.
Use typed pairs with a canonical string payload, validated against the descriptor.

| Java type | Typed pair | Payload |
|---|---|---|
| `byte`, `short`, `int`, `long` | `["int","-7"]` | Signed decimal in range, no leading zeros or plus sign |
| `boolean` | `["boolean","true"]` | `true` or `false` |
| `char` | `["char","0041"]` | One UTF-16 unit as lowercase four-digit hex |
| `String`, `CharSequence` | `["String","00610062"]` | Exact UTF-16 units as hex, no normalization. A surrogate pair is two units. |
| `Integer` and other boxed types | `["int","7"]` | The primitive pair |
| `int[]`, `String[]` and other one-dimensional arrays | `["int[]",["1","2"]]` | Element payloads in order. A reference element may be `null`. |
| `List` | `["list",[["int","1"]]]` | Typed entries in order |
| `Set` | `["set",[["int","1"],["int","2"]]]` | Distinct typed entries, sorted by their JSON text |
| `Map` | `["map",[[["String","0061"],["int","1"]]]]` | Key and value pairs, sorted by key |

Represent a null reference by `["null",null]`. A primitive cannot be null.
Collection entries are scalars or null, because the descriptor erases their type.
Floating point, multi-dimensional arrays, nested collections, `Object` and `void`
stay blocked until their comparison policy is specified (#886).

Compare values, not Python representations. An `int` and a `long` entry with the same
number are equal inside a collection. A set or map compares without order. An array
or list compares in order. Arguments are rebuilt for every call. Only the returned
value is compared, so a method that reports its result by changing an argument is not
verified. Reject sets and map keys that would collapse in Python, such as Java
`false` and `0` together. A returned value that the Java return type cannot hold, such as an `int`
beyond 32 bits, is a divergence.

A normal outcome prepends `"return"` to a pair. A thrown outcome is
`["throw","java.lang.ArithmeticException"]`. Retain the observed Python exception
type separately. Use the bundle's effective
[exception map](CONFIGURATION.md#map-exceptions-for-verification) for comparison. The Python
exception matches when it is the mapped class or a subclass of it, as a Java `catch`
or `assertThrows` accepts a subclass. Several Java classes share one Python class,
so a match cannot tell them apart. Keep each original qualified class name in its own
outcome digest. Digest equality alone cannot establish exception equivalence.
An unmapped class or a mapping to anything other than a built-in Python exception
blocks the case. Resolve a qualified name exactly. An unrelated class named
`IllegalArgumentException` cannot inherit the `java.lang` mapping. Do not compare
messages, localized text or stack traces. A harness failure is never an observed
application exception.

#### Identity and invalidation

Let H(kind, value) be lowercase SHA-256 hex over the ASCII bytes of
`json.dumps(["j2py.method.v1", kind, value], ensure_ascii=True, separators=(",", ":"), allow_nan=False)`.
Only ordered arrays, strings and null enter this encoding. Hash file content
separately as lowercase SHA-256 hex over exact bytes, including line endings.

| Identifier | Value |
|---|---|
| Signature | H("signature", signature) |
| Input | H("inputs", inputs) |
| Expected and observed outcome | H("outcome", outcome) for each, including thrown outcomes |
| Case | H("case", [signature ID, input ID, expected ID]) |
| Implementation | H("implementation", [Java file digest, generated Python file digest, dependency manifest digest]) |
| Run key | H("run", [case ID, implementation ID, policy digest]) |

For the manifest use H("dependencies", pairs of logical name and content
digest sorted by name). Include the generated runtime, transitive helpers and stubs. Reject
duplicate names and incomplete closures. The policy digest is H("policy", [runner
version, comparator version, exception map digest, Java runtime ID, Python runtime
ID, translation input fingerprint]). Hash the effective exception map with
H("exceptions", sorted pairs of Java and Python names). Use stable logical names
and version strings, excluding checkout paths, clocks and credentials. Missing
identity fields prevent reuse. Whole-file hashing deliberately invalidates a case
even for changes outside the method. Preserve origin and its source digest for
audit. A changed oracle source requires re-extraction before checking the key.

Each case retains `signature_id`, `input_id`, `expected_id` and `case_id`.
The actual Python outcome has its own `observed_id`, computed from
`python_outcome`. A failed comparison can still have an observation. There is
no observed ID for a refused call or timeout. The static freshness check verifies
the retained point IDs against their typed data. It recomputes the implementation
ID from the source and dependency digests and checks the run key on every saved
point, domain and counterexample (#929).

Each exported row also has an `attempt_digest`. This covers details that cannot
be reconstructed from a compressed domain, such as counts and the observed
outcome digest. For `J(x) = json.dumps(x, sort_keys=True)`, use
`H("record", J(cases.json))` on the parsed record, then
`H("attempt", [record ID, decimal row index, J(row without attempt_digest)])`.
The index is a decimal string starting at zero. Object key order and indentation
can change. The random `attempt_id` leaves the stable case and run keys
unchanged. These checks detect mixed or damaged records. Anyone who edits
the records can regenerate the digests. Only run trusted bundles.

Store immutable attempts with a unique attempt ID, run key, component digests,
case reference, observed outcome or blocking reason, and runner provenance.
A matching key permits displaying a prior attempt with its original time.
A skipped check creates no attempt. Keep historical attempts when a key changes.
Show contradictory observations for one key as a reproducibility failure and
block automatic reuse.

| State | Evidence required |
|---|---|
| untested | No applicable attempt, including after invalidation |
| blocked | An attempted check could not compare, with a reason such as timeout or missing stub |
| match | A completed comparison agrees for this input |
| divergent | A completed comparison disagrees, including return versus throw |

Store the reviewer, decision, time and rationale against the exact attempt ID.
An approval cannot turn a divergence into a match or transfer to a new attempt.
Report counts by state alongside raw coverage and F4 review confidence. Never
promote a case result to a claim about every input of a method.

#### Reviewed domains

A reviewed case may replace `inputs` with `domain`. Each parameter is a typed pair
or an inclusive range such as `["char","0000","007f"]`, and every point shares one
expected outcome. Points expand in declaration order with the last parameter varying
fastest. A domain holds at most 1,048,576 points. Each point keeps its own case ID
and run key. One attempt row records the domain, the point count, counts by state
and H("cases", ordered case IDs), with run key H("run", [cases ID, implementation
ID, policy digest]). Its state is divergent if any point diverges, otherwise blocked
if any point is blocked, otherwise match. The row retains up to five examples,
taking divergent inputs first and then blocked inputs in domain order. The counts
cover the whole domain. `observations_id` is H("observations", ordered observation
IDs with null for missing results). When every point has the same actual outcome,
the row also holds that `python_outcome` and `observed_id` once. The domain
retains `signature_id` and `expected_id`. Only the saved counterexamples need
individual input and case IDs on disk.

#### Replay the literal

Run `make test-equivalence` without a JVM or provider. The fixture translates
`(oldCapacity + 1) * 2` and compares the result for 10 with the independent
literal 22. Removing the grouping would yield 12. A changed Python digest makes
the old match inapplicable before execution. Replaying the same literal against
the faulty implementation records a divergence. Changing Java, dependencies or
comparison policy also requires a fresh run.

A retained pytest case carries the typed arguments, independent expected outcome,
origin and comparison policy. Resolve the current callable explicitly, verify
provenance, and obtain consent before running isolated code with a timeout.
Never execute code embedded in a record or regenerate the oracle from Python.
Only export inputs approved for retention. Digests alone cannot replay a case.

### Verify a file or directory

`j2py verify` inventories the direct static methods of the top-level class or
interface named by each file and summarises one state per method (#889).
Execution is opt-in. Use the reviewed fixture below with the pinned Commons Lang
checkout. JVM capture runs with your permissions.

```bash
j2py verify tests/fixtures/equivalence/CharUtils.java \
  --execute --export-tests /tmp/j2py-char-tests \
  --jvm-reference --jvm-sourcepath .corpus/commons-lang/src/main/java \
  --cases-dir tests/fixtures/equivalence/cases \
  --report /tmp/j2py-char.html
```

Use a new or empty directory for `--export-tests`. The command checks output paths
and reviewed cases before running any methods. `--json` and `--report` can refresh
their own generated reports. They must be separate from each other, inputs and test
bundles. An explicit `--json` may name the default `verification.json`. Linked files
and unrelated existing files are refused. A missing cases directory, malformed case
file or unmatched signature in a selected case file gives exit code 2.

Each method runs on [generated boundary inputs](#generated-boundary-inputs) and on a
reviewed case file named `<Class>.<method>.json` in `--cases-dir`, if its signature
matches. `--jvm-reference` supplies the expected outcome of the generated inputs.
For each method that reaches execution, `--export-tests` writes a bundle
named `<Class>.<method>` with a signature suffix for overloads. When a directory has multiple files with the same
class name, the report, export and reviewed case names include the Java package.
For example, use `pricing.Calc.fee.json` and `billing.Calc.fee.json`.

| Method state | Meaning |
|---|---|
| verified | At least one match with no divergence, blocked input or unresolved dependency. Other inputs may be untested. |
| divergent | At least one input differs. This outranks every other state. |
| blocked | No difference was found, and at least one input or the whole method could not be checked. |
| untested | Nothing was compared: not executed, or no expected outcome exists. |

The CLI, JSON and HTML count each typed input once per signature (#902).
For repeated inputs a divergence takes precedence over a blocked attempt,
then a match, then an untested input. A discrepancy stays visible even
when another expectation matched. For example, the four reviewed pairs for
`BooleanUtils.compare(boolean,boolean)` overlap all four generated pairs.
They give four matches across eight attempts. The two reviewed ranges for
`CharUtils.isAscii(char)` cover all 65,536 Java characters including the ten
generated boundaries. Every attempt retains its original provenance and counts
in `attempts.json`, including overlapping domains.

The CLI, JSON and HTML show the same five or fewer distinct counterexamples per
method. Selection favours different outcomes, such as a return versus an exception,
different exception classes and opposite signs on integer returns. Opposite signs
are observable even when a method has no ordering contract or the Python
result exceeds the declared Java width. If one input has conflicting
expectations, the sample favours keeping it for a different outcome that other
inputs cannot show. Among otherwise equivalent examples, selection favours
small observed inputs. It never runs a method to find a shorter example.

In JSON, each entry in `divergences` includes its `input_id`, `case_id`, expected
Java outcome and observed Python outcome. The method's `divergence_summary.omitted`
counts distinct divergent inputs outside the sample. Its `attempts` and `replay`
paths are relative to the export directory, or the later `--evidence` directory
when comparing revisions. Use `attempts.json` to inspect all retained observations
and origins. If `compressed_domains` is true, at least one
[reviewed domain](#reviewed-domains) has more divergent points than saved examples.
The totals still cover every point. Unsaved outcomes from a mixed domain cannot be
reconstructed from the counts. When reading retained evidence, comparison checks
the divergent input count exactly when all divergent points were saved or
the compressed domains are disjoint from each other and other cases. When
mixed domains overlap, comparison bounds the count using their recorded
totals, saved points and shared ranges. Two missing observations might
describe the same input. If the overlap check reaches the comparison work
limit, that export's sample is withheld. Comparison rejects a saved example
outside its declared domain, contradictory counts or incompatible records
of the same Python outcome. A Python set or map can hold distinct strings
that encode to the same UTF-16 units, such as a supplementary character
and its two separate surrogate code points. The report retains both entries
so the discrepancy stays visible.

Run `pytest <bundle>/replay.py` only for a trusted bundle. To run several together, use
`pytest --import-mode=importlib path/one/replay.py path/two/replay.py`.

Discovery and selection read the direct methods of the top-level class or
interface named by the file. `int f(int a[])[]` has selector `f(int[])` and
descriptor `([I)[I`. Multidimensional arrays and varargs remain blocked. Files
with invalid UTF-8 or Java parse errors appear as blocked files in `file_errors`
and in both rendered reports. Their declarations contribute no method counts
and create no bundles. Parsing does not establish that a file would compile.
A source edit between discovery and execution blocks the affected method.

Use the Java spelling of a parameter, including its qualifier. For example,
`names(java.lang.String[])` still means an array of JDK strings when the class
declares its own `String`. Verification checks type parameters, member types, imports
and top-level declarations in the supplied sources, including package-private
types in other files (#909). A conflicting name gives `shadowed-type:String`.
If inheritance or a wildcard import leaves a simple name uncertain, the method
is blocked as `unresolved-type:String`. Use an explicit JDK type when that is
what the source means. Collections need a supported `java.util` import or
qualification. Only erased types enter a JVM descriptor.

Discovery cannot see omitted sources or classes on the JVM search path. Supply
the relevant files and use `--jvm-reference` on trusted projects to check the
declaration against the compiled class. `--check-evidence` reports
`signature-changed` when the saved descriptor no longer resolves in the inputs.

`verification.json` in the export directory and `--json` hold the same summary with
schema `j2py.verification.v1`. The summary is separate from translation confidence,
coverage, incremental state and human review decisions, and changes none of them.
Only `--dependency` sources are resolved. An incomplete dependency closure can block
the method even when individual inputs match. Instance methods are not listed.

For `CharUtils`, inspect each `toChar` overload separately. Java expects the first
UTF-16 unit `d83d` for `toChar("\ud83d\ude00")`. Python sees one code point.
The vendored `_j2py_is_char` guard rejects that pair as a `char` and accepts a
lone surrogate (#903, [ADR 0028](decisions/0028-java-boundary-operations.md)).
A one-unit `String` and a Java `char` can still look identical at runtime.
Check the selected overload against an independent example.

The small fixture isolates this distinction without any project dependencies.

```bash
j2py verify tests/fixtures/java/Utf16Overload.java --execute --jvm-reference \
  --export-tests /tmp/j2py-utf16
pytest --import-mode=importlib /tmp/j2py-utf16/Utf16Overload.*/replay.py
```

Its string overload matches nine JVM boundaries including the pair. The primitive
overload matches ten. On the full `CharUtils` source, the same string can reach
`Validate.notEmpty` or `StringUtils.isEmpty`. Without the corresponding
`--dependency` the input stays blocked. Correct dispatch alone cannot establish
a match.

### Verify one method

Verification is a developer command for one static method whose parameters and
return type have a [typed value](#one-case-one-observation) (#884, #886). It needs an explicit
`--verify-method` and a new directory for the retained files. The normal harvester
still only drafts tests. Verification leaves translation confidence, coverage,
incremental state and human review decisions unchanged.

```bash
uv run --extra test python -m tools.harvest.harvest_equivalence_tests \
  --test-source tests/fixtures/equivalence/junit/GuavaPrecedenceMathTest.java \
  --target-class GuavaPrecedenceMath --java-fixture GuavaPrecedenceMath.java \
  --verify-method expandedCapacity \
  --cases tests/fixtures/equivalence/cases/GuavaPrecedenceMath.expandedCapacity.json \
  --export /tmp/j2py-capacity
```

Expected results come from two independent sources and never from the generated
Python. `--test-source` supplies JUnit assertions that compare the method with a
literal. The harvester reads them as data and never executes the test source.
`--cases` supplies a reviewed JSON file of synthetic cases and
[domains](#reviewed-domains). It names the Java signature and the SHA-256 of the Java
file its author read. A changed Java file is refused until the cases are reviewed
again. Give either source or both. Here the literal oracle for input 10 is 22. For
the synthetic input 2147483647, incrementing wraps to -2147483648 and doubling wraps
to zero.

Two Commons Lang methods are verified over every input, without a JVM:

```bash
uv run --extra test python -m tools.harvest.harvest_equivalence_tests \
  --target-class CharUtils --java-fixture CharUtils.java --verify-method isAscii \
  --cases tests/fixtures/equivalence/cases/CharUtils.isAscii.json --export /tmp/j2py-ascii
```

`CharUtils.isAscii` matches for all 65,536 `char` values in two domain rows.
`BooleanUtils.compare` matches for its four input pairs. Their expected values were
derived by reading the Java source.

The harvester resolves the Java signature from the fixture, then translates rule-only.
Name one overload by its Java parameter types, such as
`--verify-method 'toIntValue(char)'` or `'toString(boolean,String,String)'`. A bare
overloaded name is blocked as `ambiguous-overload`, an instance method as
`not-static` and an unsupported parameter or return type as `unsupported-type:<type>`.
These exit 2 before anything is written or run. The translated dispatcher receives
the decoded arguments, as a Python caller would supply them.

#### Generated boundary inputs

`--boundaries` adds inputs derived from the parameter types alone (#887). Use it
with or without `--cases` and `--test-source`.

```bash
uv run python tools/harvest/harvest_equivalence_tests.py \
  --target-class CharUtils \
  --java-fixture CharUtils.java \
  --verify-method 'toIntValue(char)' \
  --boundaries \
  --export /tmp/j2py-char-boundaries
```

| Parameter type | Boundary values |
|---|---|
| `byte`, `short`, `int`, `long` | Minimum, minimum + 1, -1, 0, 1, maximum - 1, maximum |
| `boolean` | `false`, `true` |
| `char` | `0000`, space, `0`, `A`, `a`, `007f`, `0080`, `d800`, `dfff`, `ffff` |
| `String`, `CharSequence` | null, empty, space, `0`, `A`, `a`, a surrogate pair, each unpaired half |
| Boxed types | null and the primitive values |
| Arrays | null, empty, one element, every element value |
| `List`, `Set`, `Map` | null and empty. The descriptor erases the entry type. |

Generation uses no randomness. The seed is
H("generator", [signature, "boundary-v1", "256"]) and each case carries the
origin `["generated", "boundary-v1", seed]`, apart from harvested `literal` and
reviewed `synthetic` cases. At most 256 combinations are generated. A smaller space
is exhausted. A larger space is sampled: every boundary value of every parameter
appears at least once, and the remaining combinations are chosen by hashing the seed
with a counter. The command reports which happened on standard error, and
`cases.json` records `space`, `count` and `sampled` under `generated`. Replay
derives the cases again from the signature and rejects a bundle whose generated cases
differ.

A generated input has no expected outcome, so its expected value is `["unknown"]`
and its state is `untested` with reason `no-reference`, unless a
[JVM reference](#jvm-reference-outcomes) supplies one. The attempt keeps what
Python did as `python_outcome`. It is never used as
an expected value. Untested cases do not change the exit code. A standalone replay with only
untested inputs is skipped by pytest. The method report still records an
unresolved dependency as blocked. For example, every sampled input can miss
the branch that needs a helper. A partial match with an unresolved dependency
fails replay and names the missing dependency. Two outcomes need no reference:

- A value the Java return type cannot hold is `divergent` with `result-not-<type>`.
- An input that stalls or exhausts memory is `blocked` with `timeout` or
  `memory-limit`. Generated inputs share child processes with a two-second limit.
  The inputs after a stalled one still run.

Width limits used as a size or a loop count often stall in both languages. Treat
those blocked inputs as unverified, not as a difference.

#### JVM reference outcomes

`--jvm-reference` runs the original Java method in a local JVM to get the expected
outcome of each generated input (#888). It is opt-in and needs `java` and `javac`
on the path. Literal and reviewed cases never start a JVM.

```bash
uv run python tools/harvest/harvest_equivalence_tests.py \
  --target-class CharUtils \
  --java-fixture CharUtils.java \
  --verify-method 'toIntValue(char)' \
  --cases tests/fixtures/equivalence/cases/CharUtils.toIntValue.json \
  --boundaries --jvm-reference \
  --jvm-sourcepath .corpus/commons-lang/src/main/java \
  --export /tmp/j2py-char-reference
```

The command compiles the Java fixture and every `--dependency` source, so the
reference comes from the same bytes as `java_sha256`. Use `--jvm-sourcepath` or
`--jvm-classpath` for the other classes the fixture needs. Before invocation,
the driver checks the static modifier and the full
[JVM method descriptor](https://docs.oracle.com/en/java/javase/11/docs/api/java.base/java/lang/invoke/MethodType.html#fromMethodDescriptorString(java.lang.String,java.lang.ClassLoader)).
A different return type matters even if both methods would return null. A
declaration mismatch blocks **all** cases for that signature, including reviewed
cases. The bundle preserves their original expectations. For a matching declaration,
the driver calls the method by reflection once per input and reports the return
value or the class of the thrown exception. Each case that got an outcome
records it as `expected` with `"reference": ["jvm"]`. It is then compared like
any other case. The ten generated
inputs in this example overlap the reviewed domain of 65,536 distinct `char` values.
Without `--cases` all ten JVM comparisons can match while the method remains
blocked by unvisited dependencies in the overload dispatcher.

Give both search paths relative to the caller or as absolute paths. Separate
entries with `:` on Unix or `;` on Windows. Use dedicated input roots and keep
outputs outside them. `cases.json` records the Java runtime and compiler versions,
driver and capture code digests, and ordered class and source path identities.
Every archive is hashed in full. A directory identity covers sorted pairs of
relative file name and byte digest, including resources. Moving an intact tree
preserves its identity. Editing even an unused file changes it.

The verifier passes only tool lookup, locale, system and temporary directory
variables to the Java processes. It disables annotation processing and prefers
source over timestamp order
([javac options](https://docs.oracle.com/en/java/javase/11/tools/javac.html)).
Use explicit directories or archives. A wildcard, empty path entry, link within
a directory or archive with an [indirect search path](https://docs.oracle.com/en/java/javase/11/docs/specs/jar/jar.html#class-path-attribute)
cannot supply a reference. If inputs change during capture, retry on a stable
checkout.

A reference that cannot be captured blocks the case. It is never a failure of the
method and never an expected value.

| Reason | Meaning |
|---|---|
| `jvm-unavailable` | No working `java` and `javac`. |
| `jvm-compile-failed` | The sources do not compile. Add a source path or class path. |
| `jvm-classpath-*`, `jvm-sourcepath-*` | A search path was missing, invalid, indirect or changed during capture. |
| `jvm-timeout` | The JVM did not answer within ten seconds. Later inputs still run. |
| `jvm-signature-mismatch` | No matching static declaration with those parameter and return types. |
| `jvm-failed` | The JVM stopped before returning the expected rows. |
| `reference-type` or `reference-type:<class>` | The Java result has no typed form. |

The bundle replays without Java and without j2py, because replay reads the recorded
outcomes. The JVM runs your Java with your permissions and a 512 MiB heap. It is not
isolated like the translated Python. Capture references only for Java you trust.

`BooleanUtils.toString(boolean,String,String)` matches the JVM for all 162 boundary
combinations, and `CharUtils.toIntValue(char)` for all 10.

#### Compare two revisions

Two exports can both be verified and still describe different rules. Changing
`return enabled && !locked` to `return enabled && locked` changes two of four
expected outcomes, and each translation matches its own Java. Compare the
exports to see this (#932).

```bash
j2py verify Gate.java --baseline checks --evidence checks-new \
  --json changes.json --report changes.html
```

The command reads both directories and runs neither. It first checks each bundle
against its own files, so a historical bundle can be coherent and stale at once.
It then pairs methods by full Java signature and inputs by typed value. Case IDs
include the expectation, so a changed pair never shares one. Only the later export
is checked for freshness against the current source.

| Comparison | Meaning |
|---|---|
| changed | At least one input has a different expected Java outcome |
| unchanged | Every input with an expectation in both exports has the same one. The translation can still be divergent. |
| inconsistent | A bundle contradicts its own files, or one export expects two outcomes for one input |
| missing | A supported method in the current source has no later evidence |
| added, removed | The method exists only in the later or only in the earlier export |
| blocked, untested | An export has no comparable evidence for the method, or the work limit was reached (`comparison-limit`) |

Inputs are counted separately as `changed`, `unchanged`, `added`, `removed`,
`contradictory` or `unreferenced`. The last has no expected outcome in at least
one export. Thrown exceptions are outcomes like any other. Number widths inside
collections do not count as a change, as in the comparison itself.

`causes` lists every recorded difference that could explain a changed outcome:
`java-source`, `dependency:<Class>`, `reference:<field>` such as another JDK, and
`reviewed-cases`. It cannot say which one did. A policy change is reported apart
from expectations. The Python version and isolation level exist only in the policy
digest, so a change in those alone reads `not-recorded`.

Domains are compared as ranges, without expanding them. The counts are exact because
all points of a domain share one expectation. A range is split where cases overlap,
so each part keeps its own provenance. Individual Python results of a mixed domain
are not saved, and its parts read `mixed` unless a counterexample was retained.
Comparing one method stops after 500,000 overlap checks.

The result has the `j2py.verification.v1` schema with an added `comparison` object.
The CLI, JSON and HTML use this one record. Its method states describe the current
source, so stale evidence and current methods without later evidence appear there as
`untested`, while `comparison` keeps the original state. The CLI shows five differences per method and the HTML fifty. JSON
has all of them. No expected value, approval or bundle is changed.

The [incremental preview](CLI.md#preview-java-expectations) uses this same
comparison and prints it to standard output with `--json`. Each difference
lists the input or range and the outcomes on each side. Within a side,
`case_ids`, `attempt_ids` and `origins` align by position. A null case ID marks
a range or a point without an individually saved result. Inspect that attempt
in the corresponding bundle's `attempts.json`. The preview flags partial
coverage and policy changes for review even when no shared expectation changed.

Both directories need the `verification.json` from an executed `j2py verify`
export. Use a real directory for each export and ordinary files inside. The
reader refuses linked exports, linked bundles and linked files, including
`replay.py`. Both comparison commands exclude the two named exports from
Java discovery when they sit under the source directory. Comparison checks
method labels, totals and saved discrepancies, including cases where a claimed
match contradicts an observed return. It derives the boundary input identities
from each signature to check the generator record and sampling. This uses no
Java execution and supplies no new expectations. Where overlapping domains
have discarded individual outcomes,
only counts outside the possible bounds can be ruled out. A different saved
runner is a policy change even if the recorded policy ID stayed the same.
Digests detect damaged or mixed records and cannot authenticate their author.

`comparison.file_errors` identifies files the earlier (`before`) or later
(`after`) verification could not parse. A preview flags them for review without
adding methods to the totals. Top-level `file_errors` describes the current
source only. Single bundles from the developer harvester are unsupported.

#### Stale evidence

A bundle describes one Java source and one translation. `--check-evidence` compares
it with the current files and reports `current` or `stale`. Supply the same
`--dependency`, `--jvm-sourcepath` and `--jvm-classpath` inputs in the same
search order as at capture. The command reads the saved versions of the Java
tools. It never starts a JVM, runs the translated project or imports `replay.py`.
A current bundle can still contain blocked, untested or divergent attempts.

Pass the same TOML or YAML files with `--config` when checking a custom
translation. Both `--verify-method` and `--check-evidence` accept repeated
`--config` arguments. The developer harvester uses the defaults when none are
given. Name the project file explicitly if `j2py verify` discovered it for you.

```bash
uv run python tools/harvest/harvest_equivalence_tests.py \
  --target-class CharUtils \
  --java-fixture CharUtils.java \
  --jvm-sourcepath .corpus/commons-lang/src/main/java \
  --check-evidence /tmp/j2py-char-reference
```

| Reason | What changed |
|---|---|
| `java-changed` | The Java source bytes |
| `python-changed` | The rule-only translation of that source |
| `dependency-changed:<Class>`, `dependency-missing:<Class>`, `dependency-added:<Class>` | A `--dependency` source or its translation |
| `runtime-changed` | The generated runtime module |
| `translation-changed` | The j2py version or configuration |
| `replay-changed`, `policy-changed` | The bundled runner or comparison policy, including the Python runtime |
| `jvm-driver-changed` | The Java driver or capture code |
| `jvm-classpath-*`, `jvm-sourcepath-*` | Missing, invalid, indirect, reordered or changed search inputs |
| `reference-unavailable`, `reference-missing` | No usable reference for the supplied JVM inputs |
| `attempts-changed` | Missing, malformed or inconsistent attempts, including a row from a different implementation or an edited domain summary |

Exit 0 means current and 1 means stale. Treat every case of a stale bundle as
`untested` and export a new bundle. The check never edits the old one.
A bundle made before attempt digests were recorded needs a fresh export.
Its original `replay.py` can still run independently on the saved sources.
Replay alone cannot detect a change to Java outside that bundle.

#### Dependencies

The verifier never runs a generated file. It parses the file and keeps a slice: the
selected method and every member it reaches (#885). A slice may hold static methods
and class constants of the same class, helpers imported from `j2py_runtime` and a
fixed list of pure builtins. Unresolved imports elsewhere in the class do not matter.

A method that uses another class needs that class's Java source. For a `Gauge`
class that calls `Limits`:

```bash
uv run --extra test python -m tools.harvest.harvest_equivalence_tests \
  --target-class Gauge --java-fixture Gauge.java --verify-method reading \
  --dependency Limits.java --cases gauge-cases.json --export /tmp/j2py-gauge
```

Repeat `--dependency` for each class. Each file is translated rule-only, stored
under `dependencies/` in the bundle and listed in the dependency manifest with its
qualified Java name and Java and Python digests. The supplied package must agree
with the translated import and explicit Java qualifications in each selected member,
including static imports. An unrelated member may use a different qualified class.
Two dependencies with the same simple name are ambiguous and rejected.
Changing a dependency changes the implementation ID. The
[Guava example](releases/0.11.0/TEST_EVIDENCE.md#what-changed-with-real-dependencies)
shows how to rerun three blocked cases with the missing Java source.

A name that does not resolve blocks the cases that need it and names what is
missing. A marker in a branch blocks the inputs that reach it. Other cases keep their
own observations. When a branch remains unresolved, the attempts list its reasons
under `unresolved` and the method is blocked even if every sampled input avoided
that branch. A divergence still takes precedence.

The runtime includes nominal types for signatures and platform boundaries
([ADR 0020](decisions/0020-jdk-lowering-vs-platform-boundary-stubs.md)). For
example, `ObjectName.getInstance` has no implementation. A call blocks the
input even if a `catch` or `finally` returns the expected value (#916). This
also applies to runtime uses of `MalformedObjectNameException` and `Consumer`.
Type annotations alone require no execution. A project class with the same
name still uses its own resolved implementation.

A generated dispatcher can refuse to choose a Java overload (#910). A manual
placeholder blocks the method. If a dispatcher handles some values, only inputs
that reach its final refusal are blocked. For example, a Java exception on
`toChar((Character) null)` cannot be compared with a Python dispatcher that
never selected a body (#912). The bundle keeps the Java expectation without
crediting the refusal as a Python outcome. A call that reaches a translated
body can still match an application exception with the same message.

A shared dispatcher can contain dependencies used only by other overloads. If every
distinct input in a primitive signature's entire domain has independently matched,
no input of that signature reached a missing marker. This is how `toIntValue(char)`
can be checked over 65,536 characters. Duplicate matches, a sample of boundary
values or an input without a reference cannot establish that fact.

| Reason | Meaning |
|---|---|
| `dependency:<module>` | Supply the Java source that declares this package and class. |
| `dependency:<module>:import-mismatch` | The Python import disagrees with an explicit Java owner. Check the translated import. |
| `ambiguous-overload` | Several definitions compete or the Python dispatcher cannot distinguish the Java numeric widths. |
| `platform-stub:<type or member>` | The runtime supplies only a placeholder. Review the platform dependency. |
| `manual-overload` | The generated dispatcher is a placeholder. Implement the missing dispatch before comparison. |
| `overload-dispatch-failed` | No generated branch accepted this input. Check the overload and argument types. |
| `dependency:<Class>.<member>:<reason>` | The named helper refused dispatch for the given reason. |
| `dependency:<Class>.<member>` | The member is absent, inherited, an instance member or a nested class. |
| `dependency:<Class>` or `dependency:<module>` before any run | The class is used as a value or instantiated. |
| `dependency:<Class>.<member>:static-initializer` | A static initialiser may change the constant. |
| `dependency:<Class>:cycle` | Class constants depend on each other across classes. |
| `dependency:<name>` | Any other name, such as a builtin outside the allowed list. |
| `unsafe-name:<name>` | A name starts with two underscores or hides a required refusal marker. |
| `dependency-limit` | The slice exceeds 256 members. |

`CharUtils.isAsciiAlphanumeric` reaches four helpers of its class and matches for
all 65,536 `char` values.

#### Isolation

[ADR 0029](decisions/0029-method-verification-isolation.md) defines the threat model.
Each reviewed case or domain gets a separate Python process with a ten-second
limit. Generated inputs share processes with a two-second limit. Workers use
isolated mode with site loading disabled, an empty inherited environment and a
fresh temporary directory. The parent stages the slice, typed inputs and limits in a private
temporary file and passes it as standard input. Memory checks can then run even
while the child is still starting. Only the runtime module is copied into the
working directory. The slice runs with restricted globals. An audit
hook refuses file writes, sockets, subprocesses and foreign calls. Resource limits
cap CPU time, file size and child processes, and address space at one GiB on Linux.
The parent also reads the resident memory of the child ten times a second and stops
it above one GiB, which blocks the case with `memory-limit`. A refused operation
blocks the case with `denied:<event>`. A memory error or runaway recursion blocks it
with `limit:<error>`. Each attempt lists the limits the platform accepted.

This is defence in depth for honest code, not a security sandbox. The child can
still read files. On macOS the memory watch is the only cap and one large allocation
can overshoot it before the next reading. Windows applies no resource limits.
Review the exported code before replaying it. Verify a project you do not trust
inside a container or virtual machine without network access or credentials.

The command prints JSON and writes `cases.json`, `attempts.json`, `translated.py`,
`j2py_runtime.py`, `replay.py` and a `dependencies` directory. Preserve the whole
directory. It contains source, inputs, test provenance and expected outputs. An existing destination is refused.
Exit 0 means no case diverged or was blocked, 1 indicates divergence and 2 indicates
blocked execution or invalid arguments. For this developer command, a blocked
input gives exit 2 even if another input diverged. Read the individual states.
Generated inputs without a reference are `untested` and still exit 0. A timeout blocks the cases of that process with
`timeout`. A result with no typed form, such as a float or an object, blocks with
`result-type:<type>`. An oversized or deeply nested result blocks with `result-size`.

| Divergence reason | Meaning |
|---|---|
| none | Both returned, with different values. `observed` holds the Python value. |
| `result-not-<type>` | Python returned a value the Java return type cannot hold. |
| `return-versus-throw` | Java returns, Python raised. |
| `throw-versus-return` | Java throws, Python returned. |
| `exception-mismatch` | Both failed, but the Python exception is not the mapped class. |

A completed call records `python_outcome`, even if a missing reference or mapping
prevents comparison. For a matched Java `IllegalArgumentException` the actual
`observed` value can be `["throw","builtins.ValueError"]`. The original qualified
Java name stays in `expected`. Compared exceptions also have `python_exception`.
A Java exception without a usable mapping blocks with `exception-unmapped:<class>`.
Generic collection values use the narrowest supported number type and `String`
for Python strings. An unrepresentable return keeps its neutral value under
`["value", ...]` so the counterexample can be inspected.

`CharUtils.toIntValue(char)` matches for all 65,536 `char` values: ten returns and
65,526 mapped `IllegalArgumentException` outcomes. `Strings.padStart` matches for a
surrogate pair, which counts as two UTF-16 units.

To replay, use Python 3.11+ with pytest installed. No Java, j2py installation,
provider credentials or original checkout is needed. The filename keeps replay
out of ordinary pytest discovery. Invoking this file explicitly runs every case.

```bash
python -I -m pytest -q /tmp/j2py-capacity/replay.py
```

For a negative control, copy the bundle to a new directory and change
`old_capacity + 1` to `old_capacity + 2` in the copied `translated.py`. Run pytest
on the copied replay file. Expect a divergence for 10 with observed 24 and
expected 22. The case ID stays fixed and the implementation and run IDs change.
In a copy of the `isAscii` bundle, changing `< 128` to `< 127` reports one divergent
point with input `["char","007f"]` and 127 matches in the first domain.
Use importlib mode when running several trusted bundles with the same filename.

```bash
pytest --import-mode=importlib path/to/first/replay.py path/to/second/replay.py
```

Replay recomputes every outcome in memory and leaves the original attempts
untouched. Retain the original implementation when comparing attempts.
