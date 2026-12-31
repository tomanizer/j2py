# ADR 0034 — Boolean results for isEmpty calls

**Date:** 2026-12-30
**Status:** Proposed

## Context

Jackson Core's `Version.isSnapshot()` returns
`(_snapshotInfo != null) && !_snapshotInfo.isEmpty()`. Lowering the inner
call to `not value` let the negation rule cancel both operators. Python's
`and` then returned the actual string for a non-null qualifier. An empty
string and a non-empty qualifier both selected the expected branch, so
testing only the branch missed the wrong return type. The same issue
affected lists, sets and maps. A direct call on null also lost the Java
exception.

## Decision

Lower supported no-argument string and collection calls to
`_j2py_is_empty(receiver)` in the existing vendored runtime. Check for
null with the configured `NullPointerException` mapping from
[ADR 0030](0030-null-receivers-on-reads.md). Compare the length with
zero to produce a boolean. Keep negation and short-circuit operators in
the translated expression so the receiver runs once, only when reached.

Keep direct dispatch for declared project methods. An untyped stream
element can also carry a project method. For that case the helper looks
for the configured method name (`is_empty` or `isEmpty`) before using
the object's length. A project method can return a different type.
Keep its actual value, even when the stream element type is unknown.
A receiver with neither raises `TypeError`.

The runtime models for `Optional` and `StringBuilder` expose their own
emptiness checks under both naming conventions. A present optional value
can itself be an empty string. A builder's capacity and empty appends do
not contribute to its content. A Java `char` or boxed `Character` selects
the integer capacity overload. A `String` supplies initial text. When
the argument could select either, record a translation gap. Constructors
reject null and map a negative capacity to `ValueError` by default.
A ranged append uses UTF-16 endpoints for a sequence and a count after
the offset for a character array. A configured collection such as a
`MultiValueMap` mapped to a Python dictionary uses the dictionary's size.

Group boolean operands after lowering. For example, `equals` and `contains`
can become Python comparisons. Leaving those ungrouped can accidentally
chain two comparisons. Split long guards at the outer logical operator
and preserve both operands and their order.

## Consequences

The generated expression needs a runtime import. A string and a list
now yield booleans when assigned, returned or used in a condition. The
rule does not introduce general Java collection emulation. The ordinary
test suite checks the original null-guarded probe, the Jackson class and
a Java/Python fixture. A JVM fixture checks the resulting values and
direct null dereference.

## References

- [Issue #921](https://github.com/tomanizer/j2py/issues/921)
- [Jackson Core Version migration](../CASE_STUDY_JACKSON_CORE_VERSION.md)
- [ADR 0020 — JDK lowering](0020-jdk-lowering-vs-platform-boundary-stubs.md)
