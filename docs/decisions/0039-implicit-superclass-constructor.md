# ADR 0039 — Implicit superclass constructor calls

**Date:** 2026-12-31
**Status:** Proposed

## Context

A Java constructor that starts with neither `this(...)` nor `super(...)` calls
`super()` first. Java then runs the field initializers and the constructor
body. Python calls no superclass constructor when a subclass has its own
`__init__`. j2py wrote no such call, so inherited fields did not exist. With a
written `super(...)`, the field initializers ran before it instead of after it.

## Decision

Write the order that Java uses in the `__init__` of a class with a superclass:

1. Default values of fields without an initializer.
2. `super().__init__(...)`, written even where Java leaves it out.
3. Field initializers and initializer blocks.
4. The rest of the constructor body.

A field with an initializer also gets its Java default in step 1 if the
superclass constructor can run code that reads it. j2py checks the superclass
in the same file. For one from another file, it writes the default when a
method of the subclass uses the field. The same applies to a field that only
a constructor assigns. A constant
variable in the sense of JLS §4.12.4, such as `final int n = -1`, is set in
step 1, because Java inlines its value.

A field that hides a field of a superclass in the same file is recorded as
unhandled, because the Python object has one attribute for both (#1004).

A constructor that starts with `this(...)` leaves these steps to the
constructor it calls. The call names the class, as in `Base.__init__(self, 3)`.
`self.__init__` would start the constructor of a subclass. A subclass without fields or constructors gets no
`__init__`, because Python then calls the inherited one. If it needs one for a
lock or an outer object, that one makes the call.

An anonymous class with fields follows the same order and passes its arguments
on. If its base type comes from another file, j2py cannot tell a class from an
interface and writes the call.

A nested subclass passes `_outer_self` when its superclass needs the outer
object.

## Consequences

The Python has a line that the Java source does not show. Reviewers see the
constructor order in full. An overridden method that the superclass
constructor calls sees default values, as in Java.

## References

- [Issue #985](https://github.com/tomanizer/j2py/issues/985)
- [ADR 0009 — two-tier overload translation](0009-two-tier-overload-translation.md)
- [Java Language Specification §12.5](https://docs.oracle.com/javase/specs/jls/se21/html/jls-12.html#jls-12.5)
