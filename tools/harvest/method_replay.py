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
ISOLATION = "slice-audit-rlimit-v1"
MEMORY = 1 << 30
MAX_MEMBERS = 256
# Names a sliced method may use without a resolved dependency.
_BUILTINS = frozenset(
    "abs all any bool chr dict divmod enumerate filter float frozenset int isinstance iter "  # noqa: SIM905
    "len list map max min next ord pow range repr reversed round set sorted str sum tuple zip "
    "ArithmeticError AssertionError AttributeError Exception IndexError KeyError LookupError "
    "NotImplementedError OverflowError RuntimeError StopIteration TypeError ValueError "
    "ZeroDivisionError".split()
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
def audit(event, args):
    if event == "open":
        mode, flags = args[1], args[2]
        if not (flags & writes if type(flags) is int else set(mode or "r") & set("wax+")):
            return
    elif not event.startswith(prefixes):
        return
    refused.append(event)
    raise Refused(event)
decode = {"int": int, "long": int, "boolean": "true".__eq__, "char": lambda p: chr(int(p, 16))}
bits = {"int": 32, "long": 64}
kind = job["returns"]
limit = 2 ** (bits[kind] - 1) if kind in bits else 0
scope = {name: getattr(j2py_runtime, name) for name in job["runtime"]}
scope["__builtins__"] = {name: getattr(builtins, name) for name in job["builtins"]}
scope["__builtins__"]["__build_class__"] = builtins.__build_class__
scope["__builtins__"]["staticmethod"] = staticmethod
scope["__name__"] = "translated"
code = compile(job["source"], "translated-method", "exec")
sys.addaudithook(audit)
exec(code, scope)
method = getattr(scope[job["owner"]], job["name"])
for payloads in job["inputs"]:
    try:
        value = method(*(decode[t](p) for t, p in zip(job["params"], payloads)))
    except (MemoryError, RecursionError) as exc:
        row = ["refused", "limit:" + type(exc).__name__]
    except Refused as exc:
        row = ["refused", "denied:" + str(exc)]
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
            row = ["refused", "result-type:" + type(value).__name__]
    if refused:
        row = ["refused", "denied:" + refused[0]]
        del refused[:]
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


class _DropImports(ast.NodeTransformer):
    def visit_Import(self, node: ast.AST) -> ast.AST:
        return ast.Pass()

    visit_ImportFrom = visit_Import


def _class_members(cls: ast.ClassDef, name: str) -> tuple[list[ast.FunctionDef], list[ast.stmt]]:
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name]
    constants = [
        n
        for n in cls.body
        if isinstance(n, ast.Assign | ast.AnnAssign)
        and any(
            isinstance(t, ast.Name) and t.id == name
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
        )
    ]
    return methods, constants


def slice_method(
    source: str, owner: str, name: str, dependencies: dict[str, str] | None = None
) -> tuple[str, list[str]]:
    """Return a module holding one static method and the members it reaches.

    Nothing else in the generated files will run. The second value lists the
    runtime helpers the module needs. An unresolved name raises Blocked.
    """
    sources = dependencies or {}
    modules: dict[str, _Module] = {"": _Module(source)}
    homes: dict[str, str] = {}
    kept: dict[tuple[str, str], tuple[int, ast.stmt]] = {}
    before: dict[str, set[str]] = {}
    runtime: set[str] = set()
    target, constants = _class_members(modules[""].classes.get(owner, ast.ClassDef(body=[])), name)
    if not target:
        raise Blocked("method-not-found")
    if len(target) > 1 or constants:
        raise Blocked("ambiguous-overload")
    if [ast.unparse(d) for d in target[0].decorator_list] != ["staticmethod"]:
        raise Blocked("not-static")
    pending = [("", owner, name)]
    while pending:
        home, cls_name, member = pending.pop()
        if (cls_name, member) in kept:
            continue
        if homes.setdefault(cls_name, home) != home:
            raise Blocked(f"dependency:{cls_name}:duplicate")
        if len(kept) >= MAX_MEMBERS:
            raise Blocked("dependency-limit")
        module = modules[home]
        cls = module.classes[cls_name]
        methods, constants = _class_members(cls, member)
        label = f"dependency:{cls_name}.{member}"
        if methods and not constants:
            node: ast.stmt = methods[-1]
            if [ast.unparse(d) for d in methods[-1].decorator_list] != ["staticmethod"]:
                raise Blocked(label)
            methods[-1].decorator_list = []
        elif len(constants) == 1 and not methods and getattr(constants[0], "value", None):
            node = ast.Assign(targets=[ast.Name(member, ast.Store())], value=constants[0].value)
            literal = all(
                isinstance(n, ast.Constant | ast.UnaryOp | ast.BinOp | ast.operator | ast.unaryop)
                for n in ast.walk(constants[0].value)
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
        if methods:
            node = _DropImports().visit(node)
            methods[-1].decorator_list = [ast.Name("staticmethod", ast.Load())]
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
                if there not in modules:
                    modules[there] = _Module(sources[there])
                if free not in modules[there].classes:
                    raise Blocked(f"dependency:{free}")
                pending.append((there, free, attribute))
                if not methods and free != cls_name:
                    before.setdefault(cls_name, set()).add(free)
            elif free in module.runtime or free in local_runtime:
                runtime.add(free)
            elif free in foreign:
                raise Blocked(f"dependency:{foreign[free]}")
            elif free not in _BUILTINS:
                raise Blocked(f"dependency:{free}")
        kept[cls_name, member] = (position, node)
    ordered: list[str] = []

    def place(cls_name: str, trail: tuple[str, ...]) -> None:
        if cls_name in trail:
            raise Blocked(f"dependency:{cls_name}:cycle")
        for earlier in sorted(before.get(cls_name, ())):
            place(earlier, (*trail, cls_name))
        if cls_name not in ordered:
            ordered.append(cls_name)

    for cls_name in sorted(homes):
        place(cls_name, ())
    body: list[ast.stmt] = [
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


def _execute(runtime: bytes, job: dict) -> tuple[list[str], list[list[str]]]:
    """Run every input of one case in a single child. Return its limits and completed rows."""
    job = dict(
        job, builtins=sorted(_BUILTINS), denied=_DENIED.split(), cpu=int(TIMEOUT) + 2, memory=MEMORY
    )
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
    if any(type(row) is not list or not 1 <= len(row) <= 6 for row in rows):
        raise ValueError("malformed worker output")
    if not rows or rows[0][0] != "limits":
        return [], []
    return rows[0][1:], rows[1:]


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
    manifest = [["j2py_runtime.py", hashlib.sha256(runtime).hexdigest()]]
    sources: dict[str, str] = {}
    for class_name, java_digest in record.get("dependencies", []):
        if class_name in sources or not re.fullmatch(r"\w+", class_name):
            raise ValueError("invalid dependency manifest")
        generated = (root / "dependencies" / f"{class_name}.py").read_bytes()
        sources[class_name] = generated.decode("utf-8")
        manifest.append([f"{class_name}.java", java_digest])
        manifest.append([f"{class_name}.py", hashlib.sha256(generated).hexdigest()])
    dependencies = fingerprint("dependencies", sorted(manifest))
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
            ISOLATION,
            platform.python_implementation() + platform.python_version(),
            record["translation"],
        ],
    )
    signature_id = fingerprint("signature", signature)
    points = [list(expand(case, params, returns)) for case in record["cases"]]
    method, blocked = None, "syntax-error"
    try:
        method, helpers = slice_method(source.decode("utf-8"), python_owner, python_name, sources)
    except Blocked as exc:
        blocked = str(exc)
    except UnicodeDecodeError:
        pass
    attempts = []
    for case, inputs in zip(record["cases"], points, strict=True):
        reason = blocked
        rows: list[list[str]] = []
        limits: list[str] = []
        if method is not None:
            job = {
                "source": method,
                "runtime": helpers,
                "owner": python_owner,
                "name": python_name,
                "params": params,
                "returns": returns,
                "inputs": [[pair[1] for pair in point] for point in inputs],
            }
            try:
                limits, rows = _execute(runtime, job)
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
            elif row[0] == "refused":
                result.update(state="blocked", reason=row[1])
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
            case,
            attempt_id=uuid.uuid4().hex,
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
