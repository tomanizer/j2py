# 0.10.0 documentation audit

Checked installed translate help against the CLI options in j2py/cli/translate.py. The removal argument accepts one relative path. Overwriting edits requires an explicit flag. Both options appear in the release notes. The install examples use the j2py-converter distribution.

Checked the Spring wiring configuration fixture against generated FastAPI modules. Application owners still supply the database session factory. The generated Probe example requires the emitted runtime module.

The separate `make llm-default-check` catalog review confirmed the Anthropic and OpenAI defaults in the changelog on 18 December 2026. No completion requests were used.
