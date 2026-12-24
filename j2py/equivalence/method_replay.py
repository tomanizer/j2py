"""Standalone pytest replay for one isolated static method (ADR 0014).

Explicitly run pytest on replay.py in a trusted bundle. No discovery-time execution.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import itertools
import json
import platform
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

SCHEMA = "j2py.method.v1"
TIMEOUT = 10
MAX_DOMAIN = 1 << 20
COUNTEREXAMPLES = 5
COMPARATOR = "typed-values-mapped-exceptions-v3"
GENERATOR = "boundary-v1"
MAX_GENERATED = 256
GENERATED_TIMEOUT = 2
UNKNOWN = ["unknown"]
SIGNATURE_MISMATCH = "jvm-signature-mismatch"
_PRIMITIVES = {"Z": "boolean", "B": "byte", "S": "short", "C": "char", "I": "int", "J": "long"}
_REFERENCES = {
    "java/lang/Boolean": "Boolean",
    "java/lang/Byte": "Byte",
    "java/lang/Short": "Short",
    "java/lang/Character": "Character",
    "java/lang/Integer": "Integer",
    "java/lang/Long": "Long",
    "java/lang/String": "String",
    "java/lang/CharSequence": "String",
    "java/util/List": "List",
    "java/util/Set": "Set",
    "java/util/Map": "Map",
}
_UNBOXED = {
    "Boolean": "boolean",
    "Byte": "byte",
    "Short": "short",
    "Character": "char",
    "Integer": "int",
    "Long": "long",
}
_TYPE = r"\[?(?:[ZBSCIJ]|L[\w/$]+;)"
_SIGNATURE = re.compile(rf"((?:\w+[.])*[\w$]+)#(\w+)[(]((?:{_TYPE})*)[)]({_TYPE})")
_JAVA_CLASS = re.compile(r"(?:\w+[.])*[\w$]+")
_DECIMAL = re.compile(r"0|-?[1-9][0-9]*")
_CHAR = re.compile(r"[0-9a-f]{4}")
_UNITS = re.compile(r"(?:[0-9a-f]{4})*")
_BITS = {"byte": 8, "short": 16, "int": 32, "long": 64}
_VALUE_TYPES = frozenset({*_PRIMITIVES.values()})
_ELEMENTS = _VALUE_TYPES | {"String"}
_NULL = ["null", None]
ISOLATION = "slice-audit-rlimit-watchdog-v3"
MEMORY = 1 << 30
MAX_MEMBERS = 256
# Nominal runtime types (ADR 0020) can describe a signature but supply no behaviour.
_RUNTIME_PLACEHOLDERS = {
    "ObjectName": "javax.management.ObjectName",
    "MalformedObjectNameException": "javax.management.MalformedObjectNameException",
    "Consumer": "java.util.function.Consumer",
}
# Names a sliced method may use without a resolved dependency.
_BUILTINS = frozenset(
    "abs all any bool chr dict divmod enumerate filter float frozenset int isinstance iter "  # noqa: SIM905
    "len list map max min next ord pow range repr reversed round set sorted str sum tuple zip "
    "ArithmeticError AssertionError AttributeError Exception IndexError KeyError LookupError "
    "NotImplementedError OverflowError RuntimeError StopIteration TypeError ValueError "
    "ZeroDivisionError FileNotFoundError InterruptedError MemoryError OSError "
    "RecursionError".split()
)
# Audit events refused while translated code runs. Defence in depth, not a sandbox (ADR 0029).
_DENIED = (
    "socket. subprocess. ctypes. shutil. urllib. http.client. ftplib. smtplib. poplib. imaplib. "
    "nntplib. telnetlib. webbrowser. mmap. fcntl. pty. signal. syslog. sqlite3. winreg. _winapi. "
    "msvcrt. resource. os.system os.exec os.fork os.posix_spawn os.spawn os.kill os.remove "
    "os.rename os.mkdir os.rmdir os.chmod os.chown os.truncate os.symlink os.link os.putenv "
    "os.unsetenv os.chdir os.utime os.startfile os.add_dll_directory tempfile.mk"
)
_WORKER = """
import builtins, json, os, sys
sys.path.append(".")
import j2py_runtime
job = json.load(sys.stdin)
out, sys.stdout = sys.stdout, open(os.devnull, "w")
limits = []
try:
    import resource
except ImportError:
    resource = None
for name, value in (("CPU", job["cpu"]), ("AS", job["memory"]), ("FSIZE", 0), ("NPROC", 0),
                    ("CORE", 0)):
    try:
        resource.setrlimit(getattr(resource, "RLIMIT_" + name), (value, value))
        limits.append(name)
    except (AttributeError, ValueError, OSError):
        pass
out.write(json.dumps(["limits", *limits]) + "\\n")
refused = []
writes = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
prefixes = tuple(job["denied"])
class Refused(BaseException):
    pass
def refuse(reason):
    refused.append(reason)
    raise Refused(reason)
def audit(event, args):
    if event == "open":
        mode, flags = args[1], args[2]
        if not (flags & writes if type(flags) is int else set(mode or "r") & set("wax+")):
            return
    elif not event.startswith(prefixes):
        return
    refuse("denied:" + event)
def decode(value):
    if value is None:
        return None
    tag, payload = value
    if tag == "integer":
        return int(payload)
    if tag == "boolean":
        return payload == "true"
    if tag == "string":
        return bytes.fromhex(payload).decode("utf-16-be", "surrogatepass")
    if tag == "list":
        return [decode(entry) for entry in payload]
    if tag == "set":
        return {decode(entry) for entry in payload}
    return {decode(key): decode(entry) for key, entry in payload}
def encode(value, budget, depth=0):
    budget[0] -= 1 + (len(value) if type(value) is str else 0)
    if budget[0] < 0 or depth > 2:
        refuse("result-size")
    if value is None:
        return None
    kind = type(value)
    if kind is bool:
        return ["boolean", "true" if value else "false"]
    if kind is int:
        if value.bit_length() > 64:
            refuse("result-type:int")
        return ["integer", str(value)]
    if kind is str:
        return ["string", value.encode("utf-16-be", "surrogatepass").hex()]
    if kind in (list, tuple):
        return ["list", [encode(entry, budget, depth + 1) for entry in value]]
    if kind in (set, frozenset):
        return ["set", sorted((encode(e, budget, depth + 1) for e in value), key=json.dumps)]
    if kind is dict:
        entries = ([encode(k, budget, depth + 1), encode(v, budget, depth + 1)]
                   for k, v in value.items())
        return ["map", sorted(entries, key=json.dumps)]
    refuse("result-type:" + kind.__name__)
scope = {name: getattr(j2py_runtime, name) for name in job["runtime"]}
scope["__builtins__"] = {name: getattr(builtins, name) for name in job["builtins"]}
scope["__builtins__"]["__build_class__"] = builtins.__build_class__
scope["__builtins__"]["staticmethod"] = staticmethod
scope["__name__"] = "translated"
scope["_j2py_blocked"] = refuse
class Missing:
    def __init__(self, reason):
        self.reason = reason
    def __getattribute__(self, name):
        refuse(object.__getattribute__(self, "reason"))
scope["_j2py_missing"] = Missing
code = compile(job["source"], "translated-method", "exec")
sys.addaudithook(audit)
exec(code, scope)
method = getattr(scope[job["owner"]], job["name"])
for inputs in job["inputs"]:
    try:
        value = method(*(decode(entry) for entry in inputs))
        row = ["return", encode(value, [100000]), type(value).__name__]
    except (MemoryError, RecursionError) as exc:
        row = ["refused", "limit:" + type(exc).__name__]
    except Refused as exc:
        row = ["refused", str(exc)]
    except Exception as exc:
        row = ["throw", *(c.__module__ + "." + c.__qualname__ for c in type(exc).__mro__)]
    if refused:
        row = ["refused", refused[0]]
        del refused[:]
    out.write(json.dumps(row) + "\\n")
    if job.get("flush"):
        out.flush()
out.flush()
"""


class Blocked(Exception):
    """The method cannot be compared. The message is the recorded reason."""


def fingerprint(kind: str, value: object) -> str:
    encoded = json.dumps(
        [SCHEMA, kind, value], ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _kind(descriptor: str) -> str:
    array = descriptor.startswith("[")
    code = descriptor.lstrip("[")
    kind = _PRIMITIVES.get(code) or _REFERENCES.get(code[1:-1])
    if kind is None or (array and kind in ("List", "Set", "Map")):
        raise ValueError(f"unsupported type {descriptor!r}")
    return kind + "[]" * array


def parse_signature(signature: str) -> tuple[str, list[str], str]:
    """Return the simple owner name, parameter types and return type."""
    match = _SIGNATURE.fullmatch(signature)
    if not match:
        raise ValueError(f"unsupported signature {signature!r}")
    owner, _, params, returns = match.groups()
    return owner.rpartition(".")[2], [_kind(d) for d in re.findall(_TYPE, params)], _kind(returns)


def _ordinal(kind: str, payload: object) -> int:
    """Validate a canonical payload and return its position in the type's domain."""
    if isinstance(payload, str):
        if kind in _BITS and _DECIMAL.fullmatch(payload):
            limit = 2 ** (_BITS[kind] - 1)
            if -limit <= int(payload) < limit:
                return int(payload)
        elif kind == "boolean" and payload in ("false", "true"):
            return int(payload == "true")
        elif kind == "char" and _CHAR.fullmatch(payload):
            return int(payload, 16)
    raise ValueError(f"invalid {kind} payload {payload!r}")


def _payload(kind: str, ordinal: int) -> str:
    if kind == "boolean":
        return "true" if ordinal else "false"
    return format(ordinal, "04x") if kind == "char" else str(ordinal)


def _scalar(kind: str, payload: object) -> list[str]:
    if kind == "String":
        if isinstance(payload, str) and _UNITS.fullmatch(payload):
            return ["string", payload]
        raise ValueError(f"invalid String payload {payload!r}")
    _ordinal(kind, payload)
    tag = "boolean" if kind == "boolean" else "string" if kind == "char" else "integer"
    return [tag, str(payload)]


def _pair(value: object) -> tuple[str, object]:
    if type(value) is not list or len(value) != 2 or not isinstance(value[0], str):
        raise ValueError(f"invalid typed value {value!r}")
    return value[0], value[1]


def _element(value: object) -> list[Any] | None:
    """Validate one entry of a collection, whose Java type the signature erases."""
    tag, payload = _pair(value)
    if value == _NULL:
        return None
    if tag not in _ELEMENTS:
        raise ValueError(f"unsupported collection entry {tag!r}")
    return _scalar(tag, payload)


def neutral(kind: str, value: object) -> list[Any] | None:
    """Validate a typed value against a Java type. Return its width-free comparison form."""
    tag, payload = _pair(value)
    if value == _NULL:
        if kind in _VALUE_TYPES:
            raise ValueError(f"a Java {kind} cannot be null")
        return None
    if kind in ("List", "Set", "Map"):
        if tag != kind.lower() or type(payload) is not list:
            raise ValueError(f"invalid {kind} value")
        if kind == "Map":
            if any(type(entry) is not list or len(entry) != 2 for entry in payload):
                raise ValueError("a map needs key and value pairs")
            entries: list[Any] = [[_element(k), _element(v)] for k, v in payload]
            members = [k for k, _ in entries]
        else:
            entries = [_element(entry) for entry in payload]
            members = entries
        if kind != "List":
            keys = [json.dumps(member) for member in members]
            written = [json.dumps(e[0] if kind == "Map" else e) for e in payload]
            if written != sorted(written) or len(set(keys)) != len(keys):
                raise ValueError(f"a {kind.lower()} needs sorted, distinct entries")
            # Python treats bool as a subclass of int. Java Boolean and Integer
            # remain distinct keys even when their values are true and 1.
            numbers = {m[1] for m in members if m and m[0] == "integer"}
            if any(
                m and m[0] == "boolean" and str(int(m[1] == "true")) in numbers for m in members
            ):
                raise ValueError(f"distinct Java {kind} entries collapse in Python")
            entries = [entry for _, entry in sorted(zip(keys, entries, strict=True))]
        return [kind.lower(), entries]
    if tag != _UNBOXED.get(kind, kind):
        raise ValueError(f"expected a Java {kind}, not {tag!r}")
    if kind.endswith("[]"):
        element = kind[:-2]
        if type(payload) is not list:
            raise ValueError(f"invalid {kind} value")
        if element in _VALUE_TYPES and None in payload:
            raise ValueError(f"a Java {element} cannot be null")
        scalar = _UNBOXED.get(element, element)
        return ["list", [None if entry is None else _scalar(scalar, entry) for entry in payload]]
    return _scalar(tag, payload)


def _conforms(value: list[Any] | None, kind: str) -> bool:
    """Whether the observed neutral value is representable by the declared Java type."""
    if value is None:
        return kind not in _VALUE_TYPES
    if not isinstance(value, list) or len(value) != 2:
        return False
    tag, payload = value
    kind = _UNBOXED.get(kind, kind)
    if kind in _BITS:
        limit = 2 ** (_BITS[kind] - 1)
        return (
            tag == "integer"
            and isinstance(payload, str)
            and len(payload) <= 20
            and _DECIMAL.fullmatch(payload) is not None
            and -limit <= int(payload) < limit
        )
    if kind == "boolean":
        return tag == "boolean" and payload in ("true", "false")
    if kind in ("char", "String"):
        pattern = _CHAR if kind == "char" else _UNITS
        return (
            tag == "string" and isinstance(payload, str) and pattern.fullmatch(payload) is not None
        )
    if not isinstance(payload, list):
        return False
    if kind.endswith("[]"):
        return tag == "list" and all(_conforms(entry, kind[:-2]) for entry in payload)
    if tag != kind.lower():
        return False
    if kind == "Map":
        if any(not isinstance(pair, list) or len(pair) != 2 for pair in payload):
            return False
        payload = [item for pair in payload for item in pair]
    # Generic descriptors erase widths. A scalar must still fit a supported Java value.
    return all(
        entry is None or any(_conforms(entry, scalar) for scalar in ("long", "boolean", "String"))
        for entry in payload
    )


def _typed(value: list[Any] | None, kind: str) -> list[Any]:
    """Write an observed value as a typed pair. Collection entries get the narrowest type."""
    if value is None:
        return list(_NULL)
    tag, payload = value
    if kind.endswith("[]"):
        return [kind, [None if entry is None else entry[1] for entry in payload]]
    if kind in ("List", "Set", "Map"):

        def entry(item: list[Any] | None) -> list[Any]:
            if item is None:
                return list(_NULL)
            narrow = "int" if item[0] == "integer" and _conforms(item, "int") else "long"
            return [{"integer": narrow, "string": "String"}.get(item[0], item[0]), item[1]]

        typed: list[Any] = [
            [entry(i[0]), entry(i[1])] if kind == "Map" else entry(i) for i in payload
        ]
        return [tag, typed if kind == "List" else sorted(typed, key=json.dumps)]
    return [_UNBOXED.get(kind, kind), payload]


def expand(case: dict[str, Any], params: list[str], returns: str) -> Iterator[list[list[Any]]]:
    """Yield the typed inputs of a case, or of every point in its domain, in order."""
    expected = case["expected"]
    if expected == UNKNOWN and case.get("origin", [""])[0] == "generated" and "inputs" in case:
        pass  # A generated input has no reference outcome until one is captured.
    elif type(expected) is list and len(expected) == 3 and expected[0] == "return":
        neutral(returns, expected[1:])
    elif not (
        type(expected) is list
        and len(expected) == 2
        and expected[0] == "throw"
        and isinstance(expected[1], str)
        and _JAVA_CLASS.fullmatch(expected[1])
    ):
        raise ValueError("expected outcome does not match the signature")
    if ("inputs" in case) == ("domain" in case):
        raise ValueError("a case needs either inputs or a domain")
    axes = case["inputs"] if "inputs" in case else case["domain"]
    if type(axes) is not list or len(axes) != len(params):
        raise ValueError("inputs do not match the signature")
    spans: list[Any] = []
    for axis, kind in zip(axes, params, strict=True):
        if type(axis) is list and len(axis) == 3 and "domain" in case and kind in _VALUE_TYPES:
            if axis[0] != kind:
                raise ValueError("inputs do not match the signature")
            spans.append(range(_ordinal(kind, axis[1]), _ordinal(kind, axis[2]) + 1))
        else:
            neutral(kind, axis)
            spans.append([axis])
    size = 1
    for span in spans:
        size *= len(span)
    if not 0 < size <= MAX_DOMAIN:
        raise ValueError(f"a domain needs between 1 and {MAX_DOMAIN} points")
    for point in itertools.product(*spans):
        yield [
            [kind, _payload(kind, n)] if isinstance(n, int) else n
            for kind, n in zip(params, point, strict=True)
        ]


_EDGE_CHARS = ["0000", "0020", "0030", "0041", "0061", "007f", "0080", "d800", "dfff", "ffff"]
# Empty, space, digit, letters, a surrogate pair and each unpaired half.
_EDGE_STRINGS = ["", "0020", "0030", "0041", "0061", "d83dde00", "d83d", "de00"]


def _edges(kind: str) -> list[list[Any]]:
    """Return the boundary values of one parameter type, in a fixed order."""
    if kind.endswith("[]"):
        payloads = [value[1] for value in _edges(kind[:-2])]
        solid = [payload for payload in payloads if payload is not None]
        return [list(_NULL), [kind, []], [kind, solid[len(solid) // 2 :][:1]], [kind, payloads]]
    if kind in ("List", "Set", "Map"):
        # The descriptor erases the entry type, so no entry can be derived from it.
        return [list(_NULL), [kind.lower(), []]]
    base = _UNBOXED.get(kind, kind)
    if base in _BITS:
        top = 1 << (_BITS[base] - 1)
        values = [str(n) for n in (-top, -top + 1, -1, 0, 1, top - 2, top - 1)]
    else:
        values = {"boolean": ["false", "true"], "char": _EDGE_CHARS, "String": _EDGE_STRINGS}[base]
    return ([] if kind in _VALUE_TYPES else [list(_NULL)]) + [[base, value] for value in values]


def boundaries(signature: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Derive boundary cases from the parameter types alone, with no randomness.

    Every boundary value of every parameter appears at least once. Further combinations
    are chosen by hashing the seed, so the same signature always gives the same cases.
    """
    _, params, _ = parse_signature(signature)
    seed = fingerprint("generator", [signature, GENERATOR, str(MAX_GENERATED)])
    axes = [_edges(kind) for kind in params]
    space = 1
    for axis in axes:
        space *= len(axis)
    if space <= MAX_GENERATED:
        chosen = list(range(space))
    else:
        picked = set()
        for row in range(max(len(axis) for axis in axes)):
            index = 0
            for axis in axes:
                index = index * len(axis) + row % len(axis)
            picked.add(index)
        counter = 0
        while len(picked) < MAX_GENERATED:
            picked.add(int(fingerprint("sample", [seed, str(counter)]), 16) % space)
            counter += 1
        chosen = sorted(picked)
    cases = []
    for index in chosen:
        inputs: list[Any] = []
        for axis in reversed(axes):
            index, position = divmod(index, len(axis))
            inputs.insert(0, axis[position])
        cases.append({"origin": ["generated", GENERATOR, seed], "inputs": inputs})
        cases[-1]["expected"] = list(UNKNOWN)
    summary = {
        "generator": GENERATOR,
        "seed": seed,
        "space": str(space),
        "count": str(len(cases)),
        "sampled": "true" if space > len(cases) else "false",
    }
    return cases, summary


class _Module:
    """Parsed generated file: its classes and what its imported names refer to."""

    def __init__(self, source: str) -> None:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            raise Blocked("syntax-error") from None
        self.runtime: set[str] = set()
        self.foreign: dict[str, str] = {}
        self.classes: dict[str, ast.ClassDef] = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                self.classes[node.name] = node
            else:
                _bind_import(node, self.runtime, self.foreign)


def _bind_import(node: ast.AST, runtime: set[str], foreign: dict[str, str]) -> bool:
    """Record what an import statement binds. Runtime helpers are the only trusted import."""
    if isinstance(node, ast.ImportFrom):
        for alias in node.names:
            if node.module == "j2py_runtime" and not node.level and not alias.asname:
                runtime.add(alias.name)
            else:
                foreign[alias.asname or alias.name] = node.module or "."
    elif isinstance(node, ast.Import):
        for alias in node.names:
            foreign[alias.asname or alias.name.partition(".")[0]] = alias.name
    return isinstance(node, ast.Import | ast.ImportFrom)


class _SliceBindings(ast.NodeTransformer):
    """Drop imports and refuse a placeholder exactly where its value would be read."""

    def __init__(self) -> None:
        self.refusals: dict[ast.Name, str] = {}

    def visit_Name(self, node: ast.Name) -> ast.expr:
        reason = self.refusals.get(node)
        if reason is None:
            return node
        return ast.Call(ast.Name("_j2py_blocked", ast.Load()), [ast.Constant(reason)], [])

    def visit_Import(self, node: ast.AST) -> ast.AST:
        return ast.Pass()

    visit_ImportFrom = visit_Import


def _class_members(cls: ast.ClassDef, name: str) -> tuple[list[ast.FunctionDef], list[ast.stmt]]:
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name]
    constants: list[ast.stmt] = [
        n
        for n in cls.body
        if isinstance(n, ast.Assign | ast.AnnAssign)
        and any(
            isinstance(t, ast.Name) and t.id == name
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
        )
    ]
    return methods, constants


def _dispatcher_fallback(methods: list[ast.FunctionDef], prefix: str) -> ast.stmt | None:
    """Reject stub dispatchers. Guard a working dispatcher's final fallthrough per input."""
    if len(methods) < 2:
        return None
    if any("overload" not in [ast.unparse(d) for d in m.decorator_list] for m in methods[:-1]):
        raise Blocked(prefix + "ambiguous-overload")
    # Only the terminal raise of an emitted *args dispatcher is a refusal.
    # An application branch can raise exactly the same exception and message.
    last = methods[-1]
    tail = last.body[-1]
    if last.args.vararg is None or not isinstance(tail, ast.Raise):
        return None
    match tail.exc:
        case ast.Call(func=ast.Name(id=kind), args=[ast.Constant(value=message)], keywords=[]):
            if kind == "NotImplementedError" and message == "j2py overload dispatch required":
                raise Blocked(prefix + "manual-overload")
            if kind == "TypeError" and message == f"{last.name} overload dispatch is ambiguous":
                raise Blocked(prefix + "ambiguous-overload")
            if kind == "TypeError" and message == f"{last.name} overload dispatch failed":
                reason = prefix + "overload-dispatch-failed"
                return ast.parse(f"_j2py_blocked({reason!r})").body[0]
    return None


def slice_method(
    source: str,
    owner: str,
    name: str,
    dependencies: dict[str, str] | None = None,
    *,
    qualified_names: dict[str, str] | None = None,
    java_references: dict[str, list[str]] | None = None,
    unresolved: set[str] | None = None,
) -> tuple[str, list[str]]:
    """Return a module holding one static method and the members it reaches.

    Nothing else in the generated files will run. The second value lists the
    runtime helpers the module needs. Missing imports and helper stubs are
    also reported to the caller, even when no input took the affected path.
    """
    sources = dependencies or {}
    modules: dict[str, _Module] = {"": _Module(source)}
    homes: dict[str, str] = {}
    kept: dict[tuple[str, str], tuple[int, ast.stmt]] = {}
    before: dict[str, set[str]] = {}
    runtime: set[str] = set()
    missing: dict[str, str] = {}
    target, constants = _class_members(
        modules[""].classes.get(owner, cast(ast.ClassDef, ast.parse("class _: pass").body[0])), name
    )
    if not target:
        raise Blocked("method-not-found")
    if constants:
        raise Blocked("ambiguous-overload")
    pending = [("", owner, name)]
    while pending:
        home, cls_name, member = pending.pop()
        if homes.setdefault(cls_name, home) != home or cls_name in missing:
            raise Blocked(f"dependency:{cls_name}:duplicate")
        if (cls_name, member) in kept:
            continue
        if len(kept) >= MAX_MEMBERS:
            raise Blocked("dependency-limit")
        module = modules[home]
        cls = module.classes[cls_name]
        methods, constants = _class_members(cls, member)
        selected = (cls_name, member) == (owner, name)
        try:
            label = f"dependency:{cls_name}.{member}"
            if methods and not constants:
                fallback = _dispatcher_fallback(methods, "" if selected else label + ":")
                node: ast.stmt = methods[-1]
                if [ast.unparse(d) for d in methods[-1].decorator_list] != ["staticmethod"]:
                    raise Blocked("not-static" if selected else label)
                methods[-1].decorator_list = []
            elif len(constants) == 1 and not methods and getattr(constants[0], "value", None):
                constant: Any = constants[0].value  # type: ignore[attr-defined]  # checked above
                node = ast.Assign(targets=[ast.Name(member, ast.Store())], value=constant)
                literal = all(
                    isinstance(
                        n, ast.Constant | ast.UnaryOp | ast.BinOp | ast.operator | ast.unaryop
                    )
                    for n in ast.walk(constant)
                )
                for other in cls.body:
                    if other is constants[0] or isinstance(other, ast.FunctionDef | ast.ClassDef):
                        continue
                    mentions = [
                        n
                        for n in ast.walk(other)
                        if (isinstance(n, ast.Name) and n.id == member)
                        or (isinstance(n, ast.Attribute) and n.attr == member)
                    ]
                    reads = isinstance(other, ast.Assign | ast.AnnAssign) and all(
                        isinstance(n.ctx, ast.Load) for n in mentions
                    )
                    if mentions and not (literal and reads):
                        # A static initialiser may change the constant after its definition.
                        raise Blocked(f"{label}:static-initializer")
            else:
                raise Blocked(label)
            position = cls.body.index(methods[-1] if methods else constants[0])
            local_runtime: set[str] = set()
            local_foreign: dict[str, str] = {}
            bound: set[str] = set()
            used: list[ast.Name] = []
            qualified: dict[int, str] = {}
            for child in ast.walk(node):
                # Annotations never run in the child, so they cannot introduce dependencies.
                if isinstance(child, ast.arg):
                    child.annotation = None
                elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                    child.returns = None
                elif isinstance(child, ast.AnnAssign):
                    child.annotation = ast.Constant(None)
            for child in ast.walk(node):
                identifier = getattr(child, "attr", None) or getattr(child, "id", None)
                if isinstance(identifier, str) and identifier.startswith("__"):
                    raise Blocked(f"unsafe-name:{identifier}")
                if isinstance(child, ast.arg):
                    bound.add(child.arg)
                elif isinstance(child, ast.Name):
                    if isinstance(child.ctx, ast.Load):
                        used.append(child)
                    else:
                        bound.add(child.id)
                elif isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name):
                    qualified[id(child.value)] = child.attr
                elif isinstance(
                    child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.ExceptHandler
                ):
                    bound.add(child.name or "")
                elif isinstance(child, ast.Global | ast.Nonlocal):
                    raise Blocked(f"dependency:{child.names[0]}")
                else:
                    _bind_import(child, local_runtime, local_foreign)
            foreign = {**module.foreign, **local_foreign}
            bindings = _SliceBindings()
            for reference in used:
                free = reference.id
                attribute = qualified.get(id(reference))
                if free in bound:
                    continue
                if not methods and not attribute and _class_members(cls, free) != ([], []):
                    pending.append((home, cls_name, free))
                elif free in module.classes or (
                    free in foreign and (free in sources or free in modules[""].classes)
                ):
                    if not attribute:
                        raise Blocked(f"dependency:{free}")
                    there = home if free in module.classes else free if free in sources else ""
                    if free in foreign and qualified_names is not None:
                        # A static import or a fully qualified call can lose its
                        # package during translation. Check both sides of the binding.
                        for java in (java_references or {}).get(f"{cls_name}.{member}", []):
                            if java.rpartition(".")[2] == free and java != foreign[free]:
                                raise Blocked(f"dependency:{java}:import-mismatch")
                        if qualified_names.get(free) != foreign[free]:
                            raise Blocked(f"dependency:{foreign[free]}")
                    if there not in modules:
                        modules[there] = _Module(sources[there])
                    if free not in modules[there].classes:
                        raise Blocked(f"dependency:{free}")
                    pending.append((there, free, attribute))
                    if not methods and free != cls_name:
                        before.setdefault(cls_name, set()).add(free)
                elif free in module.runtime or free in local_runtime:
                    if free not in _RUNTIME_PLACEHOLDERS:
                        runtime.add(free)
                        continue
                    reason = f"platform-stub:{_RUNTIME_PLACEHOLDERS[free]}"
                    if attribute:
                        attr = "getInstance" if attribute == "get_instance" else attribute
                        reason += f".{attr}"
                    if not methods:
                        raise Blocked(reason)
                    bindings.refusals[reference] = reason
                    if unresolved is not None:
                        unresolved.add(reason)
                elif free in foreign:
                    if not attribute or free in homes:
                        raise Blocked(f"dependency:{foreign[free]}")
                    # Only a case that reaches the missing class is blocked.
                    reason = f"dependency:{foreign[free]}"
                    if missing.setdefault(free, reason) != reason:
                        raise Blocked(f"dependency:{free}:duplicate")
                    if unresolved is not None:
                        unresolved.add(reason)
                elif free not in _BUILTINS:
                    raise Blocked(f"dependency:{free}")
            if methods:
                if (fallback is not None or bindings.refusals) and "_j2py_blocked" in bound:
                    raise Blocked("unsafe-name:_j2py_blocked")
                node = bindings.visit(node)
                if fallback is not None:
                    methods[-1].body[-1] = fallback
                methods[-1].decorator_list = [ast.Name("staticmethod", ast.Load())]
            kept[cls_name, member] = (position, node)
        except Blocked as exc:
            if not methods or selected:
                raise
            # The member is kept as a stub. Only a case that reaches it is blocked.
            if unresolved is not None:
                unresolved.add(str(exc))
            stub = f"@staticmethod\ndef {member}(*args, **kwargs):\n    _j2py_blocked({str(exc)!r})"
            kept[cls_name, member] = (cls.body.index(methods[-1]), ast.parse(stub).body[0])
    ordered: list[str] = []

    def place(cls_name: str, trail: tuple[str, ...]) -> None:
        if cls_name in ordered:
            return
        if cls_name in trail:
            raise Blocked(f"dependency:{cls_name}:cycle")
        for earlier in sorted(before.get(cls_name, ())):
            place(earlier, (*trail, cls_name))
        ordered.append(cls_name)

    for cls_name in sorted(homes):
        place(cls_name, ())
    body: list[ast.stmt] = [
        ast.parse(f"{name} = _j2py_missing({reason!r})").body[0]
        for name, reason in sorted(missing.items())
        if name not in homes
    ]
    body += [
        ast.ClassDef(
            name=cls_name,
            bases=[],
            keywords=[],
            decorator_list=[],
            body=[
                n for (c, _), (_, n) in sorted(kept.items(), key=lambda i: i[1][0]) if c == cls_name
            ],
        )
        for cls_name in ordered
    ]
    tree = ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))
    return ast.unparse(tree) + "\n", sorted(runtime)


class Stopped(Exception):
    """The child was killed. Carries the reason and the rows it had completed."""

    def __init__(self, reason: str, limits: list[str], rows: list[list[Any]]) -> None:
        super().__init__(reason)
        self.reason, self.limits, self.rows = reason, limits, rows


def _resident(pid: int) -> int:
    """Return the resident memory of a process in bytes, or 0 when it cannot be read."""
    try:
        listing = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, timeout=2, check=False
        )
        return int(listing.stdout.strip() or 0) * 1024
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0


def _execute(
    runtime: bytes, job: dict[str, Any], timeout: float = TIMEOUT
) -> tuple[list[str], list[list[Any]]]:
    """Run the inputs of a job in a single child. Return its limits and completed rows."""
    job = dict(
        job, builtins=sorted(_BUILTINS), denied=_DENIED.split(), cpu=int(TIMEOUT) + 2, memory=MEMORY
    )
    stopped = None
    # A timed-out communicate(input=...) may have written only part of a pipe.
    # Finish staging stdin before the child starts so polling cannot truncate it.
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile() as request:
        request.write(json.dumps(job).encode("ascii"))
        request.seek(0)
        root = Path(directory)
        (root / "j2py_runtime.py").write_bytes(runtime)
        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", "-c", _WORKER],
            cwd=root,
            env={},
            stdin=request,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc:
            started = time.monotonic()
            while True:
                try:
                    output = proc.communicate(timeout=0.1)[0]
                    break
                except subprocess.TimeoutExpired:
                    pass
                # Not every platform enforces an address-space limit, so watch the child.
                if time.monotonic() - started > timeout:
                    stopped = "timeout"
                elif _resident(proc.pid) > MEMORY:
                    stopped = "memory-limit"
                if stopped:
                    proc.kill()
                    output = proc.communicate()[0]
                    break
    lines = output.decode("ascii").split("\n")[:-1]  # Drop a row cut off by the kill.
    rows = [json.loads(line) for line in lines]
    if any(type(row) is not list or not row for row in rows):
        raise ValueError("malformed worker output")
    limits, rows = (rows[0][1:], rows[1:]) if rows and rows[0][0] == "limits" else ([], [])
    if stopped:
        raise Stopped(stopped, limits, rows)
    return limits, rows


def _compare(
    row: list[Any], returns: str, case: dict[str, Any], mapped: dict[str, str]
) -> dict[str, Any]:
    """Keep the actual Python outcome even when the reference cannot be compared."""
    if row[0] == "refused":
        return {"state": "blocked", "reason": row[1]}
    if row[0] == "throw":
        outcome = ["throw", row[1]]
    elif _conforms(row[1], returns):
        outcome = ["return", *_typed(row[1], returns)]
    else:
        outcome = ["value", row[1]]
    result: dict[str, Any] = {
        "python_outcome": outcome,
        "observed_id": fingerprint("outcome", outcome),
    }
    expected = case["expected"]
    if expected == UNKNOWN and case.get("reference", [""])[0] == "blocked":
        result.update(state="blocked", reason=case["reference"][1])
        return result
    if expected[0] == "throw":
        java = expected[1]
        python_class = getattr(builtins, mapped.get(java, ""), None)
        if not isinstance(python_class, type) or not issubclass(python_class, Exception):
            result.update(state="blocked", reason=f"exception-unmapped:{java}")
            return result
        # The worker reports the actual exception followed by its base classes.
        if row[0] == "throw":
            result["python_exception"] = row[1]
            if f"builtins.{python_class.__name__}" in row[1:]:
                result.update(state="match", observed=outcome)
            else:
                result.update(state="divergent", reason="exception-mismatch")
            return result
    if outcome[0] == "value":
        result.update(state="divergent", reason=f"result-not-{returns}", python_result=row[1])
    elif expected == UNKNOWN:
        result.update(state="untested", reason="no-reference")
    elif row[0] == "throw":
        result.update(state="divergent", reason="return-versus-throw", python_exception=row[1])
    elif expected[0] == "throw":
        result.update(state="divergent", reason="throw-versus-return", observed=outcome)
    else:
        state = "match" if row[1] == neutral(returns, expected[1:]) else "divergent"
        result.update(state=state, observed=outcome)
    return result


def point_ids(signature_id: str, inputs: list[Any], expected_id: str) -> dict[str, str]:
    """Bind one typed input to a method and an independent expectation."""
    input_id = fingerprint("inputs", inputs)
    return {
        "input_id": input_id,
        "expected_id": expected_id,
        "case_id": fingerprint("case", [signature_id, input_id, expected_id]),
    }


def policy_id(record: dict[str, Any]) -> str:
    """Identify the comparison policy without loading or executing a bundle."""
    exceptions = sorted(record.get("exceptions", []))
    reference = record.get("reference")
    return fingerprint(
        "policy",
        [
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            COMPARATOR,
            fingerprint("exceptions", exceptions),
            fingerprint("reference", sorted(map(list, reference.items())))
            if reference
            else "literal-only",
            ISOLATION,
            platform.python_implementation() + platform.python_version(),
            record["translation"],
        ],
    )


def attempt_digests(
    record: dict[str, Any], attempts: list[dict[str, Any]]
) -> Iterator[tuple[dict[str, Any], str]]:
    """Bind complete observations, including compressed domains, to the exported cases."""
    record_id = fingerprint("record", json.dumps(record, sort_keys=True))
    for index, attempt in enumerate(attempts):
        data = {k: v for k, v in attempt.items() if k != "attempt_digest"}
        yield (
            attempt,
            fingerprint("attempt", [record_id, str(index), json.dumps(data, sort_keys=True)]),
        )


def implementation_id(
    record: dict[str, Any], source: bytes, runtime: bytes, dependencies: dict[str, bytes]
) -> str:
    """Identify the exact implementation used for replay or checked for freshness."""
    manifest = [["j2py_runtime.py", hashlib.sha256(runtime).hexdigest()]]
    for qualified, java_digest in record.get("dependencies", []):
        name = qualified.rpartition(".")[2]
        manifest.append([f"{qualified}.java", java_digest])
        manifest.append([f"{name}.py", hashlib.sha256(dependencies[name]).hexdigest()])
    return fingerprint(
        "implementation",
        [
            record["java_sha256"],
            hashlib.sha256(source).hexdigest(),
            fingerprint("dependencies", sorted(manifest)),
        ],
    )


def replay(root: Path, *, input_states: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Execute every case, optionally retaining the strongest state per typed input.

    Summarise before compressing domain results. The five saved counterexamples
    alone cannot reconstruct the states of overlapping domains.
    """
    priority = {"untested": 0, "match": 1, "blocked": 2, "divergent": 3}
    record = json.loads((root / "cases.json").read_bytes())
    if record["schema"] != SCHEMA or not record["cases"]:
        raise ValueError("unsupported replay contract")
    signature = record["signature"]
    _, params, returns = parse_signature(signature)
    python_owner, python_name = record["python"]
    source = (root / "translated.py").read_bytes()
    runtime = (root / "j2py_runtime.py").read_bytes()
    dependencies: dict[str, bytes] = {}
    qualified_names = {python_owner: signature.partition("#")[0]}
    for qualified, _ in record.get("dependencies", []):
        class_name = qualified.rpartition(".")[2]
        if class_name in qualified_names or not _JAVA_CLASS.fullmatch(qualified):
            raise ValueError("invalid dependency manifest")
        qualified_names[class_name] = qualified
        dependencies[class_name] = (root / "dependencies" / f"{class_name}.py").read_bytes()
    mapped = dict(record.get("exceptions", []))
    implementation = implementation_id(record, source, runtime, dependencies)
    policy = policy_id(record)
    signature_id = fingerprint("signature", signature)
    points = [list(expand(case, params, returns)) for case in record["cases"]]
    generated = [case for case in record["cases"] if case.get("origin", [""])[0] == "generated"]
    if generated or "generated" in record:
        # A reference run may fill in the expected outcome. Origin and inputs stay derived.
        derived, summary = boundaries(signature)
        bare = [
            {"origin": c["origin"], "inputs": c["inputs"], "expected": UNKNOWN} for c in generated
        ]
        if bare != derived or record.get("generated") != summary:
            raise ValueError("generated cases do not match their generator")
    method, blocked = None, "syntax-error"
    unresolved: set[str] = set()
    try:
        if record.get("reference", {}).get("unavailable") == SIGNATURE_MISMATCH:
            raise Blocked(SIGNATURE_MISMATCH)
        method, helpers = slice_method(
            source.decode("utf-8"),
            python_owner,
            python_name,
            {name: data.decode("utf-8") for name, data in dependencies.items()},
            qualified_names=qualified_names,
            java_references=record.get("java_references"),
            unresolved=unresolved,
        )
    except Blocked as exc:
        blocked = str(exc)
    except UnicodeDecodeError:
        pass

    def run(
        inputs: list[Any], timeout: float = TIMEOUT, **options: Any
    ) -> tuple[list[str], list[list[Any]], str]:
        """Execute typed inputs in one child. Return limits, rows and why any row is missing."""
        if method is None:
            return [], [], blocked
        job = {
            "source": method,
            "runtime": helpers,
            "owner": python_owner,
            "name": python_name,
            "inputs": [
                [neutral(kind, value) for kind, value in zip(params, point, strict=True)]
                for point in inputs
            ],
        }
        try:
            return *_execute(runtime, job | options, timeout), "worker-failed"
        except Stopped as exc:
            return exc.limits, exc.rows, exc.reason
        except (OSError, ValueError) as exc:
            return [], [], type(exc).__name__

    # Generated inputs share children. One that stalls is blocked and the rest resume.
    shared: dict[int, tuple[list[str], list[list[Any]], str]] = {}
    pending = [n for n, case in enumerate(record["cases"]) if case in generated]
    while pending:
        limits, rows, reason = run(
            [points[n][0] for n in pending], flush=True, timeout=GENERATED_TIMEOUT
        )
        rows = rows[: len(pending)]
        for n, done in zip(pending, rows, strict=False):
            shared[n] = (limits, [done], reason)
        if method is None or len(rows) < len(pending):
            shared[pending[len(rows)]] = (limits, [], reason)
        pending = pending[len(rows) + 1 :]
    attempts = []
    for number, (case, inputs) in enumerate(zip(record["cases"], points, strict=True)):
        limits, rows, reason = shared[number] if number in shared else run(inputs)
        outcome_id = fingerprint("outcome", case["expected"])
        results = []
        for index, point in enumerate(inputs):
            ids = point_ids(signature_id, point, outcome_id)
            result: dict[str, Any] = {
                **ids,
                "inputs": point,
                "run_key": fingerprint("run", [ids["case_id"], implementation, policy]),
            }
            if index >= len(rows):
                result.update(state="blocked", reason=reason)
            else:
                result.update(_compare(rows[index], returns, case, mapped))
            if input_states is not None:
                key, state = ids["input_id"], result["state"]
                if key not in input_states or priority[state] > priority[input_states[key]]:
                    input_states[key] = state
            results.append(result)
        attempt = dict(
            case,
            attempt_id=uuid.uuid4().hex,
            signature_id=signature_id,
            expected_id=outcome_id,
            implementation=implementation,
            policy=policy,
            limits=limits,
        )
        if "inputs" in case:
            attempt.update(results[0])
        else:
            # One row per reviewed domain. Each point keeps its own case ID and run key.
            states = [r["state"] for r in results]
            cases_id = fingerprint("cases", [r["case_id"] for r in results])
            examples = (
                r for state in ("divergent", "blocked") for r in results if r["state"] == state
            )
            observations = [r.get("observed_id") for r in results]
            if observations[0] is not None and len(set(observations)) == 1:
                attempt.update(
                    observed_id=observations[0], python_outcome=results[0]["python_outcome"]
                )
            attempt.update(
                observations_id=fingerprint("observations", observations),
                count=len(results),
                cases_id=cases_id,
                run_key=fingerprint("run", [cases_id, implementation, policy]),
                state=next(s for s in ("divergent", "blocked", "match") if s in states),
                states={s: states.count(s) for s in sorted(set(states))},
                counterexamples=list(itertools.islice(examples, COUNTEREXAMPLES)),
            )
        attempts.append(attempt)
    # A dispatcher may also mention helpers used only by other overloads. We
    # can rule them out when every possible primitive input actually ran.
    if unresolved and not _covered_domain(params, points, attempts):
        reasons = sorted(unresolved)
        for attempt in attempts:
            attempt["unresolved"] = reasons
    for attempt, digest in attempt_digests(record, attempts):
        attempt["attempt_digest"] = digest
    return attempts


def _covered_domain(
    params: list[str], points: list[list[list[list[Any]]]], attempts: list[dict[str, Any]]
) -> bool:
    """Prove full coverage only for finite primitive domains with observed matches."""
    widths = {**_BITS, "boolean": 1, "char": 16}
    if any(kind not in widths for kind in params):
        return False
    size = 1 << sum(widths[kind] for kind in params)
    if sum(map(len, points)) < size:
        return False
    matched = {
        tuple(value[1] for value in point)
        for attempt, cases in zip(attempts, points, strict=True)
        if attempt["state"] == "match"
        for point in cases
    }
    return len(matched) == size


def test_method_replay() -> None:
    attempts = replay(Path(__file__).parent)
    failures = [a for a in attempts if a["state"] not in ("match", "untested")]
    assert not failures, json.dumps(failures, indent=2)
    if not any(a["state"] == "match" for a in attempts):
        from unittest import SkipTest

        raise SkipTest("untested: no independent reference outcome")
    assert not attempts[0].get("unresolved"), f"blocked: {attempts[0]['unresolved']}"
