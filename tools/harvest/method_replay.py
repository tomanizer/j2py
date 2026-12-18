"""Standalone pytest replay for the reviewed expandedCapacity fixture (ADR 0014).

Explicitly run pytest on replay.py in a trusted bundle. No discovery-time execution.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

SIGNATURE = "com.google.common.math.GuavaPrecedenceMath#expandedCapacity(I)I"
TIMEOUT = 10
_WORKER = """
import sys
sys.path.append(".")
from translated import GuavaPrecedenceMath
result = GuavaPrecedenceMath.expanded_capacity(int(sys.argv[1]))
if type(result) is not int:
    raise TypeError("expected an int")
print(result)
"""


def fingerprint(kind: str, value: object) -> str:
    encoded = json.dumps(
        ["j2py.method.v1", kind, value], ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _execute(source: bytes, runtime: bytes, argument: int) -> int:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "translated.py").write_bytes(source)
        (root / "j2py_runtime.py").write_bytes(runtime)
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", _WORKER, str(argument)],
            cwd=root,
            env={},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
            check=True,
        )
        return int(proc.stdout)


def replay(root: Path) -> list[dict]:
    """Recompute identities and execute both cases. Never trust a saved verdict."""
    record = json.loads((root / "cases.json").read_bytes())
    if record["schema"] != "j2py.method.v1" or record["signature"] != SIGNATURE:
        raise ValueError("unsupported replay contract")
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
            "exact-int-v1",
            fingerprint("exceptions", []),
            "literal-only",
            platform.python_implementation() + platform.python_version(),
            record["translation"],
        ],
    )
    cases = record["cases"]
    if len(cases) != 2 or [c["origin"][0] for c in cases] != ["literal", "synthetic"]:
        raise ValueError("both pilot cases are required")
    attempts = []
    for case in cases:
        argument = int(case["inputs"][0][1])
        expected = int(case["expected"][2])
        if (
            case["inputs"] != [["int", str(argument)]]
            or case["expected"] != ["return", "int", str(expected)]
            or any(not -(2**31) <= n < 2**31 for n in (argument, expected))
        ):
            raise ValueError("invalid int case")
        case_id = fingerprint(
            "case",
            [
                fingerprint("signature", SIGNATURE),
                fingerprint("inputs", case["inputs"]),
                fingerprint("outcome", case["expected"]),
            ],
        )
        attempt = dict(
            case,
            attempt_id=uuid.uuid4().hex,
            case_id=case_id,
            implementation=implementation,
            policy=policy,
            run_key=fingerprint("run", [case_id, implementation, policy]),
        )
        try:
            actual = _execute(source, runtime, argument)
        except subprocess.TimeoutExpired:
            attempt.update(state="blocked", reason="timeout")
        except (OSError, subprocess.CalledProcessError, ValueError) as exc:
            attempt.update(state="blocked", reason=type(exc).__name__)
        else:
            attempt.update(
                state="match" if actual == expected else "divergent",
                observed=["return", "int", str(actual)],
            )
        attempts.append(attempt)
    return attempts


def test_expanded_capacity_replay() -> None:
    attempts = replay(Path(__file__).parent)
    failures = [a for a in attempts if a["state"] != "match"]
    assert not failures, json.dumps(failures, indent=2)
