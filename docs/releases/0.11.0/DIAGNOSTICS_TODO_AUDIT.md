# 0.11.0 diagnostics and TODO review

## Reading a verification report

A zero exit code can include blocked methods, untested inputs and file errors.
Check `verification.json` before deciding to migrate a method. Unsupported
signatures have no replay bundle. Reported inputs are distinct within a signature.

| Seen in the candidate | Reviewer action |
|---|---|
| `no-reference` | Supply an independent expected outcome. Generated Python cannot supply it. |
| `jvm-unavailable` | Install a JDK for trusted capture or supply reviewed cases. |
| `dependency:org.apache.commons.lang3.Boolean` | Inspect the missing binding. An invented class or a test stub can mask the translation error. |
| `overload-dispatch-failed` | Inspect the selected signature. The dispatcher may have rejected a valid Java null. |
| `return-versus-throw` | Replay the reported input. For `BooleanUtils.negate(false)` Java returned true and Python raised `AttributeError`. |
| `attempts-changed` | Keep the old directory for diagnosis. Re-export into an empty directory and check its source and policy. |

A pytest failure can mean a blocked call or a divergence. Pytest skips a
bundle with only untested inputs, even when the method report names an
unresolved dependency. This happened with `BooleanUtils.negate` and
`toBooleanObject(String)` without JVM capture. Do not count skips as matches.

## Translation boundaries

Review diagnostics even when every node was handled. A skipped incremental
file retains previous warnings without adding a behavioural observation.

| Diagnostic or generated instruction | Reviewer action |
|---|---|
| `jdbc-boundary` | Supply a tested adapter using `import_map/type_map`. |
| `spring-jdbc-boundary` | Check whether this code needs a SQLAlchemy Engine, Connection, or Session. |
| `spring-jdbc-sqlalchemy-todo` | Review callback semantics and plan a manual mapper port. |
| `manually port JPQL query` or `manually port Spring Data derived query method` | Supply the query and test it against representative data. |
| `Java parse errors detected; skipping LLM completion` | Correct the Java input before retrying. |
| `missing-session-factory` | Provide a session factory and replace the generated `get_session` stub before deployment. |
