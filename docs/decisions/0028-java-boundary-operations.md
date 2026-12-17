# ADR 0028 — Java boundary operations in generated Python

**Date:** 2026-12-17
**Status:** Accepted

## Context

The [migration audit](AUDIT-2026-12-17.md) demonstrated differences that syntax
and static checks cannot detect. Duplicating Java operands to compensate can
repeat side effects.

## Decision

Use small, typed operations in the existing vendored runtime when a Python
operator changes the Java result. Keep operands at the call site in source
order. For integral division use absolute integer division with sign correction,
including MIN_VALUE divided by -1 at the inferred width. Compute remainder
from absolute values with the dividend's sign. A zero divisor raises
ZeroDivisionError. Materialise changing array targets for compound operations.

For Java array syntax, guard dynamic indices before subscripting. Reject negative
values with IndexError and let Python check the upper bound. Capture the array
and index once for read-modify-write operations. Leave collection calls separate.

For string concatenation, preserve the left-associative numeric prefix. Convert
nullable references once with the existing string conversion helper.

Apply two’s-complement wrap to known Java int and long sums, differences,
products and negations before promoting a parent expression. Narrow long to
int with the same helper. Supported Math exact calls raise OverflowError.
Review unknown widths, floating conversions, compound updates and shifts
separately. The helper does not change arbitrary Python arithmetic.

Count UTF-16 code units for known String receivers using little-endian encoding
without a byte order mark. Preserve isolated surrogates. Array length stays
independent. Use the same offsets for charAt, substring and codePointAt.
A char or partial slice can contain an isolated surrogate. Only codePointAt
combines a leading surrogate with its following low surrogate at the requested
offset. Invalid indices raise IndexError. Flag unresolved receiver types for
review. Encoding the input per call has linear cost even for random access.

## Consequences

Affected modules need the emitted runtime. Review unresolved Java types and
floating remainder separately. Exercise both emitted source and literal Java
outcomes before graduating each audit target.

## References

[ADR 0009](0009-two-tier-overload-translation.md), [issue 863](https://github.com/tomanizer/j2py/issues/863).
