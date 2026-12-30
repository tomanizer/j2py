# ADR 0032 — Keep two-argument stream comparators

**Date:** 2026-12-29
**Status:** Accepted

## Context

The stream translator treated a Java comparator as a one-argument key
extractor. When translation failed, it emitted a natural sort. Even a test
that checked for a call to `sorted` missed a reversed result.

## Decision

Use Python's `functools.cmp_to_key` for supported comparators. Translate
the lambda's two parameters in their own scope. An explicit parameter
type determines overload selection, even when it accepts a supertype of
the stream element. For inferred parameters, retain the element type for
signed arithmetic, remainder and string operations. Read an upper
bound such as `? extends Integer` as its declared type. For a nested sort,
bind the enclosing lambda values when creating the sort key so the
comparator sees the current outer element and uses its Java type for
arithmetic. Keep equal items in encounter order. Preserve a plain
`sorted()` call when there was no argument. Record a gap with the
original comparator for unsupported forms. This includes captures whose Java
type is unknown after a preceding map or flatMap. A Python `int` annotation
alone cannot distinguish a Java `int` from a `long`.

Resolve the receiver before treating `Integer::compare` or `String::compareTo`
as a JDK method. A variable, imported project class or nested class can
shadow either name, including when its Python import is suppressed. Group
an inlined comparison so that negation applies to the entire result. For
`Integer.compare` with computed keys, pass both expressions to a runtime
helper. It evaluates the keys once in order and keeps conditional expressions
grouped.

For `String::compareTo` and direct string comparisons in comparator lambdas,
use the vendored runtime's UTF-16 encoding from
[ADR 0028](0028-java-boundary-operations.md). Return the difference of the
first differing unsigned units or, for a common prefix, the length difference
in units. A supplementary character can sort before a character from the
basic multilingual plane. The Jackson example compares U+1F600 with U+E000.

Use the same units for `indexOf` keys on a known String parameter. Search
for text or a code point starting at a UTF-16 offset. Only consider matches
on code unit boundaries. In a stream ordered by the position of `x`,
`ax` precedes `😀x`. For `Integer.compare`, check for null on comparison.
A singleton list does not invoke the comparator.

## Consequences

The comparator remains visible in the generated call. Sorting can invoke it
many times. As in Java, comparators should be stateless and obey the comparator
contract. Compound comparator factories, block lambdas and expressions
that require a separate local helper need review. For example, a pattern
switch helper emitted outside the comparator cannot read its operands.
Report a gap for shifts in comparator keys until the operator rules preserve
signed widths and masked distances. For example, Java makes `1073741824 << 1`
negative. Also defer `lastIndexOf` and unproven `indexOf` receivers.
This decision covers explicit stream comparators. It leaves general
`String.compareTo` calls and the existing natural-order path unchanged.

## References

- [Issue #952](https://github.com/tomanizer/j2py/issues/952)
- [Jackson Core Version case study](../CASE_STUDY_JACKSON_CORE_VERSION.md)
- [Java Stream.sorted](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/stream/Stream.html#sorted(java.util.Comparator))
- [Java String.compareTo](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/lang/String.html#compareTo(java.lang.String))
- [Python cmp_to_key](https://docs.python.org/3.11/library/functools.html#functools.cmp_to_key)
