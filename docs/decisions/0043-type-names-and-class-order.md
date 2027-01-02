# ADR 0043 — Java type names and the order of classes

**Date:** 2027-01-02
**Status:** Proposed

## Context

j2py looked up the classes of a file by their simple name. If two nested
classes shared a name, it used an unrelated class or a name that Python does
not know. `class Sub extends Other.Base` inherited from a different `Base`
without an error.

Java does not care about the order of classes. Python runs a module and each
class body from top to bottom, so a superclass must exist before its subclass.

## Decision

Resolve a type name as Java does. Look for the first segment in the class
around the name and in its supertypes, then in each class further out, then
among the top-level classes of the file. The header of a class belongs to the
scope around it. While j2py translates a class, all lookups by simple name use
the names that this class can see.

Write the types of one scope in Java order, but move a superclass in front of
the first class that needs it. Unrelated classes keep their order.

A class body in Python cannot see the other names of the classes around it.
If the superclass is an enclosing class, or belongs to an enclosing class that
is not the direct one, record the class as unhandled.

## Consequences

A reviewer can find a superclass earlier in the Python file than in the Java
file. The order of methods and fields does not change.

Classes that extend an enclosing class fail on import, as before, but j2py now
reports them (#1028). Names of classes from other files keep their existing
lookup.

## References

- Issues [#1008](https://github.com/tomanizer/j2py/issues/1008),
  [#1009](https://github.com/tomanizer/j2py/issues/1009) and
  [#1010](https://github.com/tomanizer/j2py/issues/1010)
- [ADR 0037](0037-static-initialization.md) on classes that are not yet created
- [JVM comparison fixture](../../tests/fixtures/behavior/oop_type_scope/Main.java)
