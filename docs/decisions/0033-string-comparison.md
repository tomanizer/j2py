# ADR 0033 — Exact UTF-16 differences for String.compareTo

**Date:** 2026-12-30
**Status:** Accepted

## Context

All nine upstream ordering tests in the Jackson Core migration passed while
the translated `Version.compareTo` returned the wrong integer for two calls.
An empty group or artifact ID compared with `"//0.0.0"` returned −1 instead of
−7. Comparing U+1F600 with U+E000 exposed an ordering reversal. Java compares
the high surrogate 0xD83D with 0xE000 and returns −1987. Python compares the
full code points and places U+1F600 last.

## Decision

Resolve the receiver in the existing JDK call translator before lowering
a one-argument `compareTo`. A known `java.lang.String` receiver uses the
vendored `_j2py_utf16_compare` helper. Evaluate the receiver and argument
once in source order, then apply the configured `NullPointerException`
mapping to either null operand.

The existing `String.format` and `String.join` rules produce strings as well.
Resolve the owner before using a JDK factory so project classes and values
with the same name keep their own methods. A boxed `java.lang.Character`
contains one UTF-16 code unit. Reuse the same helper for its `compareTo`
to preserve the exact difference, including for an isolated surrogate.

For a declared map, resolve the value type of a lookup, including nested
generic types. A missing or null value is still a null receiver. Recognize
the single-argument integer and long decimal, binary and hexadecimal string
factories. Binary and hexadecimal use the unsigned Java bit pattern, even
when the value is negative. Keep project classes with the same names on
their own dispatch path.

An explicit no-argument `toString()` returns a Java string. When it forms
either operand, check its receiver as part of the conversion. A null object
on the left must throw before evaluating the expression on the right.
Use Java's lowercase spelling for boxed booleans. Keep these conversions
inside the selected branch of a conditional or a concatenation.

Reuse the UTF-16 encoding from [ADR 0028](0028-java-boundary-operations.md),
including isolated surrogates. Subtract the first unequal unsigned code
units. If one string is a prefix of the other, subtract their code-unit
lengths. Equal sequences yield zero.

Resolve a field or return type in its declaring class. Check inherited
member types before imports. An implicit outer field needs a captured
enclosing instance. If none is available, report the comparison for
review and stop only if that field is read. Keep existing constructor
signatures. A field may be nullable in the generated Python. Both
helper arguments accept this
annotation and check for null at runtime. Preserve the Java wrapper
type inferred for a `var` local. A local, field or parameter can shadow
a nested type name while the explicit qualified name still names the type.

A lexical type parameter named `String` and a statically imported nested
type can shadow the JDK class. A local method takes precedence over an
imported static factory of the same name. Preserve the Java type in
pattern bindings and report unresolved imports or ambiguous generic
members as gaps.

Keep project method dispatch for user-defined comparisons, including a
project class named `String`. Keep the existing sign comparison for known
numeric wrappers. A type parameter or erased `Comparable` can hold a String
or a project object. Use the same string comparison for a string at runtime
and invoke the translated method for a project object. An erased numeric
wrapper uses numeric ordering. Flag the lost width for review because Java
byte and short comparisons can return a larger difference than their sign.
For an unresolved receiver record an unsupported diagnostic. Use the
same guarded dispatch as for an erased receiver so a runtime string
still gets exact comparison and a project object keeps its method.

## Consequences

Callers can inspect the full difference as well as its sign. A comparison
allocates two temporary UTF-16 buffers. Receiver recognition depends on
available declarations and known calls. The translator cannot infer every
runtime implementation of `Comparable`.

For the literal format `"%s"`, a String array supplies the first
argument. A null argument or null array renders as `"null"`. An empty
array raises `ValueError` for the missing argument. A null element
of `String.join` also contributes `"null"`. A null delimiter or elements
array throws. Keep varargs as arrays inside the method body. General
Formatter patterns and locale-specific formatting retain their existing
limitations.

The guarded qualifier probe now runs in the regular suite. Exact-value
checks on the original Jackson class supplement the upstream ordering tests.

## References

- [Issue #922](https://github.com/tomanizer/j2py/issues/922)
- [Jackson Core Version migration](../CASE_STUDY_JACKSON_CORE_VERSION.md)
- [ADR 0030 — Null receivers on reads](0030-null-receivers-on-reads.md)
