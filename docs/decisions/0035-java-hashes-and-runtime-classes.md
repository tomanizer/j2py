# ADR 0035 — Java hashes and exact runtime classes

**Date:** 2026-12-30
**Status:** Proposed

## Context

The original Jackson Core `Version` compares exact classes before it
checks fields. Its hash combines two string receiver calls and one
nullable `Objects.hashCode` call. The generated Python could read neither
the Java class nor the nullable hash. Two equal hashes alone would miss a
wrong numeric result. Python also randomises string hashes by process.

## Decision

Resolve the owner before lowering a JDK call. Keep declared project
methods and overloads. A value named `Objects` can be a lambda parameter
or an inherited field. Check for value bindings before treating it as the
JDK class. A static import is considered only after checking
for methods in the current class and its bases. A bare static import
of `Objects.hashCode` can conflict with the inherited zero-argument
`Object.hashCode` in Java. Warn when translating that spelling.

For a known Java string, fold its UTF-16 units from zero with multiplier
31 in the vendored runtime. Retain isolated surrogates and narrow the
result to a signed Java int. `Objects.hashCode(null)` returns zero. A null
receiver throws with the configured mapping. Use the Java int return
type in subsequent arithmetic, keeping each operation's width and
the grouping of addition and exclusive OR.

A generic or external virtual call may target a translated project
method. Resolve that method at runtime, respecting the naming option.
Handle strings, booleans and unambiguous integral values. Integer and
Long disagree on negative numbers. A declared Long uses its high and
low halves, and a BigInteger uses its signed magnitude in 32-bit words.
Fold lists only when their Java type distinguishes them from arrays.
Hash set elements and map entries recursively using the same dispatch.
Resolve the width of integer arithmetic and numeric conditionals before
boxing. A promoted floating-point operand needs an adapter, even if the
selected branch is an integer literal. Warn on dynamic calls. Stop
explicitly when a value needs a Java type
or an adapter. For an unsupported static type, record a gap. An existing
`Objects` adapter remains available for explicitly erased Object arguments.

When hashing text from `String.valueOf`, preserve lowercase Java booleans.
A bare null argument selects the more specific char array overload and
throws. The same overload applies to a nullable char array returned by
a method or selected by a conditional. A null declared as Object becomes
the string `"null"`. An explicit `toString()` checks the receiver when
its operand is evaluated, including inside a conditional. Resolve a
class literal separately from a same-named parameter or local variable.

Compare exact runtime classes using type identity after a checked read
of each operand in source order. This covers the implicit receiver, class
literals of supported types and a known concrete class compared with a
base or an Object. An instance of a subclass has a distinct runtime
class. Two strings have the same final type. A null receiver fails
before the next expression runs. Retain a reference identity check
when an operand is `this`.

A comparison can be the only place where the translator would have
requested a class import. If a comparison requires a gap, keep that
binding for constructors and `instanceof` checks that still use the
class. Preserve the existing local import policy for sibling classes,
respect mapped aliases and leave suppressed imports to their adapter.
Resolve inner constructors before applying a qualified class name so
the constructor can still receive its enclosing instance. A project
type named `String` must resolve to the same class at construction
and in a type check. Reject invalid Python import paths with a gap.

## Consequences

Python can represent several Java types with one class. For example,
both Integer and Long become int. Record a gap when the distinction
needed for a comparison has been erased. Do the same for enum constants
whose class bodies may differ. The runtime identity hash of a class
token is stable within a process. Its number cannot be compared across
runtimes. The exact hash evidence covers values, including the original
Jackson class, and excludes identity hashes.

The Commons Lang tuple tests no longer inject a Python hash function.
They exercise generated hash calls on mixed values and check the actual
integers. Project adapters and arbitrary object identity still need
review.

## References

- [String and nullable hash calls](https://github.com/tomanizer/j2py/issues/923)
- [Runtime class comparison](https://github.com/tomanizer/j2py/issues/924)
- [Class imports in expressions](0016-class-reference-expression-imports.md)
- [Sibling class imports](0021-sibling-type-refs-as-body-local-imports.md)
- [Java arithmetic and UTF-16](0028-java-boundary-operations.md)
- [Null checks](0030-null-receivers-on-reads.md)
- [Jackson Core Version](../CASE_STUDY_JACKSON_CORE_VERSION.md)
