# ADR 0041 — Print Java values on System.out

**Date:** 2027-01-01
**Status:** Proposed

## Context

A Java program can print a boolean or a null reference without first
converting it to a string. Python's built-in `print` would display `True`
and `None` where the program expects `true` and `null`. A literal check at
the call site would miss values that come from variables and method calls.

The spelling `System.out` alone is ambiguous. For example, a local variable
named `System` can expose its own output stream.

## Decision

Use this rule only for direct calls to `print` and `println` on the
`out` field of `java.lang.System`. Resolve the owner before selecting the
rule. Leave a shadowed receiver to the normal method translator.
Restore local names and their types when leaving a block, a classic
`for` loop or a switch. A local `System` must not mask the Java class
after its declaration goes out of scope.

Emit `print()` for an empty `println()`. Use Python's `print` directly
for a string or character literal. For other single arguments, pass the
expression once to `_j2py_print`. The helper writes `null` for a null
reference and uses the existing Java string conversion for other values.
Pass `end=""` for `print` to keep the next output on the same line.

## Consequences

A translated `System.out.print(flag)` followed by
`System.out.println(value)` produces `truenull` and a newline for a true
flag and a null object. Generated code for those calls depends on a small
runtime helper. A plain string literal needs no helper.

This rule does not implement the full set of `PrintStream` overloads.
In particular, a Python list of strings is insufficient evidence that the
Java argument was a `char[]`. Selecting that overload requires type information.

## References

- [Issue 976](https://github.com/tomanizer/j2py/issues/976)
- [ADR 0020 on JDK lowering](0020-jdk-lowering-vs-platform-boundary-stubs.md)
- [JVM comparison fixture](../../tests/fixtures/behavior/print_boolean_null/Main.java)
