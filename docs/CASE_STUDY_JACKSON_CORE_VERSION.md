# Jackson Core Version

The translated class passes all nine upstream ordering tests and still
puts a pair of Unicode qualifiers in the wrong order. This
[case study](https://github.com/tomanizer/j2py/issues/659) shows how to find
that difference without migrating a parser.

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

| What the 15 passing pytest items cover | Items |
|---|---:|
| Upstream ordering cases, including an exact minor-version difference of 263, group and artifact order, and snapshot precedence | 9 |
| Independently derived checks of singleton identity, the short constructor, getters and labels | 3 |
| Fixture digests, rule-only translation and the loader inventory | 3 |

The [pytest port](../tests/case_study/test_jackson_core_version_case_study.py) covers nine of the ten
[upstream tests](../tests/fixtures/case_study/jackson_core_version/java/VersionClassTest.java).
For example, an unknown version sorts after `0.-263.-1820` by exactly 263.
For snapshot comparisons the upstream tests check the sign in each direction.

A separate JVM check captured the integer result of each of the twelve
comparisons in those nine tests. The unmodified Python matched ten integers.
The two other calls compare an empty group or artifact ID with `"//0.0.0"`.
Java returns −7 and Python returns −1. Both satisfy the upstream assertion
`< 0`. This matters if a caller records or reuses the difference.
The check used the verifier's JVM driver for the reference array and the
case-study harness for Python. The static verifier itself blocks object
construction as described below.

The remaining test, `equalsAndHashCode`, cannot run to completion.
The translated class has no `get_class` method and its `hash_code` calls
an unresolved `Objects`. JUnit, `JUnit5TestBase` and Java serialization
are outside the test. The harness supplies **zero external stubs** and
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
TODOs and review confidence 0.99. Of the 16 warnings, six record preserved
comments, four dropped `@Override`, two dropped `@Deprecated`, three flag
unknown arithmetic widths in the hash and one calls out a reference cast.
None of these counts establishes a behavioral match.

`j2py verify` currently accepts static methods with supported input and
return types. A static inventory of this class lists `unknownVersion()` as
`blocked` with `unsupported-type:Version`. The ordering tests above exercise
instance methods in a reviewed test harness. They add no signatures to the
CLI or pinned-library coverage totals.

## Reproduce the four gaps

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
test "$rc" = 1
uv run --extra test python -I -m pytest -q --import-mode=importlib "$work"/tests/VersionQualifierProbe.*/replay.py
```

With JDK 11.0.2 and Python 3.11.14, verification exited 1 for the three
divergent methods. All four pytest replays failed as expected, including the
blocked hash. A separate pytest-only environment without Java or j2py
reproduced those verdicts from the exported directories.

| Reduced method | Matching inputs | Divergent | Blocked | Counterexample or missing dependency |
|---|---:|---:|---:|---|
| [isSnapshot](https://github.com/tomanizer/j2py/issues/921) | 1 | 8 | 0 | An empty qualifier returns `""` in Python. Java returns `false`. |
| [compare](https://github.com/tomanizer/j2py/issues/922) | 39 | 42 | 0 | Comparing the empty string to 😀 returns −2 in Java and −1 in Python. |
| [hashOf](https://github.com/tomanizer/j2py/issues/923) | 0 | 0 | 9 | `dependency:Objects` prevents comparison. |
| [sameType](https://github.com/tomanizer/j2py/issues/924) | 17 | 64 | 0 | Two non-null strings have the same Java class. Python raises `AttributeError`. |

The 180 inputs are generated boundary cases. A sampled match on a different
branch cannot clear these failures. `make test-targets` retains four strict
expected failures with independently known Java results, including a pair
outside the generated set. For otherwise equal versions with snapshot
qualifiers U+1F600 and U+E000, Java compares the first UTF-16 units
(`0xD83D - 0xE000 = -1987`). Python currently compares code points and
returns +1. Even when the sign agrees, `"alpha"` versus `"zeta"` returns
−25 in Java and −1 in Python.

**Recommendation.** Fix the four value semantics above and restore the
equality and hash test before expanding to `JsonPointer`. A second class
would share the string and equality risks and add navigation logic. Keep
`JsonLocation`, `Base64Variant`, parser and generator state, databinding
and storage formats outside this result.
