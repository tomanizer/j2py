# ADR 0040 — Java equals, hashCode and reference comparison

**Date:** 2026-12-31
**Status:** Proposed

## Context

j2py turned `a.equals(b)` into `a == b`, and used `==`, sets and dictionaries
for Java collections. A translated class only had the methods `equals` and
`hash_code`. Python does not call those, so it compared identity and returned
the wrong result without an error.

Java's own `==` compares references. j2py wrote that as `==` too. This was
correct only while no translated class defined `__eq__`.

## Decision

Give a class that overrides `equals(Object)` an `__eq__` that calls `equals`,
and one that overrides `hashCode()` a `__hash__` that calls `hash_code`. If a
class overrides only `equals`, keep the inherited hash explicitly, because
Python removes it. The Java methods stay as they are for review.

Call `equals` directly when the receiver's class declares or inherits it in
the project. Write `super.equals(o)` as `super().equals(o)`, or as `self is o`
when the method of `Object` applies.

Write a Java `==` between project objects as `is`. This includes a type that
the file imports by name. If both operands are `Object`, a type parameter or of
an unknown type, call `_j2py_same_reference`. It compares strings, numbers and
booleans by value, and everything else by identity. Unknown operands can also
be primitives, so `primitive=True` lets an int equal a double. `var`, a JDK type
such as `Comparable` and a mapped type count as unknown. Operands known to be
primitives, strings, arrays or collections keep `==`.

Name a nested class by its full path in `instanceof`, as ADR 0037 does for
constructors. Most `equals` methods need this check.

A method such as `equals(Key other)` overloads `Object.equals` and does not
override it. If the argument has the type `Object`, and in `__eq__` beside such
an overload, `_j2py_object_equals` calls the method for `Object`. A subclass
that only adds an overload gets its own `__eq__` for this reason. j2py does not
combine these methods into one value dispatcher. If the type of the argument is
unknown, j2py records the call as unhandled. Without type hints, it adds a
review warning. In the same way, `_j2py_object_hash` calls `hashCode()` if a
subclass adds an overload such as `hashCode(int)`.

## Consequences

Lists, sets, maps and `Objects.equals` use the Java methods. For
`Objects.equals` and collections, Python can ask the right operand first if
its class is a subclass of the left one. The result differs from Java only if
`equals` is not symmetric.

Two strings or boxed numbers of equal value count as the same reference, also
where Java creates two objects. `==` between types from other libraries stays
`==`.

A mutable object in a set can change its hash, as in Java.

## References

- [Issue #984](https://github.com/tomanizer/j2py/issues/984)
- [ADR 0035 — Java hashes and runtime classes](0035-java-hashes-and-runtime-classes.md)
- [Java Language Specification §15.21.3](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html#jls-15.21.3)
