# Jackson Core Version

All nine upstream ordering tests passed when the translator still reversed a
pair of Unicode qualifiers. The rule for [String comparison](https://github.com/tomanizer/j2py/issues/922)
now preserves the exact Java result. This
[case study](https://github.com/tomanizer/j2py/issues/659) shows how to check
the difference without migrating a parser.

## Run the unpatched class

The [fixture](../tests/fixtures/case_study/jackson_core_version/NOTICE.md) pins
[Jackson Core 2.18.2](https://github.com/FasterXML/jackson-core/tree/fc1bc9382c4405c789b7757dc2dae19c9c3b2317)
at `fc1bc9382c4405c789b7757dc2dae19c9c3b2317` under the Apache License 2.0.
This is the same release line as the separate Jackson Databind corpus.
The production closure is one file, [Version.java](../tests/fixtures/case_study/jackson_core_version/java/Version.java).
It needs no Jackson parser, stream I/O or serialization code.

```sh
uv run --extra test pytest -q tests/case_study/test_jackson_core_version_case_study.py
```

The [harness](../tests/case_study/jackson_core_version_harness.py) runs `translate_file` at test time with
`use_llm=False` and `validate=False`, then loads its output with the shared
equivalence harness. It executes only the reviewed fixture. No JDK, network or
corpus checkout is needed once the test dependencies are installed.

| What the passing pytest items cover | Items |
|---|---:|
| Upstream ordering cases, including an exact minor-version difference of 263, group and artifact order, and snapshot precedence | 9 |
| Exact group, artifact and snapshot differences checked in both directions | 4 |
| Upstream `equalsAndHashCode` on distinct versions with equal fields | 1 |
| Exact JVM hashes for empty, null, qualified and overflowing versions | 4 |
| Self, null and subclass comparison plus a change to each of six fields | 7 |
| Independently derived checks of singleton identity, the short constructor, getters and labels | 3 |
| Exact boolean snapshot results for null, empty and non-empty qualifiers | 3 |
| Fixture digests, rule-only translation and the loader inventory | 3 |

Before the correction, the translated `is_snapshot()` returned a string for
any non-null qualifier. The label tests passed because an empty string
selected the same branch as `False`. The additional tests check the value
and its type. The unpatched class matched 16 of 16 JVM observations on
Python 3.11 and 3.12. All nine reduced inputs also passed.

The [pytest port](../tests/case_study/test_jackson_core_version_case_study.py) covers all ten
[upstream tests](../tests/fixtures/case_study/jackson_core_version/java/VersionClassTest.java).
For example, an unknown version sorts after `0.-263.-1820` by exactly 263.
For snapshot comparisons the upstream tests check the sign in each direction.

We captured the exact JVM result of each of the twelve comparisons in those
nine tests. At [`c1e0e45`](https://github.com/tomanizer/j2py/commit/c1e0e45587bf8bbcba632536691138e843b17b36)
the unmodified Python matched ten integers. Comparing an empty group or
artifact ID with `"//0.0.0"` returned −7 in Java and −1 in Python. Both
satisfied the upstream assertion `< 0`. The current translation matches all
twelve integers.

We also varied one field at a time, holding the other two constant. The
fourteen values were null, the empty string, `a`, `alpha`, `zeta`, U+1F600,
U+E000, the isolated units D83D and DE00, U+0000, `a` followed separately by
U+1F600, D83D and U+E000, and `//0.0.0`. Testing every ordered pair in the
group, artifact and snapshot fields gives 588 comparisons. The old output
matched 160 exact results and reversed 18 orderings. The new output matched
all 588 on Python 3.11 and 3.12 against JDK 11. This experiment used the
pinned class and its translated methods directly. The static verifier covers
the separate reduced examples below.

The restored `equalsAndHashCode` test checks both directions and compares
the two hashes. An independent assertion checks that their value is 2.
For `Version(2, 18, 2, "rc-1", "com.fasterxml.jackson", "jackson-core")`,
the expected signed hash is −1063863816. A subclass with the same fields
still compares unequal in either direction.

JUnit, `JUnit5TestBase` and Java serialization are outside this exercise. The harness supplies **zero external stubs** and
**zero residual translator patches**. A test checks the exact source and
empty injected globals passed to the loader.

## What a reviewer sees

In the original comparison probe, 42 of 81 pairs differed. The first five
differences all had the right sign. Two later inputs reversed the ordering.
For UTF-16 units `d83dde00` and `de00`, Java returned −1475 and Python +1.
Reversing the operands gave +1475 and −1. The
[report](EQUIVALENCE_TESTING.md#verify-a-file-or-directory) now shows both
reversals among five distinct examples, with 37 omitted. In this run all 42
differences are available in `VersionQualifierProbe.compare/attempts.json`.
The selection uses observed outcomes only. It needs no rerun and assumes no
ordering contract for other integer methods.

The deterministic translation handled 78 of 78 recorded nodes, with zero
TODOs and review confidence 0.99. Of the 13 warnings, six record preserved
comments, four dropped `@Override`, two dropped `@Deprecated` and one
calls out a reference cast.
None of these counts establishes a behavioral match.

`j2py verify` currently accepts static methods with supported input and
return types. A static inventory of this class lists `unknownVersion()` as
`blocked` with `unsupported-type:Version`. The ordering tests above exercise
instance methods in a reviewed test harness. They add no signatures to the
CLI or pinned-library coverage totals.

## Reproduce the four gaps

These four reductions preserve the original failure cases as the rules improve.

[VersionQualifierProbe.java](../tests/fixtures/java/targets/VersionQualifierProbe.java) reduces four expressions
to static calls with supported signatures. It is a diagnostic fixture. Keep
its results separate from the upstream class. The following commands run
the reviewed Java and translated Python. Reference capture needs a JDK.
Inspect the fixture before use.
Use an isolated, credential-free environment for unfamiliar projects.

```sh
uv run j2py verify tests/fixtures/case_study/jackson_core_version/java/Version.java
work=$(mktemp -d)
rc=0
uv run j2py verify tests/fixtures/java/targets/VersionQualifierProbe.java \
    --execute --jvm-reference --export-tests "$work/tests" \
    --report "$work/review.html" --json "$work/summary.json" || rc=$?
printf 'Verification exit code %s\n' "$rc"
```

Review the newly generated Python, dependencies, cases and replay code
before running any exported tests. Choose a method marked verified in
this checkout. For example, when `isSnapshot` is verified, check it in
a separate environment with only pytest installed.

```sh
python -I -m pytest -q --import-mode=importlib "$work"/tests/VersionQualifierProbe.isSnapshot/replay.py
```

The table shows results for each independent reduction. A single divergent
method makes verification exit 1. Inspect the individual results even when
some already match all their inputs. The original run at
[`c1e0e45`](https://github.com/tomanizer/j2py/commit/c1e0e45587bf8bbcba632536691138e843b17b36)
used JDK 11.0.2 and Python 3.11.14. It had three divergent methods and
one blocked method.

| Reduced method | Matching inputs | Divergent | Blocked | Counterexample or missing dependency |
|---|---:|---:|---:|---|
| [isSnapshot](https://github.com/tomanizer/j2py/issues/921) | 9 | 0 | 0 | A null or empty qualifier now returns `False`. A non-empty one returns `True`. |
| [compare](https://github.com/tomanizer/j2py/issues/922) | 81 | 0 | 0 | The empty string compared with 😀 now returns −2. |
| [hashOf](https://github.com/tomanizer/j2py/issues/923) | 9 | 0 | 0 | A null argument returns 0. The other strings use UTF-16 units. |
| [sameType](https://github.com/tomanizer/j2py/issues/924) | 81 | 0 | 0 | The guard covers 17 null cases. All 64 non-null pairs have the same runtime class. |

The original run blocked all nine hashes on `dependency:Objects` and
raised `AttributeError` on the 64 non-null class comparisons. The boundary
cases above use a JVM reference. Checking the contents of an export does
not establish that its standalone pytest replay ran.

The 180 inputs are generated boundary cases. Each corrected method moves
from a strict expected failure under `make test-targets` to an ordinary
regression test. The tests retain known Java results, including a pair
outside the generated set. For otherwise equal versions with qualifiers
U+1F600 and U+E000, Java compares the first UTF-16 units
(`0xD83D - 0xE000 = -1987`). Python code-point ordering previously returned
+1. For `"alpha"` versus `"zeta"`, the difference is −25. Checking the sign
alone would have accepted −1.

## What the migration established

A separate run against JDK 11 exercised the unmodified class on Python
3.11 and 3.12. Each result had to match both the value and the return type.
The counts below are per Python version. The earlier translation came from
[`c1e0e45`](https://github.com/tomanizer/j2py/commit/c1e0e45587bf8bbcba632536691138e843b17b36).

| Exact results on the original class | Earlier | After all four fixes |
|---|---:|---:|
| Calls from the nine ordering tests | 10/12 | 12/12 |
| Ordering boundaries | 160/588 | 588/588 |
| Snapshot flags | 2/16 | 16/16 |
| Hash values | 0/16 | 16/16 |
| Equality, including self, null and subclasses | 32/336 | 336/336 |
| **Total** | **204/968** | **968/968** |

These observations are separate from the static probe and the checked-in
pytest count. The harness exercises a finite set of values. Keep the
Unicode and equality checks when assessing a larger component. `JsonPointer`
would share these risks and add navigation logic. Keep
`JsonLocation`, `Base64Variant`, parser and generator state, databinding
and storage formats outside this result.
