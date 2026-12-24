# 0.11.0 candidate evidence

## Release decision

Recommend 0.11.0 as a beta for comparing small, trusted static methods.
It gives a reviewer an independent expected result, a concrete difference
and a portable regression. It cannot certify a component, run hostile code
safely or validate manually revised Python. See the
[test inventory](TEST_EVIDENCE.md) for the failures as well as the matches.

The [verification epic](https://github.com/tomanizer/j2py/issues/852)
has a working path from reviewed literals or JVM results to typed
comparisons, a report and a standalone test. The
[Jackson Core study](../../CASE_STUDY_JACKSON_CORE_VERSION.md) found
an ordering reversal that the original tests missed. That is the strongest
reason to keep the underlying attempts alongside the headline result.

Three limits matter for adoption. A missing binding can block a method
after many successful comparisons. The summary can hide a rarer kind of
failure among the first five examples
([#931](https://github.com/tomanizer/j2py/issues/931)). A reviewer still
has to compare expectations across versions and port a regression to
the maintained Python when it diverges from the generated snapshot.
Prioritise those review steps in the
[migration workflow](https://github.com/tomanizer/j2py/issues/853).

The candidate uses the implementation at `546bc8c`, the metadata from
[PR #939](https://github.com/tomanizer/j2py/pull/939) and the source
selection correction for [#940](https://github.com/tomanizer/j2py/issues/940).
The [checklist](../../RELEASING.md) separates the catalogue review from
`make release-check`. The [advisory](DOCUMENTATION_AUDIT.md#provider-review)
remains open. The candidate keeps the existing defaults.

## Build and installation

Ran `make release-check` on Python 3.11 and `make release-test` on 3.12.
The release gates include lock and version checks, the test suites, Spring
smoke, imports, archive hygiene and Twine checks. Distribution names are
`j2py_converter-0.11.0-py3-none-any.whl` and `j2py_converter-0.11.0.tar.gz`.
Run `uv run --extra test --extra spring pytest tests/packaging/test_pyproject_dependencies.py`
to exercise the optional imports too.

The [performance run](PERFORMANCE_BASELINE.md) used a shared four-CPU
machine under heavy load. The one-minute load average was 52 at the start
and 53 at the end. Treat the timings as observations from this host.
They cannot establish a speed change between versions.

Input representation matters for replay. During work on [PR #935](https://github.com/tomanizer/j2py/pull/935),
six pytest tests took 245 seconds to replay 2,124 individually supplied
`LazyReads` inputs alongside a local build. Each case started a new Python
process. A compact reviewed domain shares a worker across its values.
Use [domains](../../EQUIVALENCE_TESTING.md#reviewed-domains) for exhaustive
character checks.

### Source archive contents

At `a9528c0` the shared uv cache added 5,256 files to a build from the main
checkout. The previous guard accepted them. A separate reproduction added
12 files in a disposable checkout with sample caches and nested projects.
The new guard rejected both archives.

Built the corrected tree twice with `uv build --out-dir <output>`, first
from a clean copy and again after adding local files. To reproduce, put a Python file
in `.uv-cache/archive-v0/example/tests/`, one in `docs/.uv-cache/` and an
unrelated package in `scratch/clone/j2py/`. Compare the archive member lists
and SHA-256 digests. Both source archives contained the same 657 files,
including the Jackson notices and reviewed cases, and matched byte for byte.
The wheel was unchanged. All 140 package files in both formats matched
the checkout.

### Clean core install smoke

Installed the wheel on Python 3.11.14 and the source archive on 3.12.9
in separate environments outside the checkout. Both passed `uv pip check`,
`j2py --help`, `j2py verify --help` and the
[Gate walkthrough](../../GETTING_STARTED.md#verify-a-static-method).
Neither needed FastAPI, the OpenAI SDK, a validator, pytest or credentials
for verification. Ran replay separately with pytest only.

Changing `enabled && !locked` to `enabled && locked` changed two expected
values. Each version matched all four of its own JVM results. Both snapshots
replayed independently. The freshness check rejected the old bundle against
the new source, swapped observations and incomplete attempt records. Keep
the baseline expected outcomes to detect changed requirements.
[Cross-revision comparison](https://github.com/tomanizer/j2py/issues/932)
is a manual review step in this release.

### Upgrade from 0.10.0

Installed the source at tag `v0.10.0` (`6568f8c`), translated twice with
`--incremental --no-llm --no-validate`, then upgraded to the candidate wheel.
The `Gate` example needed no runtime helper. Its clean Python regenerated
once and was skipped on the next run. A separate
copy with a manual edit produced a conflict and exit 1. The Python and saved
state remained byte-identical to their pre-upgrade copies.

The `Probe` fixture also generates `j2py_runtime.py`. The candidate refused
to replace a differing runtime even when it was an untouched v0.10.0 copy.
An edited runtime and a separate edit to `Probe.py` also stopped the batch
with exit 1 and the correct conflict paths. All three output directories
remained byte-identical. A parallel translation into a fresh directory
ran successfully. [Issue #934](https://github.com/tomanizer/j2py/issues/934)
tracks recognition of unchanged generated helpers.

### Clean Spring extra install smoke

A third environment installed the 3.11 wheel with the Spring extra.
`j2py-wire --help` worked. Translated `SpringWiringController`,
`SpringJdbcConfiguration` and `JdbcTemplateSqlAlchemyScaffold` with the
wiring config. Two sidecars described 11 elements. Generated FastAPI wiring
compiled. Validation exited 1 with zero errors and one expected
`missing-session-factory` warning. The application must supply the factory.

## Publication boundary

Create the GitHub release tag only after the final release PR is green and merged.
Publication requires separate approval. The package version in this checkout
does not establish availability on PyPI.
