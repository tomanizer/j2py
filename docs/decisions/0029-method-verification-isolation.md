# ADR 0029 — Isolation for opt-in method verification

**Date:** 2026-12-19
**Status:** Accepted

## Context

Opt-in method verification ([ADR 0014](0014-equivalence-differential-testing.md),
#869, #884) runs translated Python to compare it with independent expected
results. The first versions ran one dependency-free method in a child process
with a time limit. Real methods call helpers, constants and other classes (#885).
Running more generated code raises the question of what the child may do.

Generated code is not written by an attacker in the usual case. It is a
translation of project Java that the user chose to verify. It can still be
wrong in ways that touch the machine: a translated file write, a network call,
unbounded recursion or allocation. A project can also be hostile.

## Decision

Verification runs a **slice**, never a generated file. The verifier parses the
generated file and keeps the selected static method plus every member it
reaches: static methods and class constants of the same class, and of classes
whose Java source the user names with `--dependency`. Each dependency is
translated the same way and is part of the implementation identity. A name that
does not resolve blocks the cases that need it with a reason that names it. A
missing class or helper is replaced by a marker that blocks any case whose
execution reaches it. The verifier never guesses or substitutes behaviour for a
dependency.

The slice may use its own members, helpers of the vendored runtime and a fixed
list of pure builtins. It may not import, use a name that starts with two
underscores, define or call instance members, or read a constant that a static
initialiser might have changed.

The child process applies these layers in addition to the existing isolated
interpreter, empty environment and temporary directory.

| Layer | Limit | Enforced by |
|---|---|---|
| Names | Only the slice, named runtime helpers and allowed builtins exist | Static check, then restricted globals |
| Time | Ten seconds of wall time per case or domain, with a CPU limit behind it | Parent timeout, `RLIMIT_CPU` |
| Memory | One GiB of address space, and one GiB of resident memory read ten times a second | `RLIMIT_AS` on Linux, parent watch elsewhere |
| Filesystem | No writes, deletes, renames or new files | Audit hook, `RLIMIT_FSIZE` of zero |
| Network and processes | No sockets, subprocesses, forks or foreign calls | Audit hook, `RLIMIT_NPROC` of zero |

A refused operation, a memory error or runaway recursion blocks the case with
`denied:<event>`, `limit:<error>` or `memory-limit`. It is never a match and never a divergence.
A refusal is recorded even if translated code catches the exception. Each
attempt lists the resource limits the platform accepted.

**This is defence in depth for honest code. It is not a security sandbox.**
These remain outside the guarantee:

- Reading files the user can read. The child has no channel to send them
  anywhere, but the limit is not enforced by the kernel.
- A hard memory cap on macOS, where only the parent watch applies and one large
  allocation can overshoot it before the next reading. All resource limits on
  Windows, where the platform does not apply them.
- A deliberate escape. Python audit hooks and restricted globals do not contain
  code written to defeat them. Runtime helpers run with full builtins.
- Denial of service within the limits, such as ten seconds of CPU per case.

Verify a project you do not trust inside a container or virtual machine with
no network and no credentials. The command stays opt-in and never runs during
translation, assessment or review.

## Consequences

- Methods with same-class helpers and cross-class dependencies can be verified,
  and a missing dependency tells the user which Java file to add.
- A static check that is too strict blocks a method that would have run. That
  is the intended failure direction. Reasons are specific enough to act on.
- Instance methods, object state, inheritance and static initialisers stay
  blocked until their comparison policy is specified.
- The isolation level is part of the policy digest, so evidence produced under
  an older level is not reused.
- An operating-system sandbox would be stronger and is deliberately deferred.
  It needs a platform-specific design and must not become a silent no-op.

## References

- [docs/EQUIVALENCE_TESTING.md](../EQUIVALENCE_TESTING.md), "Verify one method"
- [PEP 578](https://peps.python.org/pep-0578/), which states that audit hooks
  are not a sandbox
- `j2py/equivalence/method_replay.py`
