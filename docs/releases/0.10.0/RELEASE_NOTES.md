# j2py 0.10.0

Upgrade with `python -m pip install --upgrade j2py-converter==0.10.0`. The CLI and Python package remain `j2py`.

## Resume a migration safely

Incremental directory runs and directory watch detect edited Python before replacing it. Review the changed files first. Use `--overwrite-edits` only when you intend to replace your edits. Changes to configuration, version or run options invalidate stale translation state. Skipped files retain their earlier warnings and review evidence.

When a Java file moves or disappears, inspect the reported stale outputs. Use `--remove-stale PATH` with an incremental directory translation to remove one unchanged generated file. Directory watch only reports stale paths.

## Review Java behaviour

Six regression cases now cover negative integer division and remainder, signed overflow, null concatenation, negative array indices and UTF-16 length. Known strings also use UTF-16 offsets for charAt, codePointAt and substring. Keep the generated j2py_runtime.py alongside translated files. Review unresolved types, shifts, compound updates and floating conversions. UTF-16 conversion can be costly in tight loops.

## Provider changes

Offline startup defers provider cache creation. Anthropic accepts CLI credentials and handles thinking and refusal blocks. The Anthropic default is `claude-sonnet-5-5`. OpenAI uses `gpt-6.2-sol` on its own API. Set a model explicitly for other compatible endpoints. Pin the model to reproduce earlier runs.

## Evidence

- [Package and install checks](https://github.com/tomanizer/j2py/blob/v0.10.0/docs/releases/0.10.0/CANDIDATE_EVIDENCE.md)
- [Test inventory](https://github.com/tomanizer/j2py/blob/v0.10.0/docs/releases/0.10.0/TEST_EVIDENCE.md)
- [Local performance measurements](https://github.com/tomanizer/j2py/blob/v0.10.0/docs/releases/0.10.0/PERFORMANCE_BASELINE.md)
