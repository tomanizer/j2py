# j2py 0.11.0 candidate

You can now compare a static method with its Java original and keep a pytest
regression after the JVM is gone. Start with the
[four-input walkthrough](../../GETTING_STARTED.md#verify-a-static-method).
The command is opt-in. Ordinary translation and assessment run no method tests.

## What to look for

1. Run `j2py verify MyClass.java` to inventory the direct static methods of the
   class or interface named by the file. Review unsupported types and file errors.
2. Supply reviewed cases or, for trusted Java, capture expected outcomes in a
   local JVM. Use `--execute` with `--export-tests`. The verifier compares a
   fresh deterministic translation, including the helpers it can resolve.
3. Open the [report](../../CLI.md#j2py-verify). Check distinct inputs even for
   a verified method. For each divergent method, inspect up to five examples
   with the Java outcome, Python outcome and a pytest command.
4. Keep the whole bundle. Replay needs Python 3.11+ and pytest. Export afresh
   after a change and compare the expected values across revisions. Both
   versions can match their Java source while giving different answers.

With the pinned Commons Lang source, `BooleanUtils.compare` matched all four
boolean pairs. `BooleanUtils.negate(Boolean)` matched null but raised
`AttributeError` for both non-null inputs where Java returned a boolean.
The [Jackson Core study](../../CASE_STUDY_JACKSON_CORE_VERSION.md) also found
a Unicode ordering error despite nine passing upstream ordering tests.

[Supplying two real dependencies](TEST_EVIDENCE.md#what-changed-with-real-dependencies)
let five more methods pass their harvested checks. Four Guava methods
still diverged, including `Strings.repeat("", 4)`. Check which helpers
or stubs a fixture needs before relying on it.

Read the full `attempts.json` when diagnosing a divergence. Examples are
bounded and can miss a distinct failure. The tool does not automatically
shrink inputs. It can conservatively block an
[unreachable helper](https://github.com/tomanizer/j2py/issues/917).
[Null overload selection](https://github.com/tomanizer/j2py/issues/912)
and [boxed booleans](https://github.com/tomanizer/j2py/issues/914)
remain open translation gaps.

## Before upgrading

- Back up reviewed work. The version change invalidates incremental reuse.
  If the output contains an older `j2py_runtime.py`, an incremental run can
  stop even when nobody edited it. Regenerate into a new directory, compare
  both trees and carry over reviewed changes. `--overwrite-edits` replaces
  every listed conflict. Keep the new runtime with the new Python files.
  Replay covers the bundled translation. Test manual changes separately.
- Array element reads, known array lengths and UTF-16 string operations
  now use the mapped exception on a null receiver. Reads with index
  updates preserve short-circuit evaluation and earlier operands.
  See [the audit regressions](TEST_EVIDENCE.md#audit-regressions).
- The developer harvester now takes `--verify-method` instead of
  `--verify-capacity`. Recreate old bundles before relying on them for a new
  revision. [Check freshness](../../EQUIVALENCE_TESTING.md#stale-evidence)
  from a checkout.
- Keep unfamiliar projects in a separate, credential-free environment with
  no network or writable host mounts. The Python worker has limits
  [under ADR 0029](../../decisions/0029-method-verification-isolation.md).
  The JVM runs with your permissions. Inspect exported code before running it.

Building from a checkout with a shared uv cache now excludes cached copies
of project files. See the [archive comparison](CANDIDATE_EVIDENCE.md#source-archive-contents).

## Scope and evidence

Start with small, deterministic helpers. Instance methods and arbitrary object
graphs are outside this workflow. Missing dependencies can block a method
even when some inputs match. An untested input adds no evidence. A match says
what happened on that input. Coverage, confidence and human approval stay separate.
Keep validation enabled for review. For example, a
[class literal method reference](https://github.com/tomanizer/j2py/issues/938)
in Commons Lang still produces invalid Python despite full node coverage.

| Record | What it establishes |
|---|---|
| [docs/releases/0.11.0/TEST_EVIDENCE.md](TEST_EVIDENCE.md) | Pinned inputs, exceptions, blocked calls, counterexamples and test counts |
| [docs/releases/0.11.0/CANDIDATE_EVIDENCE.md](CANDIDATE_EVIDENCE.md) | Installation, upgrade, release gates and outstanding decisions |
| [docs/releases/0.11.0/PERFORMANCE_BASELINE.md](PERFORMANCE_BASELINE.md) | Local translation and validation timings |
| [Documentation audit](DOCUMENTATION_AUDIT.md) | CLI examples and provider review |
| [Diagnostic guide](DIAGNOSTICS_TODO_AUDIT.md) | Interpreting a skip, refusal or failed replay |
