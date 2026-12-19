"""Standalone pytest replay for one isolated static method (ADR 0014).

Explicitly run pytest on replay.py in a trusted bundle. No discovery-time execution.
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
import platform
import re
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

SCHEMA = "j2py.method.v1"
TIMEOUT = 10
MAX_DOMAIN = 1 << 20
COUNTEREXAMPLES = 5
TYPES = {"I": "int", "J": "long", "Z": "boolean", "C": "char"}
_SIGNATURE = re.compile(r"((?:\w+[.])*\w+)#(\w+)[(]([IJZC]*)[)]([IJZC])")
_DECIMAL = re.compile(r"0|-?[1-9][0-9]*")
_CHAR = re.compile(r"[0-9a-f]{4}")
_BITS = {"int": 32, "long": 64}
# Names an isolated method may use without a resolved dependency.
_BUILTINS = frozenset(
    "abs all any bool chr divmod enumerate int isinstance len list max min ord range "  # noqa: SIM905
    "reversed sorted str sum tuple zip ArithmeticError Exception IndexError OverflowError "
    "TypeError ValueError ZeroDivisionError".split()
)
_WORKER = """
import json, os, sys
sys.path.append(".")
job = json.load(sys.stdin)
out, sys.stdout = sys.stdout, open(os.devnull, "w")
scope = {}
exec(compile(job["source"], "translated-method", "exec"), scope)
method = scope[job["name"]]
decode = {"int": int, "long": int, "boolean": "true".__eq__, "char": lambda p: chr(int(p, 16))}
bits = {"int": 32, "long": 64}
kind = job["returns"]
limit = 2 ** (bits[kind] - 1) if kind in bits else 0
for payloads in job["inputs"]:
    try:
        value = method(*(decode[t](p) for t, p in zip(job["params"], payloads)))
    except Exception as exc:
        row = ["throw", type(exc).__module__ + "." + type(exc).__qualname__]
    else:
        if kind in bits and type(value) is int and -limit <= value < limit:
            row = ["return", kind, str(value)]
        elif kind == "boolean" and type(value) is bool:
            row = ["return", kind, "true" if value else "false"]
        elif kind == "char" and type(value) is str and len(value) == 1 and ord(value) < 65536:
            row = ["return", kind, format(ord(value), "04x")]
        else:
            row = ["invalid", type(value).__name__]
    out.write(json.dumps(row) + "\\n")
out.flush()
"""


class Blocked(Exception):
    """The method cannot be compared. The message is the recorded reason."""


def fingerprint(kind: str, value: object) -> str:
    encoded = json.dumps(
        [SCHEMA, kind, value], ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def parse_signature(signature: str) -> tuple[str, list[str], str]:
    """Return the simple owner name, parameter types and return type."""
    match = _SIGNATURE.fullmatch(signature)
    if not match:
        raise ValueError(f"unsupported signature {signature!r}")
    owner, _, params, returns = match.groups()
    return owner.rpartition(".")[2], [TYPES[c] for c in params], TYPES[returns]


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


def expand(case: dict, params: list[str], returns: str) -> Iterator[list[list[str]]]:
    """Yield the typed inputs of a case, or of every point in its domain, in order."""
    expected = case["expected"]
    if len(expected) != 3 or expected[:2] != ["return", returns]:
        raise ValueError("expected outcome does not match the signature")
    _ordinal(returns, expected[2])
    if ("inputs" in case) == ("domain" in case):
        raise ValueError("a case needs either inputs or a domain")
    axes = case["inputs"] if "inputs" in case else case["domain"]
    widths = (2,) if "inputs" in case else (2, 3)
    if len(axes) != len(params) or any(
        len(axis) not in widths or axis[0] != kind for axis, kind in zip(axes, params, strict=True)
    ):
        raise ValueError("inputs do not match the signature")
    spans = [range(_ordinal(a[0], a[1]), _ordinal(a[0], a[-1]) + 1) for a in axes]
    size = 1
    for span in spans:
        size *= len(span)
    if not 0 < size <= MAX_DOMAIN:
        raise ValueError(f"a domain needs between 1 and {MAX_DOMAIN} points")
    for point in itertools.product(*spans):
        yield [[kind, _payload(kind, n)] for kind, n in zip(params, point, strict=True)]


def isolate(source: str, owner: str, name: str) -> str:
    """Return one static method as a module. Nothing else in the file will run."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        raise Blocked("syntax-error") from None
    runtime = {
        alias.asname or alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "j2py_runtime" and not node.level
        for alias in node.names
    }
    methods = [
        node
        for cls in tree.body
        if isinstance(cls, ast.ClassDef) and cls.name == owner
        for node in cls.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    if not methods:
        raise Blocked("method-not-found")
    if len(methods) > 1:
        raise Blocked("ambiguous-overload")
    method = methods[0]
    if [ast.unparse(d) for d in method.decorator_list] != ["staticmethod"]:
        raise Blocked("not-static")
    method.decorator_list = []
    # Annotations never run in the child, so they cannot introduce dependencies.
    for node in ast.walk(method):
        if isinstance(node, ast.arg):
            node.annotation = None
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            node.returns = None
        elif isinstance(node, ast.AnnAssign):
            node.annotation = ast.Constant(None)
    bound: set[str] = set()
    used: set[str] = set()
    for node in ast.walk(method):
        if isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name):
            (used if isinstance(node.ctx, ast.Load) else bound).add(node.id)
        elif isinstance(
            node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.ExceptHandler
        ):
            bound.add(node.name or "")
        elif isinstance(node, ast.Import | ast.ImportFrom):
            module = getattr(node, "module", None) or node.names[0].name
            if not (isinstance(node, ast.ImportFrom) and module == "j2py_runtime"):
                raise Blocked(f"dependency:{module}")
            bound.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            raise Blocked(f"dependency:{node.names[0]}")
    free = used - bound - _BUILTINS
    if free - runtime:
        raise Blocked(f"dependency:{min(free - runtime)}")
    imports = f"from j2py_runtime import {', '.join(sorted(free))}\n" if free else ""
    return imports + ast.unparse(method) + "\n"


def _execute(runtime: bytes, job: dict) -> list[list[str]]:
    """Run every input of one case in a single child. Return the rows it completed."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "j2py_runtime.py").write_bytes(runtime)
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", _WORKER],
            cwd=root,
            env={},
            input=json.dumps(job).encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
            check=False,
        )
    rows = [json.loads(line) for line in proc.stdout.decode("ascii").splitlines()]
    if any(type(row) is not list or len(row) not in (2, 3) for row in rows):
        raise ValueError("malformed worker output")
    return rows


def replay(root: Path) -> list[dict]:
    """Recompute identities and execute every case. Never trust a saved verdict."""
    record = json.loads((root / "cases.json").read_bytes())
    if record["schema"] != SCHEMA or not record["cases"]:
        raise ValueError("unsupported replay contract")
    signature = record["signature"]
    _, params, returns = parse_signature(signature)
    python_owner, python_name = record["python"]
    source = (root / "translated.py").read_bytes()
    runtime = (root / "j2py_runtime.py").read_bytes()
    dependencies = fingerprint(
        "dependencies", [["j2py_runtime.py", hashlib.sha256(runtime).hexdigest()]]
    )
    implementation = fingerprint(
        "implementation",
        [
            record["java_sha256"],
            hashlib.sha256(source).hexdigest(),
            dependencies,
        ],
    )
    policy = fingerprint(
        "policy",
        [
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "exact-primitive-v1",
            fingerprint("exceptions", []),
            "literal-only",
            platform.python_implementation() + platform.python_version(),
            record["translation"],
        ],
    )
    signature_id = fingerprint("signature", signature)
    points = [list(expand(case, params, returns)) for case in record["cases"]]
    method, blocked = None, "syntax-error"
    try:
        method = isolate(source.decode("utf-8"), python_owner, python_name)
    except Blocked as exc:
        blocked = str(exc)
    except UnicodeDecodeError:
        pass
    attempts = []
    for case, inputs in zip(record["cases"], points, strict=True):
        reason = blocked
        rows: list[list[str]] = []
        if method is not None:
            job = {
                "source": "from __future__ import annotations\n" + method,
                "name": python_name,
                "params": params,
                "returns": returns,
                "inputs": [[pair[1] for pair in point] for point in inputs],
            }
            try:
                rows = _execute(runtime, job)
                reason = "worker-failed"
            except subprocess.TimeoutExpired:
                reason = "timeout"
            except (OSError, ValueError) as exc:
                reason = type(exc).__name__
        outcome_id = fingerprint("outcome", case["expected"])
        results = []
        for index, point in enumerate(inputs):
            case_id = fingerprint("case", [signature_id, fingerprint("inputs", point), outcome_id])
            result: dict = {
                "inputs": point,
                "case_id": case_id,
                "run_key": fingerprint("run", [case_id, implementation, policy]),
            }
            row = rows[index] if index < len(rows) else None
            if row is None:
                result.update(state="blocked", reason=reason)
            elif row[0] == "invalid":
                result.update(state="blocked", reason=f"result-type:{row[1]}")
            elif row[0] == "throw":
                # Comparing exceptions needs the pinned mapping. A throw never matches a return.
                result.update(
                    state="divergent", reason="return-versus-throw", python_exception=row[1]
                )
            else:
                result.update(
                    state="match" if row == case["expected"] else "divergent", observed=row
                )
            results.append(result)
        attempt = dict(
            case, attempt_id=uuid.uuid4().hex, implementation=implementation, policy=policy
        )
        if "inputs" in case:
            attempt.update(results[0])
        else:
            # One row per reviewed domain. Each point keeps its own case ID and run key.
            states = [r["state"] for r in results]
            cases_id = fingerprint("cases", [r["case_id"] for r in results])
            attempt.update(
                count=len(results),
                cases_id=cases_id,
                run_key=fingerprint("run", [cases_id, implementation, policy]),
                state=next(s for s in ("divergent", "blocked", "match") if s in states),
                states={s: states.count(s) for s in sorted(set(states))},
                counterexamples=[r for r in results if r["state"] != "match"][:COUNTEREXAMPLES],
            )
        attempts.append(attempt)
    return attempts


def test_method_replay() -> None:
    attempts = replay(Path(__file__).parent)
    failures = [a for a in attempts if a["state"] != "match"]
    assert not failures, json.dumps(failures, indent=2)
