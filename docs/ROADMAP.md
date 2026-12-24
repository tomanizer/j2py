# j2py 1.0 — Verified Migration

Help a team port a Java component, demonstrate which inputs still behave the same
and preserve reviewed Python when Java changes. Start with the
[December audit](decisions/AUDIT-2026-12-17.md). GitHub owns task status and
dependencies. Find the [programme and epics](https://github.com/tomanizer/j2py/issues?q=is%3Aissue+label%3Aepic)
and [ready work](https://github.com/tomanizer/j2py/issues?q=is%3Aissue+is%3Aopen+label%3Aagent-ready).

## Release outcomes

| Milestone | User outcome | Evidence for moving on |
|---|---|---|
| 0.10.0 | Resume translation without losing work | Detect edits before writing, invalidate stale state, retain warnings, allow offline startup and cover the six boundary cases |
| 0.11.0 | Compare a method with its Java original | Report matching inputs, small counterexamples and [replayable pytest cases](releases/0.11.0/TEST_EVIDENCE.md) |
| 0.12.0 | Port a component while Java evolves | Dependency waves, conflict previews, human decisions and a shared CLI and HTML review record |
| 1.0.0 | Repeat an independently demonstrated migration | Stable public contracts, documented limitations, reproducible case studies and measured onboarding |

Six workstreams span these releases. Migration safety precedes synchronisation.
Semantic correctness supplies examples to automated verification. Verification
feeds migration planning and developer review. Real-world validation tests these
capabilities together, starting with [Jackson Core](https://github.com/tomanizer/j2py/issues/659).
Evaluate [Picocli](https://github.com/tomanizer/j2py/issues/660) after the first pilot.
Keep [multiple data sources](https://github.com/tomanizer/j2py/issues/636) demand-led.

## Quality scoreboard

These are candidate targets. Record measured results and commit IDs in each
release's test evidence. Keep original denominators when comparing releases.

| Measure | Baseline at 1592ed8 | Proposed 1.0 target | How to measure |
|---|---|---|---|
| Dense node coverage | 98–100% reported | Maintain per-preset floors | Committed corpus gates |
| Exercised public signatures | 120/152 curated, 118/11,057 pinned | 1,000+ across expanded fixtures | make equivalence-report, separate synthetic signatures |
| Behaviour programs | 86 | 500+ | Count Main.java cases and run make test-behavior |
| Unresolved audit discrepancies | 6 | 0 | Replay each input and check result or explicit unsupported diagnostic |
| Silent edit losses and config mismatches | 1 each reproduced | 0 in regression suite | Compare edits and clean versus incremental runs |
| Independent end-to-end migrations | Establish baseline | 3+ | Replay from pinned source through retained tests |
| First verified migration | Establish baseline | Under 10 minutes | Time a new user from install through first matched example |

Require a review status for every translated method, an offline path without
provider credentials or global cache writes, and regression tests users can keep.
Report diagnosed limitations separately from matches.

## Delivery and future opportunities

Choose an unblocked ready issue by priority. Keep two or three independent
changes active at most. Reproduce the issue, work in an isolated checkout, run
the repository gates, link the PR, review CI and conversations, then clean up
merged work. Refine later issues as the preceding work supplies evidence.

The 0.11.0 reports show up to five observed examples. Automatic input
shrinking remains a future option. Explore local replay of consented production
samples, learning mappings from approved edits, automated counterexample discovery,
organisation-specific rules, an editor workbench, financial and scientific pilots,
and effort estimation.
Test each idea with a migration team before scheduling it.
