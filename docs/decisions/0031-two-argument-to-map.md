# ADR 0031 — Evaluate both mappers before inserting a stream element

**Date:** 2026-12-29
**Status:** Accepted

## Context

A translation of `Collectors.toMap(k -> k, v -> v * 10)` returned the input
elements as both keys and values. The old test checked the shape of the helper
and passed. A dictionary comprehension would evaluate both mappers, but a
second value for the same key would silently replace the first.

## Decision

Keep the local loop for the two-argument collector. For every element that
passes the filters, evaluate the key mapper once and then the value mapper
once. Check the value for null before checking for an existing key. This
preserves the exception the caller sees when both checks would fail. Allow
a null key. Use the configured exceptions for `java.lang.NullPointerException`
and `java.lang.IllegalStateException` with the same built-in mapping rules as
[implicit reads](0030-null-receivers-on-reads.md).

Read the mappers from the argument list. Use the stream element's declared
type where available, so existing integer and UTF-16 rules apply. Report an
unsupported mapper at its source location and emit a TODO for the collector.
Only an explicit identity mapping may discard the mapping operation.
For a source such as `List<? extends Integer>`, use the upper bound for
arithmetic. Pass enclosing lambda values to the helper at the call site,
where the corresponding comprehension variables are in scope. Retain
their declared element types for arithmetic in the nested mappers.
Define any helper produced by a mapper inside the collector so that it
can read the current element.

A static method reference has one implicit argument. Pass its type to
the existing Math rules for checked operations. Resolve an overloaded
reference to a declared body only when the class and argument identify a
single target. An `Integer` argument selects `int` over `long` when those
are the only unary choices. Report a gap when the width or target is
unknown. When a method reference takes a primitive, reject a null
argument before calling the method. A boxed parameter can accept null.
Use the same runtime null check for calls to a selected primitive
overload inside a lambda. A boxed `Character` becomes its unsigned UTF-16
code unit for a numeric parameter. Keep the one-character Python string
when Java expects a `char`.

Widen integral arguments before a declared method receives them. For
`double`, convert to Python `float`. For Java `float`, round the integer
directly to 24 significant bits with ties to even. Going through a double
first can put a long on the wrong side of a midpoint. This applies to a
direct method reference or forwarding lambda. Report a gap when a larger
expression would omit the conversion.

Apply binary numeric promotion in comparisons against a primitive
`float` or `double`. If `n` receives the integer 16777217 as a `float`,
`n == 16777217` must round the right operand too. Otherwise a pair of
distinct boolean keys can collapse to a single key and throw a duplicate
key exception. Preserve the rounding of integer-valued decimal literals
with floating suffixes. Interpret nondecimal literals at their own signed
width before promotion. For example, `0xffffffff + 0L` is -1 while
`0xffffffffL` is 4294967295. Negation still wraps at each width's
minimum value. This does not change the general cast rules
in [ADR 0008](0008-expression-narrowing-and-bitwise-translation.md).

Choose the overload before lowering a numeric Math mapper. A long widens
to float for `Math.round` and to double for `Math.floor` and `Math.ceil`.
Rounding uses an exact fractional comparison, so a value just below 0.5
cannot become 1 through an intermediate addition. A tie goes toward
positive infinity. NaN becomes zero and overflow saturates at the return
type's limits. Floor and ceiling preserve the sign of zero and special
floating values. The unary square root and logarithm return Java's NaN or
negative infinity on domain boundaries. Keep the result type when an
enclosing expression compares or adds to the result. Report a gap if
the rounding overload cannot be established. A `map` lambda that calls these methods
also needs the current element type. Retain it until a map step changes
the element. A declared mapper takes precedence over a wildcard import.

Use explicit Java imports even if a project mapping suppresses the Python
import. A project class named `Math` may give `abs` different semantics.
Only use a declared mapper when its owner and method resolve. Report a
gap for a composed call that would apply a JDK rule to a project method,
including when a local class shadows a JDK name. An explicit
`java.lang.Math` still selects the JDK implementation.
For `String.valueOf(char[])`, check the array for null before converting it.
The `Object` overload still returns the string `"null"` for null.
Use the type written on a lambda parameter when selecting an overload.
Only an inferred parameter, including `var`, takes its type from the
stream. Keep the source type separately. For a `char[]` passed as
`Object`, rendering a non-null array requires its JVM identity. Record
that gap and fail explicitly if the non-null case is reached.
A collection of strings and a `char[]` can both become a Python list.
Report a gap for collection rendering and for a direct `String.valueOf`
mapper whose element type is unknown. In a larger expression such as
`v -> Math.abs(v + 0L) < 0`, apply the signed minimum rule at the width
of the promoted argument.

Bind each simple receiver such as `f` in `f::key` once before iteration.
Check receivers for null in argument order, including on empty streams.
Use the same parameter and overload checks for methods declared in the
source file, whether bound to a receiver or static. A Java method bound
to a converted type such as `String` needs a separate rule. Record a
gap instead of binding that name on the Python built-in.
Use the stream element type to distinguish primitive `Integer` and `Long`
mappers from parsing overloads. Report a gap for string parsing and
unknown types. Java binary and hexadecimal rendering of an `int` uses
its unsigned 32-bit representation.

Apply the same parameter, width and parsing checks to a forwarding lambda
such as `x -> Math.abs(x)`. Evaluate a lambda receiver inside the loop so
an empty stream never reads it. In `v -> new C().pick(v)` Java runs the
constructor before converting the argument, even if `pick` is static.
Keep that evaluation on a separate line before the class call. A factory
returning null still permits the static call.
Recognise `Function.identity()` only when
no local declaration or conflicting import shadows the JDK type.

## Consequences

Reviewers can inspect each mapper and exception check separately. The helper
needs fresh local names to keep captured variables visible. Keys still use
Python dictionary hashing and equality, which can differ for Java objects.
Merge functions and map suppliers remain separate, unsupported overloads.

## References

- [Issue #951](https://github.com/tomanizer/j2py/issues/951)
- [Java 21 Collectors.toMap](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/stream/Collectors.html#toMap(java.util.function.Function,java.util.function.Function))
- [Java and Python behavior fixture](../../tests/fixtures/behavior/stream_to_map/Main.java)
