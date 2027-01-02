# Translation Internals

This is the ownership map for deterministic translation code. Use it before adding a
helper or moving logic between modules.

## Pipeline Shape

The translation path is:

```text
parse -> analyze -> rule-layer skeleton -> optional LLM completion -> validation -> output
```

The rule layer lives mostly under `j2py/translate/`. `j2py/translate/skeleton.py` is the
orchestrating entry point for rule-based output, but new construct work should usually go
into the split modules below it.

## Module Ownership

| Module family | Owns |
|---------------|------|
| `classes/__init__.py` | Lazy package facade for class-level imports. |
| `classes/facade.py` | Class-level facade implementation and routing. |
| `classes/class_order.py` | Order of the classes in a file and nested classes written after their outermost class. |
| `classes/members.py` | Class-body member traversal. |
| `classes/methods.py` | Methods, constructors, parameters, and method body assembly. |
| `classes/fields.py` | Field declarations, class/static fields, and field annotations. |
| `classes/enums.py` | Java enum lowering. |
| `classes/interfaces.py` | Interfaces and abstract base behavior. |
| `classes/nested.py` | Nested type handling. |
| `stmt/__init__.py` | Lazy package facade for statement imports. |
| `stmt/facade.py` | Statement facade implementation and block routing. |
| `stmt/control.py` | `if`, loops, labels, break/continue, and related control flow. |
| `stmt/exceptions.py` | `try`, `catch`, `finally`, throws, and exception mapping. |
| `stmt/switch.py` | Statement-form switch handling. |
| `stmt/sync.py` | `synchronized` statement handling. |
| `expr/__init__.py` | Lazy package facade for expression imports. |
| `expr/facade.py` | Expression facade implementation. |
| `expr/calls.py` | Method-call router. |
| `expr/collection_calls.py` | Collection-like method calls. |
| `expr/jdk_calls.py` | JDK/platform call lowering that belongs in core. |
| `expr/static_calls.py` | Static and static-import calls. |
| `expr/ops.py` | Operator and conditional router, including ternary and unary expressions. |
| `expr/assignments.py` | Assignment expressions. |
| `expr/binary.py` | Binary operators and Java/Python operator differences. |
| `expr/switch.py` | Switch expressions. |
| `expr/access.py` | Field, array, and member access. |
| `expr/lambdas.py` | Lambda and functional expression shapes. |
| `expr/objects.py` | Object creation and constructor expressions. |
| `expr/types.py` | Casts, `instanceof`, class literals, and type expressions. |
| `stream/__init__.py` | Lazy package facade for stream imports. |
| `stream/facade.py` | Stream pipeline router, source-chain discovery, and item naming. |
| `stream/ops.py` | Stream intermediate operations. |
| `stream/collectors.py` | Stream terminal collectors. |
| `overload/__init__.py` | Lazy package facade for overload imports. |
| `overload/facade.py` | Overload facade implementation. |
| `overload/classification.py` | Overload group classification. |
| `overload/dispatch.py` | Runtime dispatch emission. |
| `overload/merge.py` | Merged overload body emission. |
| `overload/signatures.py` | Overload signature rendering and erasure helpers. |
| `overload/guards.py` | Runtime guard helpers. |
| `overload/equivalence.py` | Branch equivalence helpers. |
| `rules/` | Pure helpers for imports, literals, naming, static imports, and type mapping. |
| `runtime/` | Python runtime helpers required by emitted code. |
| `framework_dispatch.py` | The only translate-facing seam for opt-in framework lowering. |
| `../framework_plugins/` | Spring/JPA/JDBC, Bean Validation, SQLAlchemy, and annotation-map lowering implementations. |

## Choosing The Right Layer

Add a rule when the Java construct can be represented directly in reviewable Python.

Add a helper under `translate/rules/` when the logic is pure, reusable, and does not need
translation context. Naming, type mapping, literals, and import normalization belong here.

Add a runtime helper when emitted Python needs shared behavior that is not a simple syntax
translation. Runtime helpers must be small, documented by tests, and imported through
`TranslationDiagnostics.imports`.

Add a diagnostic when j2py can produce reviewable output but cannot prove semantic
equivalence, or when it must leave a manual port point visible.

Do not add framework behavior directly to core translation unless an ADR says it belongs
there. Framework-specific extraction belongs in `j2py/framework_plugins/`; translate
callers must go through `j2py.translate.framework_dispatch`. App assembly belongs in
`j2py-wire`.

## Runtime Helper Rules

Runtime helpers are part of generated-output behavior. Treat them as compatibility code:

- keep names stable once emitted by fixtures;
- add direct tests for helper behavior;
- add translation fixtures proving imports are emitted;
- run equivalence tests when a helper changes Java-visible semantics.

Relevant files:

- `j2py/translate/runtime/j2py_runtime.py`
- `tests/translate/test_runtime_dispatch.py`
- `tests/equivalence/`

## Validation

For local translation-rule changes:

```bash
pytest tests/translate -q
make check
```

For runtime-helper semantics:

```bash
pytest tests/translate/test_runtime_dispatch.py -q
make test-equivalence
```

For platform/JDK boundary changes:

```bash
pytest tests/translate/test_platform_imports.py tests/translate/test_runtime_dispatch.py -q
```

## Review Checklist

- The module changed is the owning module for that construct family.
- Shared logic is in a helper only when it is reusable and pure.
- Runtime helpers are tested directly and through generated output.
- Framework and application assembly behavior stays out of core translation.
- The generated Python remains line-level reviewable against the Java source.
