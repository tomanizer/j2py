# Changelog

All notable changes to j2py will be documented in this file.

The format follows the repository commit types: `feat`, `fix`, `refactor`, `test`,
`docs`, `chore`, and `adr`.

## Unreleased

### Added
- Verification reports show up to five distinct failures per method,
  including examples with opposite integer signs, and give the omitted
  count and retained evidence path. Compressed domains that lack individual
  observations are identified (#931).
- `j2py verify SOURCE --baseline OLD --evidence NEW` compares two retained
  `--export-tests` directories by Java signature and typed input. It shows
  expected Java outcomes that changed even when both translations match, apart
  from translation divergences, policy changes and stale, missing or
  inconsistent evidence. It runs nothing, edits neither directory and exits 1
  when an expectation changed (#932).
- `j2py translate DIR --incremental --dry-run --baseline OLD --evidence NEW`
  shows the same Java expectation changes beside edited and stale Python
  outputs. It reads saved evidence without running either project, calling a
  provider or writing files. Exit 1 flags changes and gaps for review (#932).

### Fixed
- Names of classes in the same file follow Java's scoping rules. Before,
  `extends Other.Base` could silently inherit from a different `Base`, and two
  nested classes with the same name could raise `NameError`. A superclass is
  written before its subclass. A nested class that extends a class around
  it is written right after the outermost class. Before, the module failed on
  import (#1008, #1009, #1010, #1028).
- Reading a static field of another class in the same file no longer adds an
  import of a module that does not exist.
- Synthesized methods for enum constants now follow Java declaration order
  consistently across Python hash seeds (#979).
- `equals` and `hashCode` of a translated class now decide Python's `==`,
  `in`, sets and dictionary keys. Before, Python compared identity and gave
  the wrong result without an error. Java's `==` between objects becomes `is`.
  `instanceof` with a nested class no longer raises `NameError`. A condition as
  the argument, such as `a.equals(f ? x : y)`, keeps its parentheses. A
  parameter written as `int values[]` gets the type `list[int]` (#984).
- `indexOf` and `lastIndexOf` follow the receiver type. A list is searched for
  an equal element, `String.lastIndexOf` returns the UTF-16 position, an `int`
  code point is found, and project classes keep their own methods. Before, these
  calls raised `AttributeError` or `TypeError`. An unknown receiver type adds
  a review warning. `Arrays.asList` with one array lists its elements. Before,
  the result was a list that held the array (#988).
- A subclass constructor calls the superclass constructor even where Java
  leaves the call out. Before, inherited fields did not exist and reading one
  raised `AttributeError`. Field initializers now run after the superclass
  constructor, also when the source calls `super(...)` itself (#985).
- A method inherited from a superclass and called without `this.` is called
  through `self`. Before, the translation left a bare name, which raised
  `NameError`. It hides a static import of the same name, as in Java. If a
  supertype from another file must declare the method, the call asks for
  review. Inherited static methods of nested classes use the full path. An
  inherited method hides a method of the enclosing class, and the body of an
  enum constant reaches the methods of the enum. Modifiers such as
  `public static` are now read one by one (#999).
- `j2py translate --dry-run` prints the exact source that a normal run writes.
  Before, the console removed type arguments such as `[str, str]`, replaced
  emoji codes inside strings and wrapped long lines. Checker messages, paths
  and the `j2py-converter[validate]` hint keep their brackets too (#969).
- `j2py translate --json` keeps directory results readable when verification
  fails. Diagnostics stay in the JSON and the command still exits 1, including
  on unchanged incremental runs (#913).
- `Map.put` on a JDK map updates the Python dictionary and returns the
  previous value. Before, the translation called a `dict.put` that does not
  exist and reported no gap. A null map raises the configured exception, and
  `Hashtable` and `Properties` reject null keys and values. A `TreeMap`
  receiver asks for review. Project types keep their own `put` (#967).
- Static fields that create or read a nested or later class no longer raise
  `NameError` on import. The assignment moves below the classes in Java's
  first-use order, and the class body keeps a `ClassVar` declaration. Nested
  classes are created by their full path, also when a top-level class has the
  same name (#947).
- Final fields are declared with their Java type instead of a false `| None`
  default, so strict mypy accepts their getters. The default stays when a
  constructor can use the object first. A constructor parameter that receives
  null in the same file is typed `| None` (#981).
- Python docstrings keep the literal text of the Javadoc. Before, `\t` in a
  regular expression became a tab, other backslashes raised a `SyntaxWarning`,
  and a one-line comment that ended in a quote gave invalid Python (#918).
- `Boolean.TRUE` and `Boolean.FALSE` become Python booleans everywhere, and
  unboxing calls such as `booleanValue()` and `intValue()` keep only their null
  check. Before, both raised an error when the code ran. Comparing with a
  `Boolean` constant no longer treats 1 as true, and `toString()` on a
  `Boolean` gives Java's lower-case text (#914).
- A cached mypy error can no longer turn into a pass when it names an old
  temporary directory. j2py rechecks those files without the cache and reports
  incomplete validation if it cannot account for a checker failure. Incremental
  runs refresh checks when a sibling module or the bundled runtime changes.
  Package imports stay visible, including in a new temporary directory when
  the mypy daemon is enabled (#965).
- Tests now write stubbed LLM repairs and usage to per-test temporary files.
  Ordinary runs leave the checkout's harvest logs unchanged. Explicit
  `live_llm` tests retain their configured log destinations (#944).
- Negating `isEmpty()` on a string or collection returns a boolean even
  when the result is assigned or returned. The receiver runs once and a
  null receiver raises the configured exception. The same checks cover
  mapped collections, `Optional` and `StringBuilder`. Comparisons with
  `equals` or `contains` keep their Java grouping. `StringBuilder` now
  distinguishes character capacities from initial text, checks negative
  capacities and counts UTF-16 units in ranged appends (#921).
- Building the 0.11.0 candidate from a checkout with a shared uv cache now
  excludes cached sources and unrelated nested projects. The distribution
  check rejects unexpected roots and nested `.uv-cache` directories (#940).
- Streams apply supported two-argument comparators in `sorted` and report
  unsupported comparators. Previously a descending comparator could silently
  sort in ascending order. `Integer.compare` keeps its grouping under
  negation and evaluates computed keys once. Project comparators that
  shadow JDK types report a gap. Explicit `String::compareTo` sorting
  compares Java UTF-16 units. A String parameter's `indexOf` key uses those
  same units. Shift-based keys need manual review. If another step prevents
  a rewrite, its unused helpers and imports are discarded (#952).
- `Type.class::isInstance` and `Type.class::isAssignableFrom` no longer emit
  invalid Python, or drop the type inside a stream. They become `isinstance`
  and `issubclass` tests for classes, enums and records declared in the same
  file. For other types and other `Class` methods j2py now emits an explicit
  `__j2py_todo__` and reports the gap (#938).
- Enum translation tests now run independently. Test helpers make
  `j2py_runtime` available while loading translated code and restore the
  previous import state even when loading fails (#948).
- `String.hashCode()` and `Objects.hashCode(s)` now use Java UTF-16 units
  and signed 32-bit arithmetic for strings. A null argument to the latter
  returns zero. Supported `getClass()` comparisons distinguish a class from
  its subclasses, restoring Jackson Version equality and hashing (#923, #924).
- Nested Java conditionals and lambda branches keep their grouping. Before,
  `p ? (q ? 1 : 2) : 3` became `1 if q else 2 if p else 3`, which could return
  the wrong branch without a warning (#938).
- Consecutive stream filters preserve the grouping of each predicate in
  comprehensions and collector helpers. Conditional predicates also produce
  valid Python when used alone. Arithmetic in filters keeps the Java integer
  width when the stream element type is known (#953).
- Directory translation records the generated runtime digest. Incremental
  translation and watch can now upgrade an unchanged `j2py_runtime.py` while
  protecting edited helpers and classes across the whole batch. Changes to
  built-in translation rules also schedule regeneration when two builds
  report the same version. Watch picks up edits saved during translation.
  Conflicting report destinations and contradictory saved checks block a
  write before any file changes (#934).
- Stream steps after a `map` now use the mapped value. Before,
  `.map(x -> x + 1).map(y -> y * 2)` silently dropped the first step, and a
  following `filter` could regroup the expression. Each mapped value is now
  computed once per element, and filters run before the steps they guard.
  `groupingBy` and `toMap` after `flatMap` looped over the unflattened source;
  they are now reported as a gap. A generated stream loop name no longer hides
  a captured variable or the item of an enclosing stream (#946).
- Two-argument `Collectors.toMap` applies the key and value mappers in
  order. Duplicate keys and null values now raise the mapped Java exceptions.
  Method references and expressions such as `v -> Math.abs(v) < 0` preserve
  the signed minimum at the selected Java width. Declared mappers receive
  integral arguments rounded once to their `float` or `double` parameter.
  Comparing a primitive floating value with a known integral operand now
  rounds both sides to the Java comparison width. A high bit in a binary,
  octal or hexadecimal integer literal retains its Java sign before widening.
  `Math::round` on integer streams selects the Java `float` overload and
  clamps to the signed int range. Floor and ceiling return doubles.
  A lambda such as `map(v -> Math.round(v))` uses the same overload.
  Explicit lambda parameter types determine the overload. On a stream of
  character arrays, `(Object v) -> String.valueOf(v)` returns `"null"` for
  null and flags non-null arrays that require a JVM identity string.
  `String.valueOf` renders booleans as `true` and `false` and rejects a null
  `char[]`. Unsupported collection rendering, floating conversions inside
  larger expressions and ambiguous JDK names report a mapper gap. Generated
  runtime imports wrap at the validator's 88-column limit (#951).

### Changed
- `String.compareTo` now returns the first unequal UTF-16 unit difference
  or the exact length difference for equal prefixes. This fixes the reversed
  order of U+1F600 and U+E000 in Jackson version qualifiers. Typed map
  lookups and string factories keep their Java null handling. A missing
  enclosing instance in a comparison now produces a review diagnostic (#922).

## 0.11.0 - candidate

### Added
- Five strict translation targets retain the Commons Lang null overload,
  boxed Boolean and Javadoc escape gaps found during verification (#926).
- The Jackson Core `Version` case study runs nine upstream ordering tests
  against unpatched rule-layer output. Four reduced examples reproduce
  value and type gaps with JVM capture and standalone replay (#659).
- Method evidence records typed inputs, expected and observed outcomes, provenance
  and implementation fingerprints independently of review decisions (#868). The
  developer JUnit harvester can export the expandedCapacity pilot as pytest (#869).
- Opt-in verification selects static methods with supported signatures,
  accepts reviewed synthetic cases and input domains, and reports unsupported methods
  as blocked with a reason. `--verify-method` replaces `--verify-capacity` (#884).
- Verification follows same-class helpers and constants and classes named with
  `--dependency`. Missing dependencies block verification. The Python worker
  restricts writes, network and process access and applies resource limits. Use
  external isolation for untrusted code. See ADR 0029 (#885).
- Verification accepts strings in UTF-16 units, null, boxed types, arrays, lists, sets
  and maps, compares thrown exceptions through the exception map and selects one
  overload by its Java parameter types. A missing class blocks only the inputs that
  reach it (#886).
- `--boundaries` adds deterministic boundary inputs derived from the parameter types
  to method verification: width limits, zero, sign changes, empty, null and surrogate
  pairs. At most 256 are generated, a sampled space is reported, and each is labelled
  `generated` and `untested` until a reference exists. The parent now stops a child
  above one GiB of resident memory (#887).
- `--jvm-reference` captures the expected outcome of each generated input from the
  original Java in a local JVM and records it in the exported pytest bundle, which
  still replays without Java or j2py. A missing JDK blocks those inputs and leaves
  literal and reviewed cases untouched. `--check-evidence` reports a bundle as stale
  when the Java source, its translation, a dependency, the runtime or the j2py
  version changed (#888).
- `j2py verify <path>` lists direct static methods of a class or interface named
  after its file as verified, divergent, blocked or untested. Use `--execute` with
  `--export-tests <dir>` for standalone pytest bundles for supported methods.
  Supply reviewed cases or opt into trusted JVM capture. Each counterexample shows
  its input, the expected Java outcome, the observed Python outcome and the test that
  reproduces it. `--report` renders the same states as HTML. The states stay separate
  from confidence and review decisions. The verification engine moved from
  `tools/harvest/` to `j2py/equivalence/` (#889).

### Fixed
- Array element reads, known array lengths and supported UTF-16 operations
  raise the mapped `NullPointerException` for a null receiver. Array reads
  evaluate the index before checking for null, then check bounds. Conditional
  reads keep index updates inside the selected branch. Regenerate the runtime
  alongside translated modules (#933, ADR 0030).
- `--check-evidence` now rejects observations from a different implementation,
  missing run keys and edits to a saved result or domain summary. Re-export older
  bundles to check freshness with this version. Their standalone tests still run
  against the retained code (#929).
- Method verification blocks uses of runtime placeholders such as
  `ObjectName.getInstance`, even when a `catch` or `finally` returns the
  expected value. Standalone replay identifies the missing member (#916).
- The verifier reports generated overload refusals as blocked. A manual
  placeholder can no longer match a Java exception. Genuine exceptions from
  translated bodies remain comparable, including forwarded calls (#910).
- Verification blocks shadowed or uncertain Java type names. JVM capture checks
  the complete static declaration, including its return type. A mismatched
  declaration can no longer earn a match by returning null (#909).
- Overload guards for `char`, `Character`, `char[]` elements and character
  varargs now require exactly one UTF-16 unit. A supplementary code point
  selects the string branch. Isolated surrogates remain valid (#903).
- `j2py verify` counts distinct typed inputs across reviewed and generated cases
  and keeps every attempt. Method selection respects array declarators and static
  interface methods. Files with parse errors, including missing tokens, or invalid
  UTF-8 are reported separately and skipped before execution (#902).
- Verification uses the configured exception map, respects qualified Java names and
  retains actual Python outcomes with separate identifiers. Invalid collection
  results produce counterexamples. Static verification refuses executable configs
  and the harvester can check the original TOML or YAML policy (#899).
- JVM reference capture resolves relative paths from the caller and fingerprints
  search inputs in order. `--check-evidence` detects changed helpers, driver,
  replay code and comparison policy without running Java or project code (#898).
- `j2py verify` checks case files and output paths before running a method. Reports
  can be refreshed without overwriting source, reviewed cases or exported tests (#901).
- Verification checks the Java package of supplied helpers and follows the configured
  Python naming policy. A missing helper on an unvisited branch can block a method
  even when individual cases match. Same-named classes in different packages get
  separate exports. Replay skips bundles with only untested inputs (#896).
- Method verification now delivers large input domains in full even when the
  worker starts slowly. A timeout still preserves completed rows (#897).

## 0.10.0 - 2026-12-18

### Fixed
- Use UTF-16 units for Java String length, charAt, codePointAt and substring.
- Known integral arithmetic and long-to-int casts respect signed widths. Checked Math operations raise OverflowError.
- Offline commands no longer open the provider cache during startup.
- String concatenation renders null references as null and preserves leading numeric sums.
- Java array subscripts reject negative indices for reads, writes and updates.
- Signed integer division now truncates toward zero and remainder follows the dividend.
- Skipped translations retain warnings and review evidence across CLI, JSON and dashboards.
- Incremental translations invalidate stale state after configuration, version or run option changes.
- Incremental directory translation and directory watch stop before overwriting
  edited Python. Review conflicts before opting into `--overwrite-edits`.
- Anthropic LLM responses that start with `thinking` blocks no longer fail with
  `Unexpected response block type`; j2py now reads all `text` blocks. A `refusal` stop
  reason raises `LLMRefusalError` and is not retried or cached.

### Added
- Incremental translation reports stale generated Python and accepts an explicit clean path for removal.
- Anthropic LLM calls now work with an Anthropic CLI login (`ant auth login`) as well as
  `ANTHROPIC_API_KEY`: j2py lets the Anthropic SDK resolve credentials (API key, auth
  token, `ant` profile, workload identity federation), and `make test-llm-e2e`,
  `make llm-default-check`, the LLM harvest runner, and `scripts/explore_llm.py` accept a
  profile in place of a key.
- `--llm-provider openai` now defaults to `gpt-6.2-sol` when calls go to OpenAI's API (no
  base URL, or `api.openai.com`); other OpenAI-compatible endpoints still require an
  explicit model. Requests to OpenAI's API send `max_completion_tokens` instead of the
  deprecated `max_tokens` (ADR 0027).
- `make llm-default-check` reports newer Claude Sonnet or GPT Sol models than the built-in
  defaults during release prep; it calls provider APIs and is not part of `make check`.

### Changed
- The default Anthropic LLM model is now `claude-sonnet-5-5` (ADR 0027).

## 0.9.0 - 2026-12-01

0.9.0 is a beta minor release after 0.8.1. It adds dependency-boundary triage to
`j2py doctor`, tiered output validation, a crash-resilience fuzz gate, faster directory
scheduling, a unified wiring sidecar contract, and a batch of rule-layer correctness
fixes, while moving framework lowering behind a single plugin seam. See
`docs/releases/0.9.0/RELEASE_NOTES.md`.

### Added
- `j2py doctor` now builds a project-wide dependency registry: a Java symbol index,
  total import-boundary classification (configured, project-owned, project wildcard, JDK
  lowering, framework/platform boundary, third-party dependency, unknown external),
  deterministic Maven `pom.xml` dependency metadata without running Maven or using the
  network, advisory `translation_closure` recommendations, observed-only
  `stub_candidates` for stub generation, and matching HTML, `doctor diff`, and SARIF
  reporting surfaces (#808, #829, #830, #831, #832, #833, #834, #835).
- A deterministic crash-resilience gate runs parse, analysis, and rule translation over
  every committed Java fixture plus seeded mutations, with `J2PY_FUZZ_ROUNDS` for deeper
  local runs (#804).
- A reproducible `make perf-baseline` harness now generates performance baseline JSON
  and Markdown from committed fixtures, with quick-mode smoke coverage in the release
  baseline tests (#801).
- `j2py doctor` now reports richer migration-triage data: diagnostic clusters,
  readiness payloads, project-structure detection, method-level assessment signals,
  deterministic gate profiles, before/after risk and readiness deltas, and a
  `doctor diff --fail-on-regression` mode for CI-style comparisons (#764, #765, #767,
  #768, #770, #772, #773).
- The Guava `Strings` case study is now checked in as a focused external case study,
  extending the rule-layer evidence set beyond the 0.8.1 release tag (#724).
- Changelog discipline is now enforced in CI for `feat:` and `fix:` PRs that touch
  `j2py/**`, with a documented `skip-changelog` label for internal-only changes (#805).
- Output validation now supports explicit `syntax`, `lint`, and `full` tiers plus opt-in
  `dmypy` usage through `validation_use_mypy_daemon` or `J2PY_VALIDATE_DAEMON=1` (#802).

### Changed
- **Breaking CLI change:** `j2py doctor` is now a command group with `assess`, `gate`,
  `diff`, and `advise` subcommands. Replace `j2py doctor <path> ...` with
  `j2py doctor assess <path> ...`; the bare 0.8.1 form now fails with
  `No such command` (#765, #772).
- Directory translation now uses dependency-counting scheduling and parallel
  parse/symbol extraction, letting independent subtrees progress without waiting for a
  slow dependency wave to finish (#800).
- `j2py-wire` validation now uses AST-based function and assignment checks for generated
  wiring modules, shares consumed marker strings with target generators, and reports a
  single clear syntax error for unparseable generated modules (#795).
- The default Anthropic LLM model is now `claude-sonnet-5`; Gemini remains
  `gemini-3.5-flash`, and OpenAI-compatible providers continue to require an explicit
  endpoint model ID. The default-model review policy is recorded in ADR 0026 (#798).
- Doctor internals now live under the `j2py.doctor` package with the public facade kept
  at `j2py.doctor`, reducing root-package sprawl without changing the CLI surface (#810).
- Report and SARIF implementation modules now live under `j2py.reporting`, while the
  existing `j2py.report` and `j2py.sarif` public imports remain compatible (#806).
- Corpus validation docs now distinguish fast local checks, dense corpus checks, and
  committed baseline policy more explicitly for contributors (#785).
- `j2py-wire` subcommands now share one exit-code contract: `0` for clean runs, `1` for
  warnings only, and `2` for errors. `list`, `ingest`, `generate`, and `validate` all
  report loader, ingest, and validation diagnostics through that scheme (#797).
- Wiring sidecar Pydantic models now live in the neutral `j2py.wiring_contract` module;
  `j2py.wire.schema` remains a compatibility re-export, and sidecar schema versioning is
  documented in `docs/WIRING.md` (#813).
- Spring/JPA/JDBC, Bean Validation, SQLAlchemy, annotation-map, and JDBC RowMapper
  lowering now live under `j2py.framework_plugins`, reached from core translation only
  through `j2py.translate.framework_dispatch`. The moved modules were internal; code
  importing them from their old `j2py.translate.*` paths must update imports (#837).
- Corpus and LLM harvest operational scripts moved from `scripts/` to `tools/`; Makefile
  target names are unchanged (#840).

### Fixed
- Defaultless Java switch expressions now lower deterministically instead of leaving a
  rule-layer gap (#746).
- Postfix subscript and varargs overload cases from the roadmap now run as graduated
  deterministic fixtures instead of expected failures (#747).
- Binary-expression translation now ignores Java comments when deciding expression shape
  (#763).
- Numeric and map-heavy corpus patterns now retain better type evidence: array element
  division, map receiver `.get(...)` calls, numeric overload helper bodies, `asMap()`
  receivers, and callable map-returning receivers now avoid avoidable ambiguous lowering
  or diagnostics (#769, #771, #776, #790).
- Java update expressions in `for` initializers now translate through the deterministic
  rule layer (#774).
- Java collection allocation-hint constructors now lower to the appropriate empty Python
  collection literal, while copy constructors and review warnings for ignored allocation
  or access-order semantics remain explicit (#778).
- Java character literals containing quote characters now emit safe Python strings, and
  selected Guava precondition static-import calls lower deterministically (#790).
- Incremental translation now retranslates unchanged files whose state entry is missing
  instead of reporting them as perfect-confidence skips, and carries confidence and
  `used_llm` provenance across skipped runs (#803).
- `j2py doctor` no longer lets a project class with the same simple name hide an
  unrelated external import; project import ownership is now fully qualified (#809).

## 0.8.1 - 2026-06-29

0.8.1 is a patch beta release after 0.8.0. It ships correctness fixes and
case-study evidence that landed after the 0.8.0 release: nested class-literal
qualification, order-preserving `EnumSet` lowering, WordUtils delimiter and
code-point fixes, and a larger java-semver closed-loop case study. See
[docs/releases/0.8.1/RELEASE_NOTES.md](docs/releases/0.8.1/RELEASE_NOTES.md) for release
notes, evidence, and known limits.

### Added
- The java-semver external case study now completes the scoped semver end-to-end use
  case: the `util` package and seven-file `Version` / parser core run hermetically in
  `make check` with zero residual translator-defect patches and zero generated-output
  `F821` findings for the Version-core bundle (#702).
- A Guava `com.google.common.base.Strings` external case study now vendors the pinned
  Guava source/test slice and runs a focused upstream-derived pytest port against the
  rule-layer translation, with explicit stubs and zero active residual translator patches
  for the scoped `Strings` slice (#658).

### Changed
- `j2py-wire` target generators now share common helper logic for TODO lines,
  class-kind detection, diagnostic payloads, constructor parameters, injection facts,
  and annotation names, reducing duplicated implementation paths without changing the
  generated wiring contract (#710).
- The java-semver case-study docs, fixture notice, and release evidence now mark the
  scoped `Version` core loop complete after the PR #702 harness expansion (#712).

### Fixed
- Class literals on file-declared nested types (e.g. `Color.class` inside `Outer`) are now
  qualified through the enclosing class (`Outer.Color`) instead of emitting a bare name that
  is undefined inside a method body at runtime. Plain (`String.class`) and imported-type
  class literals are unchanged.
- `java.util.EnumSet` factory methods (`of`, `allOf`, `noneOf`, `copyOf`, `range`) now
  lower to an order-preserving runtime `EnumSet` instead of a plain Python set, restoring
  Java's ordinal iteration order and `toString` form (`[RED, BLUE]`). Previously `EnumSet.of`
  silently diverged on iteration and printing, and `allOf`/`noneOf`/`range` referenced an
  undefined `EnumSet`.
- `Math.incrementExact` now emits a semantic warning noting that Java's
  `ArithmeticException`-on-overflow contract is not preserved (Python ints are unbounded),
  rather than diverging silently.
- Typed `Predicate.test(value)` calls now lower to direct Python callable invocation,
  collection `::contains` method references lower to Python membership predicates, and
  `Character.toLowerCase(codePoint)` preserves int-to-int code-point conversion for the
  Commons Text WordUtils case study (#711).
- Forwarding overloads can now preserve a no-arg overload that forwards `null` into a
  varargs implementation separately from an explicit empty varargs array, fixing
  WordUtils delimiter semantics (#711).
- Direct Java varargs parameters now normalize to mutable Python lists, and
  `String.valueOf(...)` now lowers through a null-safe runtime helper, fixing the Guava
  `Strings.lenientFormat` residual gap `GS-1` (#658).

## 0.8.0 - 2026-06-29

0.8.0 is a minor beta release after 0.7.0. The release focus is deeper
project-assembly evidence: more `j2py-wire` targets, broader Spring bean metadata,
Spring XML ingestion, external case-study expansion, and a wave of deterministic
translation fixes found while exercising real library slices. See
[docs/releases/0.8.0/RELEASE_NOTES.md](docs/releases/0.8.0/RELEASE_NOTES.md) for release
notes, evidence, and known limits.

### Added
- `j2py-wire` now includes additional target generators for plain provider modules,
  SQLAlchemy persistence wiring, and Pydantic Settings configuration wiring, extending
  the sidecar-driven application assembly path without moving runtime policy into core
  translation (#633, #634, #637).
- Spring XML bean definition ingestion captures opt-in bean metadata alongside annotation
  metadata so legacy Spring projects can preserve reviewable wiring facts in sidecars
  (#632).
- The Commons Codec `Hex` external case study joins the existing external case-study
  set, with focused upstream assertions and ByteBuffer coverage expanded during release
  prep (#662, #685, #692).
- The java-semver case study records the first external end-to-end translation and
  upstream-test validation slice (#640).

### Changed
- Release evidence records now use fixed filenames under `docs/releases/<version>/`,
  and docs streamlining reduced duplicated user, developer, and release guidance while
  keeping release snapshots discoverable (#625, #626, #627, #629).
- Core, framework-plugin, and wiring import boundaries are formalized so optional wiring
  work stays outside default translation imports (#630).
- Spring bean metadata now captures broader constructor, field, and bean topology facts
  for downstream target generators (#592).
- Equivalence reporting now includes the pinned library-wide public-method denominator,
  and branch coverage remains an enforced ratchet in the Python 3.11 CI leg (#638,
  #639).

### Fixed
- JDK and library lowering now covers additional real-world patterns including
  `Arrays.copyOf`, `Arrays.copyOfRange`, `Arrays.hashCode`, array-returning clone calls,
  `String(char[])` constructors, decimal grouping formats, `toString` overrides, and
  Java array/list overload guard handling (#652, #653, #670, #683, #680, #682, #684,
  #671).
- Static, nested-member, and overload resolution now handles wildcard static imports in
  overloaded bodies, static-instance overload collisions, deferred static-field
  dependency ordering, and bare nested-member references through enclosing types (#669,
  #681, #679, #661).
- Translation of exception and anonymous-helper shapes now preserves throw-constructor
  varargs, anonymous initializer outer-field capture, anonymous Java iterator bridges,
  and `RuntimeException` superclass binding (#648, #649, #650, #651).
- Corpus and case-study fixes lower ambiguous `List.get` calls inside anonymous classes
  and improve JDK import lowering for java-semver slices (#635, #678).

## 0.7.0 - 2026-06-19

0.7.0 is the first release intended for real migration trials outside the project. The
release focus is reviewable Java-to-Python translation, explicit
diagnostics, reproducible quality gates, and opt-in Spring/FastAPI/SQLAlchemy scaffolding
without implying a hidden Java or Spring runtime. See
[docs/releases/0.7.0/RELEASE_NOTES.md](docs/releases/0.7.0/RELEASE_NOTES.md) for release notes and known
limitations.

### Added
- Spring conversion now has a practical entry-point guide, sidecar-driven FastAPI wiring
  generation, `j2py-wire validate`, and a PetClinic owner-slice smoke gate for the bounded
  translate -> sidecar -> wire -> FastAPI path (#574, #576).
- Spring JDBC support now documents and tests SQLAlchemy-first scaffolding for
  `JdbcTemplate`, `NamedParameterJdbcTemplate`, simple RowMapper forms,
  `BeanPropertyRowMapper`, and JDBC bean topology metadata. JDBC remains a project-owned
  runtime boundary rather than a native driver bridge (#575, #576).
- Optional `make test-spring-smoke` integration gate now translates a constrained
  PetClinic owner slice, emits Spring sidecars, runs `j2py-wire generate` and
  `j2py-wire validate`, imports the generated FastAPI wiring, starts a `TestClient`, and
  exercises the v1 owner endpoints (#533).
- OpenAI-compatible LLM provider endpoints can now be selected with
  `--llm-provider openai`, optional `--llm-base-url`, explicit endpoint model IDs, and
  cache separation by provider endpoint (#516).
- `j2py translate --llm-review` adds an opt-in, non-mutating LLM audit pass with
  structured findings in CLI JSON, `--review-report`, HTML reports, dashboards, and the
  Python API. Review findings are cached separately from repair/completion calls and do
  not change generated Python, coverage, or confidence (#518).

### Changed
- `make release-check` is the documented local pre-release gate, covering the normal
  checks, target roadmap contracts, behavior tests, version/import smoke, distribution
  build, sdist hygiene, and `twine check`.
- Member binding diagnostics and config maps now make static/member call lowering more
  explicit for reviewers and downstream config authors (#507).
- Literal-oracle equivalence coverage now includes the remaining `CharUtils` overload
  surface, `NumberUtils` create-family methods, `BigDecimal` conversions, and
  `createNumber`, raising the checked-in verified fixture surface to **96/97
  public methods (99%)** (#515, #517, #519, #520).
- The measured equivalence surface now includes Commons-Lang `BooleanUtils` and Guava
  `Strings`, raising the verified fixture surface to **120/152 public methods** while
  also reporting the pinned library-wide denominator, currently **118/11057 public
  methods** across the Commons Lang and Guava source roots (#514, #614).
- Branch coverage is now an enforced ratchet alongside line coverage: the Python 3.11 CI
  leg and `make test-cov` read the committed coverage floor from
  `tests/fixtures/coverage/coverage-floor.json` (#615).

## 0.6.0b1 - 2026-06-18

First 0.6 beta. The headline is a step-change in proven correctness: the verified
fixture surface climbs from 28.9% (at 0.5.0b3) to **68% (66/97 public methods)**, driven by a JDK
call-lowering wave and comprehensive `NumberUtils` min/max/isNumber coverage. User-facing
documentation (install, getting started, CLI reference, Python API, output review) ships for
the first time. The rule layer gains support for static initializer blocks, annotation
constants, anonymous class initializers, local-class outer-self capture, labeled statements,
and shape-aware constructor overload merging. All remaining complexity hotspots from the prior
audit are resolved: `expr_ops`, `cli/main`, and `doctor` are each split into focused modules.
Known limitations from prior releases (BigDecimal/null-return methods, erased-signature collisions)
remain open; see **Known limitations** under 0.5.0b1 for other tracked issues.

### Added
- `j2py doctor` adds a rule-only project assessment command with JSON and static HTML
  reports covering parse failures, symbol inventory, dependency warnings, annotation
  inventory, unresolved import boundary candidates, semantic warnings, TODOs, and
  conservative config suggestions (#453).
- Framework plugin wiring metadata sidecars: plugins can now emit versioned
  `*.wiring.json` metadata through the framework dispatch chokepoint, with
  JSON-serializability checks, diagnostics warnings, CLI emission, and documented Tier 4
  plugin guidance for framework-specific migrations (#417, #422).
- `make agent-worktree`, `make agent-clean`, and `make agent-evacuate` now provide
  locked agent worktree creation from `origin/main`, safe merged-state cleanup reporting,
  and dirty-main evacuation for agent workflows (#457).
- Named class static initializer blocks now translate while preserving order with static
  fields, and plain class-body initializer blocks become constructor pre-body lines
  before Java constructor statements (#419).
- Annotation type declarations now translate constants as `ClassVar[...]` values and
  route nested annotation helper declarations through the normal class translator while
  preserving declaration order (#440).
- Anonymous class bodies now translate static/final fields as helper class attributes and
  member initializer blocks as helper `__init__` bodies with preserved instance-field
  initialization and receiverless self-dispatch (#442).
- Java trailing-unsized array creation such as `new T[rows][]` and `new T[a][b][]` now
  lowers to allocated outer lists with `None` inner-array slots while preserving fully
  sized array behavior (#430).
- Local classes declared inside instance methods now capture outer `self` for
  `Outer.this` references, pass it into local-class constructor calls, and preserve
  explicit constructor bodies on captured nested classes (#439).
- Equivalence harvester now recognizes JUnit 5 trailing failure-message arguments
  (`assertEquals(expected, actual, "msg")`), keeps trailing numeric `delta` args so
  approximate float comparisons are skipped rather than mis-harvested as exact equality,
  and refuses to guess when a message position is ambiguous. Lifts NumberUtils harvest
  yield from 19 to 32 literal-oracle assertions (#458).
- User-facing docs now include installation, getting started, CLI reference, Python API,
  and output-review guides, with the VS Code extension surfaced from the docs index
  (#497).

### Changed
- Agent instructions now require syncing from `origin/main` before creating branches or
  worktrees, and corpus/harvest examples use relative paths so worktree agents can share
  the main checkout's state without machine-specific paths (#451).
- Static-imported method bindings are now threaded into the call-lowering path so calls
  to statically-imported methods resolve with the correct owner class and member name
  instead of producing unresolved bare calls (#486).
- Constructor overload dispatch is now shape-aware: same-parameter-shape constructor
  groups merge into a single `__init__`, super-constructor forwarding args are preserved,
  and cast-dependent overload bodies are kept intact rather than collapsed.
- Literal-oracle equivalence tests now cover all 24 `NumberUtils.min`/`max` overloads
  (six numeric types × 3-arg and varargs) and `NumberUtils.isNumber`, raising the
  equivalence-verified surface from 41/97 to **66/97 (68%)** (#495).

### Fixed
- `BitSet` and `*BitSet` single-argument `get(index)` calls now stay method calls instead
  of ambiguous collection-access diagnostics, while unknown receivers still require
  review (#414).
- Integral division certainty now carries through method returns, `.length`, wrapper
  integral constants, `ordinal()`, and nested numeric expressions; JDK wrapper constants
  such as `Long.SIZE` lower to concrete Python integer values, while ambiguous Java `/`
  remains diagnosed (#415).
- Generic overload groups now preserve module-level bounded method `TypeVar`
  declarations, emit local `Protocol` placeholders for simple custom bounds, and import
  required typing helpers so overload stubs validate cleanly (#416).
- Ternary translation now selects condition/consequence/alternative from tree-sitter
  fields rather than raw child positions, so comments and trivia near branches do not
  create malformed ternary diagnostics or incorrect branch typing (#421).
- JSpecify-style annotated varargs ellipses such as
  `@Nullable Object @Nullable ... args` parse successfully by normalizing the rejected
  type-use annotation shape before tree-sitter while preserving line/source length (#438).
- Nested classes declared inside interfaces no longer inherit outer static-dispatch
  state from the containing class/interface environment (#444).
- CLI compare-generated output now uses the shared translation-result writer and emits
  framework wiring metadata sidecars when configured, matching single-file, directory,
  and watch translation flows (#456).
- `String.charAt(i)` now lowers to Python indexing `s[i]` instead of an undefined
  `s.char_at(i)` method call, and is typed as returning `str`. Lands
  `StringUtils.isBlank` on the equivalence-verified surface (32/97 → 33/97) (#458).
- `charAt(i)`-returned chars are now recognized as Java `char` in expression-type
  inference, so a `charAt(i) == 'x'` comparison stays a str comparison instead of
  wrapping only the literal in `ord()` (which silently compared `str` to `int`, always
  False). Fixes `NumberUtils.isParsable` trailing-dot handling and lands it on the
  equivalence-verified surface (33/97 → 34/97) (#464).
- `String.substring(start)` and `String.substring(start, end)` now lower to Python
  slices `s[start:]` and `s[start:end]` respectively, unblocking `StringUtils.strip`
  translation. Lands `StringUtils.strip` on the equivalence-verified surface (34/97 →
  35/97) (#470).
- `String.toCharArray()` now lowers to `list(s)` and instance `String.indexOf(sub[, from])`
  now lowers to `s.find(sub[, from])` (guarded against static utility-class calls).
  Unlocks `NumberUtils.isCreatable` and `NumberUtils.isDigits`. Adds
  `StringUtils.length`, `strip(String,String)`, `stripEnd`, `stripStart` to the
  verified surface. Combined gain: 35/97 → 41/97 (#474).
- CLI subcommands now normalize path arguments to absolute paths before translation,
  giving a clear error on missing or mistyped input paths instead of a bare
  `FileNotFoundError` traceback (#496).

## 0.5.0b3 - 2026-06-17

Third beta pre-release. Extends rule-layer overload translation (generalized erased value
dispatch, fixed-arity vs varargs routing, broader dispatcher families), adds same-package
sibling body-local imports to break base↔derived cycles ([ADR 0021](docs/decisions/0021-sibling-type-refs-as-body-local-imports.md)),
interface static factory adapters, and assignment-as-expression desugaring; resolves
residual `Character`/`Objects` JDK static imports and an interface generic `TypeVar`
variance bug. Engineering hygiene tightens — the equivalence-verified surface and line/branch
coverage are now ratcheting CI floors — and the Spring → FastAPI/SQLAlchemy mapping cookbook
documents opt-in `annotation_map` recipes. Correctness gaps from 0.5.0b1 remain open (overload
manual-dispatch for erased-signature collisions, division numeric certainty, some JDK static
imports; ~33% of the verified equivalence surface); see **Known limitations** under 0.5.0b1.

### Added
- Positioning documentation clarifies j2py's useful scope, enterprise framework
  boundaries, and how to read Spring corpus metrics without treating node coverage as
  Spring Boot/Hibernate migration readiness (#333).
- Original JDK surface behavior fixtures demonstrate ADR 0020 deterministic lowering for
  common `String`, `Math`/`Integer`, and `List`/`Collections` usage without vendoring JDK
  source or implying a Python JDK runtime (#363).
- Optional `openjdk-java-base` corpus preset and manual Makefile target sample selected
  OpenJDK `java.base` API files from a gitignored external checkout as a scoreboard/demo,
  with no committed OpenJDK source or runtime-compatibility claim (#364).
- Expanded the `NumberUtils` equivalence surface with literal-oracle tests for
  `toFloat`/`toByte`/`toShort` (both overloads each), lifting the fixture from 6/61 to
  12/61 verified signatures and the total verified surface from 22.7% to 28.9% (#377,
  case study #372).
- Added literal-oracle equivalence assertions for `NumberUtils.compare(byte/short/int/long)`,
  lifting the fixture from 12/61 to 16/61 verified signatures and the total verified
  surface from 28/97 to 32/97, with further compare-overload cases added afterwards
  (#372, #379, #396).
- Same-package sibling type references inside method/constructor bodies now emit as
  function-local imports (`from pkg.Sibling import Sibling`) instead of module-level
  imports, breaking the base↔derived circular-import cycle (e.g. `ImmutablePair extends
  Pair` while `Pair.of()` delegates to `ImmutablePair`) that Java tolerates via lazy class
  loading but eager Python imports cannot (ADR 0021, #325, #362).
- Interfaces that declare `static` factory methods now emit working static factory
  adapters (#351).
- Assignment-as-expression desugaring: Java assignments and `++`/`--` updates in
  expression positions (return values, `while`/`if` conditions, binary/unary operands,
  ternary branches) now lower to Python walrus assignments or hoisted pre-statements;
  plus syntax-safe static imports, overload deduplication, a confidence cap, and a new
  corpus gate (#353–#357, #358).
- Erased-overload value dispatch generalized to handle numeric widening across overload
  members (#366).
- Value dispatch for fixed-arity vs varargs overload groups: runtime-checkable groups now
  route fixed signatures before varargs, while erasure collisions stay manual-dispatch
  (#408, #410).
- Extended overload dispatcher families: split static/instance name collisions, collapse
  equivalent arity-guard overloads for value dispatch, and thread cross-file inheritance
  indexes through skeleton translation (#390, #412).
- Spring → FastAPI/SQLAlchemy mapping cookbook documents opt-in `annotation_map` recipes
  (controllers, DI, JPA entities, `@Transactional`) with verified before/after pairs and
  explicit manual-port callouts (#339, #384).
- The equivalence-verified surface is now a ratcheting CI gate: the surface report writes
  `equivalence-surface.json` and `check_surface_floor.py` fails the build if the verified
  public-method count drops below the committed floor (#370, #375).
- Line-coverage floor is now enforced in required CI (`make test-cov`, `fail_under = 90`)
  rather than only reported (#371, #381).

### Changed
- Gemini SDK support now installs through the optional `gemini` extra
  (`pip install "j2py-converter[gemini]"`) instead of the default dependency set; selecting
  `--llm-provider gemini` without the extra now reports the install command (#278).

### Fixed
- Java Stream `flatMap(...)` chains with simple lambdas returning `.stream()` now lower
  to nested Python comprehensions for list and set collectors instead of falling back to
  an unsupported stream-intermediate diagnostic (#391).
- Numeric `compare(byte/short/int/long)` overload families that erase to one Python
  signature now collapse to a single method instead of emitting an impossible
  manual-dispatch TODO: the difference form (`x - y`) and the explicit sign form
  (`x < y ? -1 : 1`) are recognised as provably equivalent under unbounded Python `int`,
  and the explicit sign form is kept as the representative. A group reduced to one member
  is emitted as a plain method rather than a lone `@overloaded` registration, which would
  raise an ambiguous-dispatch error at call time (#379).
- Same-class static field reads in method bodies now qualify through the containing
  class, bitwise `|`/`&`/`^` operands preserve Java comparison precedence, and generic
  `typing.cast(...)` targets for translated classes are runtime-safe strings; the
  Commons Lang tuple case-study gaps C, D, and E now pass as regressions (#322, #323,
  #324).
- Interface generic `TypeVar` emission: when one type-parameter name (e.g. `T`) appears in
  two interfaces with conflicting variance, j2py now emits `T_co`/`T_contra` suffixed
  `TypeVar`s per interface instead of a single invariant `TypeVar("T")` that mypy rejected
  on both `Protocol` bases; unambiguous names are unchanged (#359).
- Residual JDK static imports for `Character` and `Objects` now resolve — single-char
  `Character` predicates such as `isLetter` lower without unknown-import diagnostics
  (#401, #411).

## 0.5.0b2 - 2026-06-16

Second beta pre-release. Extends rule-layer translation breadth — framework annotation
visibility and opt-in lowering, broader static-overload dispatch, and more deterministic
`.get(...)` receiver typing — plus a new enterprise corpus measurement preset. Correctness
gaps from 0.5.0b1 remain open (overload manual-dispatch, division numeric certainty, some
JDK static imports); see **Known limitations** under 0.5.0b1.

### Added
- Opt-in `annotation_map` config for framework annotation lowering: mapped annotations can
  emit decorators, imports, class bases, field comments, and constructor-injection
  parameters while unmapped annotations keep Tier 1 visibility behavior
  ([ADR 0019](docs/decisions/0019-annotation-map-framework-lowering.md), #335, #343).
- Tier 1 **annotation visibility**: stripped framework annotations on class, field, and
  method declarations now emit diagnostics and `# @...` line comments so reviewers and
  downstream tooling can see what wiring was lost; multi-line annotations stay
  syntactically valid Python comments (#334, #341).
- New **`spring-app-dense` corpus preset** sampling Spring application-layer Java filtered
  by enterprise annotation usage (`@RestController`, `@Service`, `@Entity`, …), with
  `annotation_filter.py` / `enterprise_metrics.py` reporting method-body coverage,
  annotation-only stub rate, and annotation-warning rate alongside node coverage; includes
  a CI corpus job, Makefile targets, and committed baselines (#336, #348).
- **Static `ObjectName.getInstance(...)` overload dispatcher**: emits `typing.overload`
  stubs plus one concrete `*args` implementation instead of a `j2py_runtime.overloaded`
  user method, and promotes `ObjectName` / `MalformedObjectNameException` to vendored
  runtime placeholder classes (#347, closes #300).
- **char/String `append(...)` overload dispatch**: deterministic rule-layer path for
  `StringBuilder.append(char|String)` pairs that erase to Python `str`, routing
  one-character strings through the `char` body and other values through the `String` body
  via `@overload` stubs and one concrete dispatcher (#344, closes #290).

### Changed
- **Centralized platform import policy** (`translate/rules/imports.py`): evidence-backed
  JDK/platform/external imports route through one rule-layer helper shared by skeleton
  import emission and name-resolution type bindings, preventing fake Python module paths
  like `from com.example.Integer import Integer`; adds an `Integer.compare(a, b)` shim
  ([ADR 0019](docs/decisions/0019-annotation-map-framework-lowering.md), #340, closes #298).
- `java.util.Comparator` now maps to a vendored runtime `Comparator[T]` Protocol; anonymous
  Comparator helper classes emit as concrete, instantiable local classes that satisfy the
  protocol structurally rather than subclassing an uninstantiable `typing.Protocol` (#349,
  closes #296).

### Fixed
- Static `.get(...)` receiver typing no longer flags reviewable factory/registry chains as
  ambiguous collection access:
  - `MergedAnnotations.from(annotation).get(annotationType)` stays a method call via a
    static-factory return-type table (#332, closes #306).
  - `registry.get(Customizer.class)` on a class-keyed registry stays a method call (#330,
    closes #307).
  - `this.mapping.getAttributes().get(index)` infers the declared `List<Method>` return
    type and lowers the final `.get(index)` to Python indexing (#329, closes #304).
- `java.lang.annotation.ElementType` static enum constants (`METHOD`, `CONSTRUCTOR`,
  `TYPE`) resolve through the static-field alias table, so `@Target({METHOD, …})` stays a
  reviewable comment without emitting static-import TODOs (#342, closes #289).
- Deduplicate mapped annotation class bases so a class is not emitted with a repeated base
  from overlapping `annotation_map` entries (#346).

## 0.5.0b1 - 2026-06-16

First beta pre-release. Feature set and rule-layer breadth are largely in place for
reviewable multi-file translation, but correctness gaps remain — see **Known limitations**
below. Closes the beta-readiness checklist ([#268](https://github.com/tomanizer/j2py/issues/268)).

### Changed
- PyPI trove classifier `Development Status :: 3 - Alpha` → `4 - Beta`.
- Exclude `.cursor/**` from source distributions so tracked agent skill docs do not ship on PyPI.

### Added
- End-to-end **case study** translating the multi-file Apache Commons Lang
  `org.apache.commons.lang3.tuple` package (6 files) with rule-layer-only output, linked
  and exercised by ported unit tests ([docs/CASE_STUDY_COMMONS_LANG_TUPLE.md](docs/CASE_STUDY_COMMONS_LANG_TUPLE.md),
  `tests/case_study/`, #311). 100% node coverage / 0 `__j2py_todo__`; 19 passing ported
  assertions and 3 strict xfails pinning surfaced translation gaps.
- LLM harvest **promotion pipeline**: `make harvest-promote`, `harvest-promote-issues`,
  and `harvest-promote-dry` orchestrate queue build, Gemini batch harvest, prune,
  triage, and pattern-family GitHub issue drafts (`tools/harvest/run_harvest_promotion.py`,
  `promote_harvest_signals.py`, `signal_patterns.py`).
- Tier-A **queue builder** (`make harvest-queue`, `tools/harvest/build_harvest_queue.py`)
  from `corpus-reports/*.json` (coverage == 1.0, syntax fail, no unhandled nodes).
- Harvest **content cache** skips re-translating unchanged sources (`java_sha256` match in
  `records.jsonl`); promotion state in `.j2py/harvest/state.json`.
- Cursor agent skill `.cursor/skills/harvest-promote/SKILL.md` for the promotion workflow.
- Gemini Flash LLM provider support via `--llm-provider gemini` and `GEMINI_API_KEY`
  ([ADR 0017](docs/decisions/0017-multi-provider-llm-backend.md), #275); Anthropic
  remains the default.
- Live Gemini Flash e2e probe via `make test-llm-gemini-e2e` (#276).
- Project config defaults for LLM provider/model selection via `llm_provider` and `model`,
  with explicit CLI flags taking precedence (#279).
- Gemini LLM completion now streams responses for large translation prompts while
  preserving cache keys, retries, fence stripping, and truncation detection (#280).
- Gemini batch harvest via `make harvest-gemini`: queue file (`--file-list`),
  `--offset` / `--limit` resume, `--skip-package-info`, throttling, and graceful 429
  quota handling in `tools/harvest/run_llm_harvest.py`.
- Gemini token usage logging to `.j2py/harvest/usage.jsonl` with per-file and session
  summaries (`j2py/llm/usage.py`); disable with `J2PY_LLM_USAGE=0`.
- Surfaced confidence now stays below 1.00 when validation fails, structural checks fail,
  parse errors occur, or semantic warnings require review (#271).

### Fixed
- Generic cross-file superclasses (`class ImmutablePair<L, R> extends Pair<L, R>`) are no
  longer dropped: the base class is kept and its import requested via the name resolver
  ([ADR 0018](docs/decisions/0018-cross-file-class-hierarchies.md), #311).
- Static fields whose initializer references the class being defined (e.g. a `NULL`
  singleton) are deferred to a post-class module assignment instead of a class-body
  statement that raised `NameError` at import ([ADR 0018](docs/decisions/0018-cross-file-class-hierarchies.md), #311).
- Line comments inside expression lists now translate without unsupported-expression
  diagnostics or `__j2py_todo__` placeholders (#286).
- `Calendar.get(...)` now stays a Java API method call instead of being reported as an
  ambiguous collection `.get(...)` invocation (#288).

### Known limitations

The multi-file Commons Lang `tuple` case study ([docs/CASE_STUDY_COMMONS_LANG_TUPLE.md](docs/CASE_STUDY_COMMONS_LANG_TUPLE.md))
translates at 100% node coverage with zero `__j2py_todo__` markers, yet end-to-end
execution surfaced correctness gaps that coverage alone cannot see. The following remain
open at this release:

- **Static field reads inside methods** are emitted as bare names instead of
  class-qualified references (`return NULL` vs `return ImmutablePair.NULL`) — #322.
- **Bitwise `|`, `&`, and `^` with comparison operands** can drop Java precedence when
  lowered to Python (`!=` tighter than `|` in Java; `|` tighter than `is not` in Python)
  — #323.
- **`cast()` to a generic translated class** evaluates a subscripted type at runtime;
  translated classes without `Generic[...]` / `__class_getitem__` raise `TypeError` — #324.
- **Cross-file base⇄derived class hierarchies** can form circular imports when a base
  factory delegates to a concrete subclass and the subclass extends the base (e.g.
  `Pair` ↔ `ImmutablePair`). Directory translation emits eager module-level imports on
  both edges; multi-file inheritance projects may need manual import fixups until
  function-local sibling imports land — #325.

Multi-file translation is **not** flawless at beta: the case study harness links modules
into a single namespace to exercise the output; that is test scaffolding, not a general
import fix.

## 0.4.0a1 - 2026-06-15

### Changed
- Refresh [docs/PRODUCT_REQUIREMENTS.md](docs/PRODUCT_REQUIREMENTS.md) — confidence semantics, expanded CLI, `verify/` stage,
  regression suites (F9–F10), updated success criteria.
- Add [docs/decisions/AUDIT-2026-06-15.md](docs/decisions/AUDIT-2026-06-15.md) maturity
  audit and [docs/README.md](docs/README.md) documentation index.
- Split `j2py/translate/classes.py` into focused `class_*` modules (`class_enums`,
  `class_interfaces`, `class_annotations`, `class_members`, `class_methods`,
  `class_nested`) with `classes.py` as the public facade; behavior-neutral refactor.
- Split `j2py/translate/expressions.py` into focused `expr_*` modules (`expr_access`,
  `expr_calls`, `expr_lambdas`, `expr_objects`, `expr_ops`, `expr_streams`,
  `expr_types`) with `expressions.py` as the public facade; behavior-neutral refactor
  (#232).
- Documentation reframes the benchmark corpus as a multi-library measurement harness
  (Guava, Commons Lang, Jackson, Caffeine, Spring, and construct fixtures) instead of
  centering Spring Framework as the primary scoreboard (#201).
- Corpus scoreboard docs, CI, and PR template now treat `make corpus-hotspots` as the
  multi-library dashboard; `spring-broad` is documented as exploratory without a
  committed baseline (#205).
- Future translation target guidance now documents the intentionally empty state and the
  manual triage responsibility for adding strict xfail contracts (#253).

### Added
- YAML/TOML/`pyproject.toml` configuration loading with strict schema validation,
  helpful unknown-key suggestions, and documented config schema (#125).
- Incremental directory translation state, `j2py watch`, dashboard generation,
  machine-readable `--json` output, and parallel directory translation worker controls
  for developer-experience workflows (#126, #127, #128, #129).
- Behavior-equivalence corpus: ~60 curated Java programs under `tests/fixtures/behavior/`
  that compile + run with Java, translate rule-layer-only (no LLM), then run as Python and
  assert byte-identical stdout/stderr/return-code. The corpus is auto-discovered (drop a
  `<case>/Main.java` directory to add one), guarded by a minimum-size check in the normal
  suite, and runs as a JDK-backed CI gate (`.github/workflows/behavior.yml`) and a release
  gate (`make release-check`). Documents the deterministic rule layer's runtime-correct
  envelope (#120).
- Abstract Java classes now translate to Python `ABC` subclasses, with abstract methods
  emitted as `@abstractmethod` ellipsis stubs (#115).
- Common Java standard-library static calls and constants now translate to Python
  equivalents, including `Math.*`, numeric parse/string helpers, collection helpers,
  array factories, and `Objects.isNull/nonNull` (#113).

### Fixed
- Parenthesized ternary and switch expressions used as division operands now retain
  grouping, avoiding Python precedence drift in generated output (#249).
- Auto-discovery now ignores executable `j2py_config.py` files; Python config remains
  available only through explicit trusted `--config j2py_config.py` use (#180).
- Receiverless calls from static methods to sibling static methods now emit
  class-qualified calls instead of bare function names, avoiding runtime `NameError`
  in utility classes (#187).
- Class references in expression position now retain class-name casing and request
  generated or configured imports instead of emitting lowercased unbound identifiers
  (#188).
- LLM-enabled directory translation now avoids per-file ruff/mypy prevalidation for
  full-coverage rule-layer outputs, relying on syntax-only routing plus batched final
  validation instead (#181).
- Guava dense corpus excludes `Platform.java` because tree-sitter-java leaves ERROR nodes
  on Jspecify type-use `@Nullable` annotations before varargs; the file still translates
  at full coverage but would otherwise be the sole `parse_ok=false` entry (#160).
- Anonymous classes in static and instance field initializers now emit nested helper
  classes at class or `__init__` scope instead of the local-helper diagnostic (#159).
- Static two-argument `equals` helpers (`Objects.equals`, `Arrays.equals`, static-import
  `equals`, and similar utility calls) now translate to Python `==` instead of emitting
  an unexpected-argument-count diagnostic (#156).
- Static overload groups with distinguishable Python signatures now translate through the
  vendored runtime dispatcher, receiverless same-group static calls are class-qualified,
  and boxed primitive forwarding overloads merge without manual-dispatch diagnostics
  (#88).
- Comment-only method/constructor bodies and metadata-only nested classes now emit
  `pass`, and multiline Java wildcard generic signatures normalize to valid Python
  annotations instead of leaking `?` syntax (#153).
- LLM calls now send the system prompt as an Anthropic prompt-cache block, enabling
  warm calls to reuse the cached prompt instead of resending the fixed instructions (#116).
- Static imports for known Java members now resolve at use sites, including
  `Math` constants/functions and `Collections.unmodifiableList`; unknown static imports
  emit an explicit `TODO(j2py)` diagnostic instead of silently producing an undefined
  name (#114).
- Directory translation now batches final validation into one ruff run and one mypy run,
  avoiding per-file subprocess fan-out while preserving per-file validation results (#117).
- Directory translation now passes compact signatures from already-translated directly
  imported sibling classes into subsequent LLM completion context (#118).
- Rule-layer import emission now uses tracked import requirements instead of scanning
  rendered Python text, avoiding false-positive imports from comments and strings (#119).
- Java cast expressions now add reviewer-visible trailing `# cast: (...)` comments when
  line comments are enabled, with numeric narrowing casts marked explicitly (#112).
- Java unsigned right shift (`>>>` and `>>>=`) lowers to masked Python shifts for
  known `int`/`long` widths, with an explicit 32-bit assumption warning only when the
  operand width is unknown (#109).
- Java bitwise complement (`~`) now translates for integral operands while preserving
  explicit grouping around lower-precedence operands (#158).

## 0.3.0a1 - 2026-06-13

### Added
- Stream pipelines with `flatMap(List::stream)` rewrite to nested comprehensions
  instead of falling back to a translated `flat_map` chain (#92).
- `Collectors.groupingBy(key, Collectors.mapping(identity, Collectors.toList()))`
  rewrites via the existing `_j2py_groupby_*` helper pattern (#93).
- `AdvancedStreams` graduated from future xfail target to the deterministic corpus
  construct regression suite after flatMap and groupingBy downstream support (#75).

### Changed
- README, PyPI package description, and contributor/corpus docs describe j2py as a
  general Java-to-Python library; Spring Framework is documented as an external
  benchmark corpus only.

### Fixed
- `List.get(index)` and map-like map receivers (`MultiValueMap`, `AnnotationAttributes`,
  `*Map` types) resolve without ambiguous-get diagnostics when receiver types are
  known from declarations or parameters (#87).
- Static class fields, nested holder field access (`holder.field.get`), union-typed
  receivers, and API calls (`Field.get`, `Future.get`, `ScheduledFuture.get`) are
  inferred so benchmark-corpus `get(...)` diagnostics drop to zero (#87).
- LLM structural repair retries hardened for transient API failures (#96).
- `make test-targets` succeeds when no future xfail roadmap contracts remain.

## 0.2.0a1 - 2026-06-11

### Added
- Java `@interface` declarations translate to inert `@dataclass(frozen=True)` metadata
  classes with element fields, tuple array types, and preserved meta-annotation warnings (#83).
- `SuperMethodCalls` graduated from future xfail target to the deterministic corpus
  construct regression suite.

### Changed
- Java `super` used as a method/field receiver translates to `super()` in expressions (#82).

### Fixed
- Traditional `for` loops without an update clause lower to initializer plus
  `while condition` instead of `malformed for statement` (#81).
- Annotation element defaults are selected after the Java `default` token so element
  modifiers such as `@AliasFor` no longer produce `unsupported expression modifiers` (#89).
- Unary annotation element defaults such as `default -1` translate as valid Python
  defaults instead of unresolved annotation members (#89).
- Release distribution checks validate only wheel and sdist artifacts, so auxiliary
  files under `dist/` do not fail `make release-check`.

## 0.1.0a1 - 2026-06-11

### Added
- GitHub Actions corpus workflow (`.github/workflows/corpus.yml`) comparing the pinned
  Spring sample against the committed baseline on translation/corpus path changes.
- `j2py analyze` dependency graph and translation-order output for file and directory modes.
- Skeleton translator tests split under `tests/translate/skeleton/` by concern (#69).
- ADR 0015: `synchronized(this)` translates to `self._j2py_lock` with `threading.Lock()`
  initialization in constructors or synthetic `__init__`.
- Preferred dense Spring + curated-construct corpus baseline workflow:
  `corpus-spring-dense-check`, `corpus-spring-dense-update-baseline`, and
  `tests/fixtures/corpus/spring-dense-baseline.json`.
- Future corpus target for `super.method(...)` receiver calls identified by the dense
  Spring corpus.
- Shared `tests/conftest.py` with session `cfg` fixture and fixture path constants.
- `TranslationDiagnostics.semantic_warning_count` and `rule_coverage` alias documenting
  that warnings do not reduce node coverage.
- Strict xfail `FUTURE_TARGETS` for two corpus constructs still below full rule coverage
  (`AdvancedStreams`, `SuperMethodCalls`).
- Graduated corpus construct regression tests in `make check` for eight constructs that
  reach full skeleton coverage (`AdvancedEnum`, `ComplexRecords`, `InterfaceDefaults`,
  `SealedClasses`, `TextBlocks`, `VarKeyword`, `SwitchFallthrough`, `AnonymousAndInner`).
- Record declarations (`record_declaration`) in the symbol table: component fields,
  body methods, inner records, and `is_record` on `ClassSymbol`.
- `TranslationResult.parse_ok` and `PARSE_ERROR_LLM_SKIP_MSG`: malformed Java with
  tree-sitter `ERROR`/`MISSING` nodes skips LLM completion and reports `confidence=0.0`.

### Changed
- Anonymous class instance fields translate to helper-class `__init__` assignments with
  `self.` field access in methods (#74).
- Switch fall-through translates to reviewable prefix `elif`/`if` chains with explicit
  default guards (`elif subject not in (...)` after fall-through blocks) (#73).
- Local `var` declarations infer Python types from initializers; enhanced-for `var` binds
  element types from iterable annotations (#72).
- Prepared the first MIT-licensed PyPI alpha release as distribution `j2py-converter`
  with import package and CLI name `j2py`.
- README known gaps refreshed to match graduated targets/corpus constructs and remaining
  `FUTURE_TARGETS` xfail items (#69).
- Non-`this` synchronized blocks keep `with <expr>:` but warn that lock semantics need review.
- LLM system prompt aligned with the `_j2py_lock` instance-monitor pattern.
- Dependency graph resolves simple type names only when unambiguous; ambiguous `User`-style
  collisions no longer pick an arbitrary file.
- `j2py analyze` prints class inventory plus dependency graph and translation order (#69).
- `TranslationResult.confidence` documented as rule-layer coverage (unchanged after LLM).
- Agent docs (`AGENTS.md`, `CLAUDE.md`) updated for graduated vs xfail test tiers.
- Graduated target fixtures (`tests/fixtures/java/targets/`) now run in `make check` and
  CI; `make test-targets` is reserved for strict `xfail` entries in `FUTURE_TARGETS`.
- CLI `analyze` reports record types, nested declarations, and parse-error status.
- CLI translate summaries surface `parse_ok=False` and parse-error warnings.
- Directory translation aggregates per-file parse-error warnings in `batch.warnings`.

### Added
- Two-tier overload translation (ADR 0009, issue #44): chained `this(...)`
  constructor delegation and builder-style forwarding method overloads now merge
  into default parameters (immutable literals inline; constructed values become
  `None` sentinels with normalization lines). Overload groups that genuinely
  dispatch on parameter types emit each Java overload as a same-named def behind
  a vendored `@overloaded` runtime dispatcher (`j2py_runtime.py`, stdlib-only,
  written next to translated output by the CLI). The manual-dispatch
  `NotImplementedError` fallback now only remains for static overload groups and
  erased-signature collisions (e.g. `int` vs `long`).
- Java varargs parameters (`Type... name`) now translate to `*name: Type` in
  method signatures instead of being dropped.
- Deterministic translation for `instanceof` expressions, `instanceof` pattern
  variable bindings, cast expressions with review warnings, and bitwise/shift
  operators including compound bitwise assignment.
- Block lambdas (`x -> { statements; return v; }`) are now supported deterministically. They are turned into a local nested helper (`_j2py_lambda_N`) emitted near the top of the enclosing method; the helper name is used at the call site. The block body structure is preserved for reviewability.
- Complex stream pipelines/collectors: extended deterministic support for toSet, basic joining, .distinct(), .sorted() (simple or with key via method ref), and basic groupingBy (via emitted accumulation helpers using defaultdict). Builds on prior block lambda work; many cases now rewrite to clean comps or stdlib helpers (per review feedback favoring itertools/functools where used).

### Fixed
- Constructor overload merging no longer emits invalid self-referential defaults
  (`name: str = name`) or raw Java generic types in annotations when a delegating
  constructor passes its own parameters through alongside constructed values; the
  pass-through prefix rule in ADR 0009 rejects or correctly composes these.
- `_stream_item_name`: improved plural stripping with explicit map for common cases ("statuses"→"status", "types"→"type", "classes"→"class" etc.) to avoid "statu"/"addres"/"typ" etc. in stream listcomps.
- Integer division (`int / int`): now uses `diagnostics.warn()` (visible for review) instead of `record(supported=False)`. Correct `//` output no longer forces LLM or lowers coverage.
- Lambda/alias context in expressions: added `try/finally` around mutable `TranslationContext` updates (`local_names`, `variable_types`, `expression_aliases`) so exceptions during body translation cannot leak state to callers.
- Overload merge paths: no longer downgrade `class_field_types` to all `"object"`. Real field types (including collections) are now preserved in the shared implementation body, enabling correct specializations (e.g. list `get`).
- Removed misleading claim that the `switch_expression` dispatch in `translate_statement` was dead; kept it (with expanded comment) because tree-sitter-java uses the same node type for traditional colon switch *statements*. Added clarifying comments + tests.

### Added (historical)

- Initial deterministic skeleton translator for simple Java classes.
- Structured rule-layer diagnostics and coverage reporting.
- Spring corpus scoreboard with a pinned baseline.
- Roadmap target tests for unsupported Java-to-Python constructs.
- Dependency-ordered directory translation with package-relative output paths.
- Config-driven import emission, type maps, collection maps, exception maps, and
  translation flags.
- Deterministic translation for common control flow, exception handling, comments,
  nested type declarations, overload stubs, constructor delegation, and common
  expression shapes.
- Deterministic translation for standalone expression lambdas and basic method
  references, with block lambdas kept as explicit unresolved regions.
- Deterministic translation for safe traditional switch cases and switch expressions,
  with fall-through and complex switch blocks left as diagnostics.
- Deterministic translation for simple stream `map`/`filter`/`toList` pipelines when
  mapper and predicate expressions are supported.
- LLM prompt context for project symbols, rule diagnostics, config fingerprints, and
  validation feedback.
- On-demand LLM exploration helper for manually inspecting the tree-sitter skeleton,
  diagnostics, final LLM output, and validation results outside the normal test suite.

### Changed

- Clarified the target-test workflow: current roadmap fixtures now run as graduated
  deterministic regression checks, while future unsupported targets remain strict xfails.
- Split skeleton translation into class, statement, expression, diagnostic, and node helper
  modules.
- Updated contributor and architecture docs to describe the implemented deterministic
  visitor layer and the remaining unsupported constructs.
- Generalized CLI help text for configured LLM usage without changing the Anthropic
  backend contract.

### Fixed

- Preserved Java `Map.get` missing-key semantics, translated `.equals(...)`, and made
  integer division and ambiguous `get` calls honest through diagnostics.
- Preserved Java left-to-right evaluation for string concatenation with leading numeric
  operands.
- Removed tracked `.pyc` and `__pycache__` files from version control.
