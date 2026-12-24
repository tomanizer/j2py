# 0.11.0 documentation audit

Checked on 24 December 2026 against the candidate wheel, the source install
and the implementation at `546bc8c` with 0.11.0 metadata.

- Compared installed help and actual output with the
  [CLI reference](../../CLI.md#j2py-verify). Ran the first single-file example
  with `--output` and `--no-open`. The comparison reused the existing Python.
- Ran the [verification walkthrough](../../GETTING_STARTED.md#verify-a-static-method)
  outside the repository. Confirmed one static inventory row, four distinct
  matches, the HTML count, `verification.json` and one standalone pytest test.
  Also checked no reference, no JDK and an edited source.
- Checked the [review guide](../../OUTPUT_REVIEW.md#behavioural-evidence) against
  partial matches, unresolved dependencies and retained bundles. A method can be
  verified with untested inputs. A review decision cannot erase a discrepancy.
- Checked the Spring plugin configuration and the generated FastAPI wiring
  against the documented application boundary. The database session still
  needs an owner.
- Distinguished proposed suite instrumentation from the implemented
  [oracle paths](../../EQUIVALENCE_TESTING.md). The
  [behaviour corpus](../../BEHAVIOR_CORPUS.md) counts programs separately
  from harness tests.

## Provider review

The separate `make llm-default-check` catalogue check returned non-zero.
It reported `claude-sonnet-5-6` as newer than `claude-sonnet-5-5` and
`gpt-6.2-sol` as current in its line. No model completions were requested.
Keep the configured defaults for this candidate. A catalogue listing alone
does not establish request compatibility, cost or translation quality.

[Issue #928](https://github.com/tomanizer/j2py/issues/928) tracks that
review and the cost assumptions for the Gemini alias. See the
[Anthropic model catalogue](https://platform.claude.com/docs/en/models/overview),
[Google model lifecycle](https://aistudio.google.com/docs/deprecations)
and [Google pricing](https://aistudio.google.com/docs/pricing#gemini-3.6-flash).
Treat provider estimates as provisional. Verification itself needs no model.
