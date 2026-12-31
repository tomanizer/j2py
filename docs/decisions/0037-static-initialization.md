# ADR 0037 — Static fields that need a class Python has not bound yet

**Date:** 2026-12-31
**Status:** Proposed

## Context

Java initializes a class when it is first used, after the whole file has been
compiled. Python runs a class body from top to bottom. While it runs, the
class itself, its later nested classes and any later class in the module have
no name yet.

j2py already moved a static field below the class when its initializer named
that class. It did not do so for nested or later classes, and it wrote the
moved assignment with the simple name of a nested class. Those modules raised
`NameError` on import. The moved field also left no trace in the class body,
so a reviewer could not find it there and strict mypy rejected each use.

## Decision

Move the assignment below the classes when its initializer needs a class that
is not bound yet, or a field that was itself moved. Leave a declaration such
as `UNKNOWN: ClassVar[Version]` at the field's original position. Without type
hints there is no declaration.

Write nested classes by their full path in initializers, method bodies and
constructors, as in `Outer.Deep.FIRST = Outer.Deep(0)`. Find the enclosing
class in the syntax tree. A nested class can share its simple name with a
top-level class.

Order the moved assignments as Java does. Keep source order within a class.
Before an assignment that names another class, write the assignments of that
class.

## Consequences

The class body keeps every field in Java order, and the values are in one
block at the end of the module. Reviewers have two places to read for each
moved field.

The order follows the names in each initializer. It does not follow calls
into constructors or methods. A constructor that reads a static field of a
third class can still run too early. A constant that stays in the class body
is set before every moved field, even when Java would set it later.

Static initializer blocks still run inside the class body, so a block that
creates a nested class fails on import.

## References

- [Issue #947](https://github.com/tomanizer/j2py/issues/947)
- [ADR 0018 — Cross-file class hierarchies](0018-cross-file-class-hierarchies.md)
- [Java Language Specification §12.4, initialization of classes](https://docs.oracle.com/javase/specs/jls/se21/html/jls-12.html#jls-12.4)
