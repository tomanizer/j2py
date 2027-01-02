# ADR 0042 - Java Boolean conversions

**Date:** 2027-01-02

**Status:** Proposed

## Context

Java's Boolean.valueOf and parseBoolean accept strings without treating every
nonempty string as true. Emitting a Python call to Boolean leaves an undefined
name in translated code.

## Decision

Lower primitive boolean values directly and unbox boxed values with the existing
runtime helper. For strings, compare case-insensitively with "true" and return
false for null. For unknown valueOf arguments, check for a Python bool before
applying string conversion. Evaluate the argument once and preserve project-defined
types named Boolean.

## Consequences

The generated expression returns a Python bool. Boxed null values still fail
during unboxing, as in Java.
