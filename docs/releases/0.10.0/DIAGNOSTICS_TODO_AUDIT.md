# 0.10.0 diagnostic boundaries

Incremental output retains prior diagnostics. A skipped file supplies no fresh behavioural evidence. Review arithmetic warnings for unknown widths and verify string types before assuming UTF-16 offsets.

| Diagnostic or generated instruction | Reviewer action |
|---|---|
| `jdbc-boundary` | Configure `import_map/type_map` or supply the database adapter. |
| `spring-jdbc-boundary` | Check the SQLAlchemy Engine, Connection, or Session chosen for this application. |
| `spring-jdbc-sqlalchemy-todo` | A callback may require a manual mapper port. |
| `manually port JPQL query` or `manually port Spring Data derived query method` | Supply and test the repository query. |
| `Java parse errors detected; skipping LLM completion` | Repair the Java source before retrying. |
