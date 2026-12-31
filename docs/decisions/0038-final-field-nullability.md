# ADR 0038 — Nullability of final fields and constructor parameters

**Date:** 2026-12-31
**Status:** Proposed

## Context

Java gives each field a default before the constructor runs. j2py writes that
default first, so a `String` field starts as `self.id_: str | None = None`.
For a final field the default is almost never visible, but the type stays
`str | None` and strict mypy rejects a getter that returns `str`.

j2py gives a parameter the type `str` even when the same file passes null to
it. Merged constructors then have the default `None` for a `str`, which strict
mypy also rejects.

## Decision

Write a final field without a value as a declaration only, such as
`self.id_: str`. Java guarantees that every constructor assigns it once. Keep
the default when the class has a superclass, or when a constructor or field
initializer can use the object before the assignment. An unqualified method
call, `this` as a value and an anonymous class count as such a use.

Give the declaration `| None` when a constructor assigns a null literal or a
parameter that can be null. A branch that follows a null check of the same
name does not count.

Give a constructor parameter `| None` when a call in the same file passes a
null literal to it. Do this only when the argument count identifies one
constructor.

A field assigned as `this.id = ...` still has no declaration line.

## Consequences

Types follow evidence in the Java file. Calls from other files do not count,
so a parameter can still be too narrow. A getter keeps its Java return type.
It fails mypy when it returns a field that can be null, which shows a real
gap for the reviewer.

## References

- [Issue #981](https://github.com/tomanizer/j2py/issues/981)
- [ADR 0005 — Python 3.11 with type hints](0005-python-311-target-with-type-hints.md)
- [Java Language Specification §16, definite assignment](https://docs.oracle.com/javase/specs/jls/se21/html/jls-16.html)
