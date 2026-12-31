# ADR 0036 — Map.put on Python dictionaries

**Date:** 2026-12-31
**Status:** Proposed

## Context

JDK maps become Python dictionaries, which have no `put` method. The rule
layer kept `names.put("key", "alpha")` and counted the call as handled. The
translation raised `AttributeError` when it reached the call.

A subscript assignment looks closer to ordinary Python, but it is a
statement, and Java code also uses the value that `put` returns. Python
evaluates the right side of `target()[key()] = value()` before the target
and key. Java evaluates the receiver, key and value from left to right.
Assigning to `None` raises `TypeError`, which the translated
`NullPointerException` handler does not catch.

## Decision

Lower a two-argument `put` to `_j2py_map_put(target, key, value)` in the
existing vendored runtime. The helper stores the entry and returns the
previous value, or `None` for a missing key or a stored null. Use it for
statements as well, so every call keeps the same order and null check.
A null map raises the configured `NullPointerException` mapping from
[ADR 0030](0030-null-receivers-on-reads.md) after the arguments run.

Apply the rule only when the receiver's Java class resolves to a map that
the configuration turns into a `dict`. A project class keeps its own `put`,
even when it is named `HashMap`. A `Hashtable` or `Properties` receiver
passes `allow_null=False`, because those classes reject null keys and
values. A `TreeMap` receiver adds a review warning. A dictionary keeps
insertion order and accepts a null key.

The declared type of the receiver decides these checks. A `Hashtable` or
`TreeMap` held in a variable of type `Map` gets the ordinary call.

## Consequences

Files that call `put` import one runtime helper. The generated call still
lines up with its Java source. A receiver whose type is unknown stays on
normal dispatch. The other `Map` methods need their own rules and are
tracked in [issue #968](https://github.com/tomanizer/j2py/issues/968).

`put` and `get` can both return null. A method that returns either one as
`String` still fails strict mypy, because its return annotation is `str`.

## References

- [Issue #967](https://github.com/tomanizer/j2py/issues/967)
- [ADR 0020 — JDK lowering](0020-jdk-lowering-vs-platform-boundary-stubs.md)
- [Java Language Specification §15.12.4, method invocation](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.12.4)
