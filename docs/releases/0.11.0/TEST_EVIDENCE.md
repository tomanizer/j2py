# 0.11.0 test evidence

Measured on 24 December 2026 with the implementation at `546bc8c` and
0.11.0 metadata. The gate counts include the
[packaging regression](CANDIDATE_EVIDENCE.md#source-archive-contents).
The unit of evidence is a signature and a distinct typed input.
Repeated runs, overlapping cases and generated probes do not expand the
count of real methods.

## Four complete input domains

The fresh translations matched the reviewed cases below. A separate run
compared every reviewed expectation with the original Java on JDK 11.0.2.
The combined 196,612 inputs yielded 131,086 returns and 65,526 throws.
No reviewed expectation disagreed with the JVM.

| Commons Lang signature | Distinct inputs | Outcome |
|---|---:|---|
| `BooleanUtils.compare(boolean,boolean)` | 4 | All pairs matched |
| `CharUtils.isAscii(char)` | 65,536 | All UTF-16 code units matched |
| `CharUtils.isAsciiAlphanumeric(char)` | 65,536 | All UTF-16 code units matched |
| `CharUtils.toIntValue(char)` | 65,536 | Ten digits returned integers. Every other input threw `IllegalArgumentException`, mapped to `ValueError`. |

Run from the repo after [preparing the pinned sources](../../CORPUS_SCOREBOARD.md).
Use the shared `J2PY_CORPUS_ROOT` in a worktree. Review the code first.
The CharUtils command runs Java with your permissions.

```bash
work=$(mktemp -d)
cases=tests/fixtures/equivalence/cases
src=tests/fixtures/equivalence
uv run j2py verify "$src/BooleanUtils.java" --execute --cases-dir "$cases" \
  --export-tests "$work/b" --report "$work/b.html"
uv run j2py verify "$src/CharUtils.java" --execute --cases-dir "$cases" \
  --jvm-reference --jvm-sourcepath "${J2PY_CORPUS_ROOT:-.}/.corpus/commons-lang/src/main/java" \
  --export-tests "$work/c" --report "$work/c.html"
uv run --extra test python -I -m pytest -q --import-mode=importlib \
  "$work/b/BooleanUtils.compare/replay.py" "$work/c/CharUtils.isAscii/replay.py" \
  "$work/c/CharUtils.isAsciiAlphanumeric/replay.py" "$work/c/CharUtils.toIntValue.f2468a82/replay.py"
```

The JVM option supplies generated boundary outcomes. It leaves the reviewed
cases intact. To independently check the full domains against the pinned
Java, run this additional command from the same checkout.

```bash
uv run python - <<'PY'
import json
import os
from pathlib import Path
from j2py.equivalence import method_reference, method_replay, methods
from j2py.state import sha256_file

root = Path(os.getenv("J2PY_CORPUS_ROOT", ".")) / ".corpus/commons-lang/src/main/java"
for name in ("BooleanUtils.compare", "CharUtils.isAscii",
             "CharUtils.isAsciiAlphanumeric", "CharUtils.toIntValue"):
    source = root / "org/apache/commons/lang3" / (name.split(".")[0] + ".java")
    path = Path("tests/fixtures/equivalence/cases", name + ".json")
    sig = json.loads(path.read_bytes())["signature"]
    cases = methods.reviewed_cases(path, signature=sig, java_digest=sha256_file(source))
    _, args, result = method_replay.parse_signature(sig)
    rows = [(p, c["expected"]) for c in cases for p in method_replay.expand(c, args, result)]
    inputs = [p for p, _ in rows]
    size = 4 if name == "BooleanUtils.compare" else 65536
    assert len(rows) == len({json.dumps(p) for p in inputs}) == size
    _, actual = method_reference.capture(sig, [source], inputs, sourcepath=str(root))
    assert actual == [expected for _, expected in rows], sig
    print(sig, size, sum(outcome[0] == "throw" for outcome in actual), "throws")
PY
```

## What did not pass

The full reports include other methods. Standalone replay used pytest in a
separate environment with no j2py, `java` or `javac` on the path.

| Report | Verified | Divergent | Blocked | Untested | Standalone pytest |
|---|---:|---:|---:|---:|---|
| `BooleanUtils` with reviewed cases | 2 | 0 | 40 | 4 | 2 passed, 29 failed, 6 skipped. Nine signatures had no bundle. |
| `CharUtils` with reviewed cases and JVM boundaries | 12 | 0 | 11 | 0 | 12 passed, 11 failed |

All 40 replay failures in these two runs were blocked checks. For example,
`toChar(Character,char)` matched 110 inputs but still had an unresolved
`StringUtils` dependency. Two blocked Boolean methods had only untested
inputs and skipped replay. `BooleanUtils.toString(boolean,String,String)`
had three reviewed matches and 162 untested inputs.

Separate [single-method JVM runs](../../EQUIVALENCE_TESTING.md#jvm-reference-outcomes)
matched the 162 `toString` boundaries and all four `compare` pairs.
`negate(Boolean)` matched null but raised `AttributeError` for false and true.
`booleanValues()` was blocked. Standalone replay retained both failures
([#914](https://github.com/tomanizer/j2py/issues/914)).
Three reviewed Guava `Strings.padStart` cases also matched and replayed
without a JVM.

The [Jackson Core case study](../../CASE_STUDY_JACKSON_CORE_VERSION.md)
covers nine upstream ordering tests on the unpatched translation.
Only ten of their twelve exact comparison integers matched. Two negative
results had the right sign but a different magnitude. A separate Unicode
example reversed order. The reduced static probes produced 57 matches,
114 differences and nine blocked inputs. They add no upstream signatures.
The first five `compare` examples showed magnitude differences. Only the full
attempts revealed two sign reversals for `d83dde00` against `de00` and the
reverse pair. [Issue #931](https://github.com/tomanizer/j2py/issues/931)
tracks which examples the report selects.

## Audit regressions

The [original six cases](../../decisions/AUDIT-2026-12-17.md) passed
against the JVM and in pytest. A separate run on `5a37cb9` exposed eight
more discrepancies among 67 generated inputs. `length(null)` and seven
`lookup(null, i)` calls threw the wrong Python exception. Three negative
indices failed the bounds check before the null check.

[PR #935](https://github.com/tomanizer/j2py/pull/935) corrected all eight.
The Java expectations, case IDs and inputs were unchanged. All six
pre-fix bundles became stale. Combining the six original cases with the
generated ones gave 70 distinct matches. All six pytest exports passed.
The `LazyReads` control also matched 88 generated inputs across seven
methods. It checks that skipping a branch also skips its calls and index
updates. Neither fixture counts towards the pinned signature floor.

Reproduce the generated cases in a trusted checkout with a JDK.

```bash
work=$(mktemp -d)
for name in Probe LazyReads; do
  uv run j2py verify "tests/fixtures/java/$name.java" --execute \
    --jvm-reference --export-tests "$work/$name"
done
uv run --extra test python -I -m pytest -q --import-mode=importlib \
  "$work"/Probe/*/replay.py "$work"/LazyReads/*/replay.py
```

[ADR 0030](../../decisions/0030-null-receivers-on-reads.md) records
the evaluation rules and scope. The regression for `Ref.size` restores
the previous `len(values)` in a temporary bundle and checks that the
retained Java result still exposes the wrong exception.

## Scale and limits

[Commons Lang](https://github.com/apache/commons-lang/tree/29ccc7665f3bc5d84155a3092ab2209a053324e6)
and [Guava](https://github.com/google/guava/tree/f06690fa3e874f65515e8fd338a74d636e2c792f)
were pinned. Two static `j2py verify` runs per source root produced identical
JSON and HTML, no file errors, no source changes and no behavioural matches.

| Source root | Java files | Static methods listed | Blocked | Untested |
|---|---:|---:|---:|---:|
| `commons-lang/src/main/java` | 249 | 2,080 | 1,283 | 797 |
| `guava/guava/src` | 615 | 2,458 | 2,134 | 324 |

For the exploratory JUnit scan, pair `*Test.java` with the corresponding
source by relative path. Keep sources containing `public static ` and tests
containing `assert`. Count direct `assert Class.method(...)` drafts from
`harvest_file` by source and method name. Resolve a unique supported static
signature, keep exact literal cases that expand and deduplicate typed inputs
within each signature. These are candidates only.

| Test root | Pairs scanned | Method names | Drafts | Typed signatures | Distinct typed cases |
|---|---:|---:|---:|---:|---:|
| `commons-lang/src/test/java` | 99 | 182 | 838 | 87 | 559 |
| `guava/guava-tests/test` | 173 | 29 | 170 | 24 | 149 |
| Total | 272 | 211 | 1,008 | 111 | 708 |

### What changed with real dependencies

Of the 111 candidate signatures, 28 came from four files that matched
their copies in `tests/fixtures/equivalence` byte for byte. The verifier
ran 137 distinct JUnit inputs on the pinned `BooleanUtils`, `CharUtils`,
`NumberUtils` and Guava `Strings` sources without fixture stubs.
The local `StringUtils` fixture is an excerpt, so its methods were excluded.
No JVM ran in this experiment. The other 83 signatures remain candidates.

| Source files | Verified methods | Divergent methods | Blocked methods | Matching inputs | Divergent inputs | Blocked inputs |
|---|---:|---:|---:|---:|---:|---:|
| Target source only | 15 | 4 | 9 | 61 | 19 | 57 |
| Add two real dependencies where needed | 20 | 4 | 4 | 95 | 19 | 23 |

All 28 initial pytest replays agreed with the reports. A second run
retested the five methods that called the two helpers. Guava `Platform.java` unblocked nine
`nullToEmpty`, `emptyToNull` and `isNullOrEmpty` inputs. The full Commons Lang
`StringUtils.java` unblocked six `isDigits` and 19 `isParsable` inputs.
All five new bundles passed standalone replay. Omitting the helper from
the freshness check made each stale. The case IDs and expected results
stayed fixed. Count the two rows as runs on the same inputs.

Try the existing developer harvester on the reviewed pin.

```bash
base="${J2PY_CORPUS_ROOT:-.}/.corpus/guava"
work=$(mktemp -d)
uv run python -m tools.harvest.harvest_equivalence_tests \
  --test-source "$base/guava-tests/test/com/google/common/base/StringsTest.java" \
  --target-class Strings --java-fixture "$base/guava/src/com/google/common/base/Strings.java" \
  --verify-method 'nullToEmpty(String)' \
  --dependency "$base/guava/src/com/google/common/base/Platform.java" --export "$work/export"
uv run --extra test python -I -m pytest -q "$work/export/replay.py"
```

Three inputs match. Omit the `--dependency` option and its value in a
new run to observe three blocks. A single `createInteger(null)` match
says nothing about parsing a number. The four remaining blocked methods
reference boxed booleans. Guava
[repeat](https://github.com/tomanizer/j2py/issues/936) and
[three CharSequence methods](https://github.com/tomanizer/j2py/issues/937)
remain divergent. These results overlap the earlier checks and the curated
fixtures. They add no signatures to the public floor.

## Local gates

| Check | Result and interpretation |
|---|---|
| `make check` and `make ci-local-pr` | 3,830 passed and seven skipped on Python 3.11. Six exclusions cover `NumberUtils` suffix and octal cases. The optional Spring import runs separately with the extra. |
| `make test-equivalence` | 1,739 passed and six skipped. These tests also run in the standard suite. |
| `make equivalence-report` | 120/152 curated public signatures exercised. Excluding two synthetic signatures gives 118/11,057 across the pinned sources, 109/3,301 Commons Lang and 9/7,756 Guava. The Guava floor uses 614 files, excluding `Platform.java`. |
| `make test-behavior` | 86 Java/Python programs and five harness tests passed. |
| `make test-targets` | Nine strict expected failures covering null overloads, boxed booleans, Javadoc escapes and four Jackson gaps. |
| Dense corpus checks | All seven presets met the unchanged baselines. They measure structural breadth. |
| `make release-check` | See [candidate evidence](CANDIDATE_EVIDENCE.md) for distribution and install checks. |

Ran the same seven presets from the `v0.10.0` tag with the shared pins.
All 1,068 per-file metric records were unchanged. This counts rows across
presets, which can overlap. Both runs reported 427 annotation warnings in
`spring-app-dense` against a stored baseline of 230. The Commons Lang syntax
rate stayed at 199/200. [AnnotationUtils.java](https://github.com/tomanizer/j2py/issues/938)
emitted invalid Python for `Annotation.class::isAssignableFrom` despite
170 handled nodes and zero unhandled nodes. A reduced example compiled,
returned true on the JVM and was blocked with `syntax-error` by the verifier.

Fixtures can use explicit stubs such as `JavaBoolean`. A passing fixture
can therefore coexist with a blocked or divergent unassisted translation.
The public signature floor, node coverage and review confidence do not
measure the proportion of an application that behaves correctly.

## Where to inspect the checks

| Claim | Test or fixture |
|---|---|
| Verification, isolation and freshness | `tests/cli/test_verify.py`, `tests/harvest/test_harvest_equivalence_tests.py`, `tests/equivalence/` |
| Structural correspondence and semantic boundaries | `tests/translate/skeleton/` and `tests/targets/test_translation_targets.py` |
| Incremental safety and retained edits | `tests/test_pipeline.py` and `tests/cli/test_main.py` |
| Static assessment and reporting | `tests/test_doctor.py` and `tests/test_sarif.py` |
| Spring wiring | `tests/integration/test_petclinic_smoke.py` and `tests/wire/test_fastapi_target.py` |
| JDBC mapping | `tests/translate/test_jdbc_sqlalchemy_calls.py` and `tests/translate/test_jdbc_row_mapper.py` |
| JDBC boundary | `tests/translate/test_platform_imports.py::test_raw_jdbc_fixture_preserves_boundaries_without_java_imports` and `tests/fixtures/java/RawJdbcBoundary.java` |
| Optional dependencies | `tests/packaging/test_pyproject_dependencies.py` |

The default selection in `pyproject.toml` excludes `live_llm`.
`tests/llm/test_e2e_llm.py` is explicitly marked `live_llm`.
