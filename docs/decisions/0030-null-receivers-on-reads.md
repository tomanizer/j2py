# ADR 0030 — Null receivers on array and UTF-16 reads

**Date:** 2026-12-24
**Status:** Accepted

## Context

The original audit tested a negative index on a populated array. JVM
verification of the same method found an additional case. Reading
`values[-1]` when `values` is null throws `NullPointerException` in Java.
Checking the index first raised `IndexError` in Python. A non-negative
index or `length()` on a null string raised `TypeError`. Neither exception
selected the default translated null handler.

## Decision

Extend [ADR 0028](0028-java-boundary-operations.md). Lower an array value
read to `_j2py_array_get(values, index)` in the existing vendored runtime.
Evaluate the array and index once in source order. If the index needs
preceding statements, save the array before them. An exception from either
operand propagates. The helper checks for null before calling the existing
negative-index guard. The subscript still checks the upper bound.
For a known array, lower `values.length` to `_j2py_array_length(values)`.
The same null check precedes the element count. Array length stays
independent of UTF-16 code units.

When a read requires statements, evaluate preceding operands and method
arguments before those statements, including the instance receiver.
For example, in `first() + load()[++i]`, a failure in `first()` prevents
the call to `load()`. Capture earlier values once. Constructor handlers
reuse the translated arguments so an increment cannot be emitted twice.
Bind a computed string slice offset at its first use in the slice.

Keep operand statements inside the selected branch of `&&`, `||` and
`?:`. For example, `enabled && load()[++i] > 0` must skip both the call
and the increment when disabled. Use an explicit branch and a temporary
only when the conditional operand requires statements. Run condition
statements each time the loop tests its guard. Keep ordinary conditions
as expressions.

Use the JDK identity `java.lang.NullPointerException` for this null check
and for the UTF-16 helpers behind `length`, `charAt`, `substring` and
`codePointAt`. Default to `AttributeError`. Pass an explicit built-in
exception class for a configured override. Warn on unsupported mappings.
Keep the verifier's comparison policy unchanged.

## Consequences

A translated catch can distinguish a missing receiver from an invalid index.
Even a constant index now needs the runtime helper. Regenerate the runtime
with the translation. Keep subscripts on assignment targets and keep
collection calls separate. This decision covers value reads. Array stores,
compound updates and other kinds of null dereference have their own
evaluation rules.

## References

- [Issue #933](https://github.com/tomanizer/j2py/issues/933)
- [Java Language Specification §15.7, evaluation order](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.7)
- [Java Language Specification §15.10.4, array access](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.10.4)
- [Java Language Specification §§15.23–15.25, conditional operators](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.23)
- [Java Language Specification §15.12.4, method invocation](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.12.4)
