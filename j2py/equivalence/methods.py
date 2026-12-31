"""Verify static methods of one Java class against independent expected outcomes.

Execution is opt-in. Nothing here runs translated code until ``verify_method`` is called.
The contract is in docs/EQUIVALENCE_TESTING.md (ADR 0014, ADR 0029).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from j2py.config.loader import TranslationConfig
from j2py.equivalence import method_replay
from j2py.parse.java_ast import JavaNode, ParsedFile, parse_file
from j2py.state import sha256_file
from j2py.translate.classes.members import direct_nested_type_names
from j2py.translate.name_resolution import is_static_import, java_import_name
from j2py.translate.node_utils import first_child_by_type, type_parameter_names
from j2py.translate.rules.naming import (
    translate_class_name,
    translate_field_name,
    translate_method_name,
)

STATES = ("verified", "divergent", "blocked", "untested")
SUMMARY_SCHEMA = "j2py.verification.v1"
MAX_DIVERGENCES = 5
# Bounds the overlap checks for one method when two exports are compared.
MAX_COMPARISON_WORK = 500_000
INPUT_CHANGES = ("changed", "contradictory", "unreferenced", "added", "removed", "unchanged")
COMPARISON_STATUSES = (
    *("changed", "inconsistent", "missing", "added", "removed"),
    *("blocked", "untested", "unchanged"),
)
_NULL = ["null", None]

# Preserve Java identity even when two types share a replay representation
# (notably String and CharSequence). Only these exact JDK types are supported.
_JDK_NAMES = {name.rsplit("/", 1)[-1]: name.replace("/", ".") for name in method_replay._REFERENCES}
_JVM_TYPES = {
    **{name: code for code, name in method_replay._PRIMITIVES.items()},
    **{name.replace("/", "."): f"L{name};" for name in method_replay._REFERENCES},
}


def source_error(parsed: ParsedFile) -> str | None:
    """Refuse invalid sources before reading declarations or executing any method."""
    try:
        parsed.source.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid-utf8"
    return "java-parse-error" if parsed.has_errors else None


def _package_prefix(parsed: ParsedFile) -> str:
    package = first_child_by_type(parsed.root, "package_declaration")
    if package is not None:
        name = first_child_by_type(package, "identifier", "scoped_identifier")
        if name is not None:
            return ".".join(part.text for part in name.find_all("identifier")) + "."
    return ""


def package_types(sources: Iterable[ParsedFile]) -> frozenset[str]:
    """Keep only supplied top-level declarations that could hide a supported JDK name."""
    names = set()
    for parsed in sources:
        if not source_error(parsed):
            prefix = _package_prefix(parsed)
            for name in direct_nested_type_names(parsed.root):
                if name in _JDK_NAMES or name == "java":
                    names.add(prefix + name)
    return frozenset(names)


def _target_class_fqn(parsed: ParsedFile, *, target_class: str) -> str:
    if _target_class_node(parsed.root, target_class=target_class) is None:
        raise ValueError(f"Target class {target_class!r} not found in {parsed.path}")
    return _package_prefix(parsed) + target_class


def _is_static_method_declaration(method: JavaNode) -> bool:
    modifiers = first_child_by_type(method, "modifiers")
    return modifiers is not None and any(child.text == "static" for child in modifiers.children)


def _target_class_node(root: JavaNode, *, target_class: str) -> JavaNode | None:
    for class_node in root.children_by_type("class_declaration", "interface_declaration"):
        name_node = class_node.child_by_field("name") or first_child_by_type(
            class_node, "identifier", "type_identifier"
        )
        if name_node is not None and name_node.text == target_class:
            return class_node
    return None


def _declared_type(declaration: JavaNode) -> str:
    """Erase generics, retaining dimensions on both the type and the declarator."""
    node = declaration.child_by_field("type")
    spread = declaration.type == "spread_parameter"
    if spread:
        node = next(
            (
                c
                for c in declaration.named_children
                if c.type
                not in {"modifiers", "line_comment", "block_comment", "variable_declarator"}
            ),
            None,
        )
    dimensions = declaration.child_by_field("dimensions")
    rank = len(dimensions.children_by_type("[")) if dimensions else 0
    if node is not None and node.type == "array_type":
        axes = node.child_by_field("dimensions")
        rank += len(axes.children_by_type("[")) if axes else 0
        node = node.child_by_field("element")
    base = re.sub(r"<.*>", "", "".join(node.text.split())) if node else "unknown"
    # Varargs need spread calling conventions. Keep them visibly unsupported.
    return base + "[]" * rank + ("..." if spread else "")


def _declarations(
    fixture: ParsedFile, target_class: str, name: str | None = None
) -> Iterator[tuple[str, list[str], JavaNode]]:
    """Read direct members for both discovery and overload selection."""
    owner = _target_class_node(fixture.root, target_class=target_class)
    body = owner.child_by_field("body") if owner else None
    if body is None:
        return
    for method in body.children_by_type("method_declaration"):
        identifier = method.child_by_field("name")
        if identifier is None or (name is not None and identifier.text != name):
            continue
        params = method.child_by_field("parameters")
        types = [
            _declared_type(param)
            for param in (params.named_children if params else [])
            if param.type not in {"line_comment", "block_comment"}
        ]
        yield identifier.text, types, method


def _type_codes(
    fixture: ParsedFile,
    owner: JavaNode,
    method: JavaNode,
    types: list[str],
    known_types: frozenset[str],
) -> list[str]:
    """Resolve only supported Java names. Never infer a JDK type from a suffix."""
    body = owner.child_by_field("body")
    declared = direct_nested_type_names(fixture.root)
    if body:
        declared.update(direct_nested_type_names(body))
    declared.update(type_parameter_names(owner))
    declared.update(type_parameter_names(method))
    imports: set[str] = set()
    packages = {"java.lang"}
    for node in fixture.root.children_by_type("import_declaration"):
        # Keep the Java name even when the import contains spaces or comments.
        name = ".".join(part.text for part in node.find_all("identifier"))
        if first_child_by_type(node, "asterisk"):
            packages.add(name)
        elif is_static_import(node) or _JDK_NAMES.get(name.rpartition(".")[2]) != name:
            declared.add(name.rpartition(".")[2])
        else:
            imports.add(name)

    prefix = _package_prefix(fixture)
    unknown_packages = not packages.issubset({"java.lang", "java.util"})
    # An inherited member type can take precedence over even a single-type import.
    inherits = first_child_by_type(owner, "superclass", "super_interfaces", "extends_interfaces")
    codes = []
    for text in types:
        base, dimensions = text.replace("[]", ""), text.count("[]")
        qualified = _JDK_NAMES.get(base, base)
        code = _JVM_TYPES.get(qualified)
        head = base.partition(".")[0]
        if code is not None and (
            head in declared or (qualified not in imports and prefix + head in known_types)
        ):
            raise method_replay.Blocked(f"shadowed-type:{base}")
        if code is None or dimensions > 1 or (dimensions and code.startswith("Ljava/util/")):
            raise method_replay.Blocked(f"unsupported-type:{text}")
        unresolved_import = qualified not in imports and (
            unknown_packages or qualified.rpartition(".")[0] not in packages
        )
        if base != qualified and (inherits is not None or unresolved_import):
            raise method_replay.Blocked(f"unresolved-type:{base}")
        codes.append("[" * dimensions + code)
    return codes


def method_signature(
    fixture: ParsedFile,
    *,
    target_class: str,
    selector: str,
    known_types: frozenset[str] = frozenset(),
) -> str:
    """Resolve the erased JVM signature of one static method.

    The selector is a method name, or a name with Java parameter types such as
    ``toBoolean(String,String,String)`` to choose one overload.
    """
    blocked = method_replay.Blocked
    chosen = re.fullmatch(r"(\w+)(?:[(](.*)[)])?", "".join(selector.split()))
    if not chosen:
        raise ValueError(f"invalid method selector {selector!r}")
    method_name = chosen.group(1)
    wanted = None if chosen.group(2) is None else [t for t in chosen.group(2).split(",") if t]
    methods = [
        (method, types)
        for _, types, method in _declarations(fixture, target_class, method_name)
        if wanted is None or wanted == types
    ]
    if not methods:
        raise ValueError(f"method {selector!r} not found in {target_class}")
    if len(methods) > 1:
        raise blocked("ambiguous-overload")
    method, types = methods[0]
    if not _is_static_method_declaration(method):
        raise blocked("not-static")
    cls = _target_class_node(fixture.root, target_class=target_class)
    assert cls is not None  # _declarations found a direct member
    codes = _type_codes(fixture, cls, method, [_declared_type(method), *types], known_types)
    owner = _target_class_fqn(fixture, target_class=target_class)
    return f"{owner}#{method_name}({''.join(codes[1:])}){codes[0]}"


def static_methods(fixture: ParsedFile, *, target_class: str) -> list[str]:
    """Return one selector such as ``pad(String,int)`` per static method, in source order."""
    return [
        f"{name}({','.join(types)})"
        for name, types, method in _declarations(fixture, target_class)
        if _is_static_method_declaration(method)
    ]


def _declares_signature(
    fixture: ParsedFile, target_class: str, signature: str, known_types: frozenset[str]
) -> bool:
    """Recheck an externally supplied or previously stored descriptor against the source."""
    method = signature.partition("#")[2].partition("(")[0]
    for name, types, _ in _declarations(fixture, target_class, method):
        selector = f"{name}({','.join(types)})"
        try:
            actual = method_signature(
                fixture, target_class=target_class, selector=selector, known_types=known_types
            )
        except method_replay.Blocked:
            continue
        if actual == signature:
            return True
    return False


def _read_reviewed(path: Path, *, java_digest: str) -> tuple[str, list[dict[str, Any]]]:
    """Read and validate reviewed cases before starting any reference or worker."""
    try:
        reviewed = json.loads(path.read_bytes())
        if not isinstance(reviewed, dict) or not isinstance(reviewed.get("signature"), str):
            raise ValueError("expected a reviewed method signature")
        signature = reviewed["signature"]
        _, params, returns = method_replay.parse_signature(signature)
        if reviewed.get("java_sha256") != java_digest:
            raise ValueError("review the changed Java source before execution")
        cases = reviewed.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError("expected nonempty reviewed cases")
        for case in cases:
            if (
                not isinstance(case, dict)
                or set(case)
                not in ({"origin", "inputs", "expected"}, {"origin", "domain", "expected"})
                or not isinstance(case["origin"], list)
                or case["origin"][:1] != ["synthetic"]
                or not all(isinstance(item, str) for item in case["origin"])
            ):
                raise ValueError("expected synthetic cases with origin, inputs and expected")
            next(method_replay.expand(case, params, returns))
    except (ValueError, OverflowError, RecursionError) as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    return signature, cases


def reviewed_cases(path: Path, *, signature: str, java_digest: str) -> list[dict[str, Any]]:
    """Check the source and signature again when running a preflighted method."""
    declared, cases = _read_reviewed(path, java_digest=java_digest)
    if declared != signature:
        raise ValueError(f"{path.name} is not for {signature}")
    return cases


def _qualified_references(
    parsed: ParsedFile, owners: set[str], cfg: TranslationConfig
) -> dict[str, list[str]]:
    """Keep original Java owners for each emitted method or field in the slice."""
    imports: dict[str, str] = {}
    for node in parsed.root.children_by_type("import_declaration"):
        if first_child_by_type(node, "asterisk"):
            continue
        name = java_import_name(node)
        prefix, _, simple = name.rpartition(".")
        imports[simple] = prefix if is_static_import(node) else name

    references: dict[str, set[str]] = {}
    for cls in parsed.root.children_by_type("class_declaration", "interface_declaration"):
        body, owner = cls.child_by_field("body"), cls.child_by_field("name")
        if body is None or owner is None:
            continue
        for member in body.named_children:
            method = member.type == "method_declaration"
            parts = [member] if method else member.children_by_type("variable_declarator")
            for part in parts:
                name_node = part.child_by_field("name")
                if name_node is None:
                    continue
                name = (
                    translate_method_name(name_node.text, snake_case=cfg.snake_case_methods)
                    if method
                    else translate_field_name(name_node.text, snake_case=cfg.snake_case_fields)
                )
                key = f"{translate_class_name(owner.text)}.{name}"
                for use in part.find_all("method_invocation", "field_access"):
                    receiver = use.child_by_field("object")
                    if receiver is not None:
                        raw = "".join(receiver.text.split())
                        java = imports.get(raw, raw)
                    else:
                        called = use.child_by_field("name")
                        java = imports.get(called.text, "") if called else ""
                    if "." in java and java.rpartition(".")[2] in owners:
                        references.setdefault(key, set()).add(java)
    return {key: sorted(names) for key, names in references.items()}


def _dependencies_by_name(paths: list[Path], target_class: str) -> dict[str, Path]:
    """An export and its freshness check must agree on one file per helper."""
    helpers: dict[str, Path] = {}
    for path in paths:
        if path.stem == target_class or path.stem in helpers:
            raise ValueError(f"duplicate dependency {path.stem}")
        helpers[path.stem] = path
    return helpers


def verify_method(
    *,
    signature: str,
    fixture_path: Path,
    cfg: TranslationConfig,
    destination: Path,
    cases: list[dict[str, Any]] | None = None,
    reviewed: Path | None = None,
    dependencies: list[Path] | None = None,
    generate: bool = False,
    jvm: dict[str, str | None] | None = None,
    translations: dict[tuple[Path, str], str] | None = None,
    input_states: dict[str, str] | None = None,
    source_pin: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compare one isolated method with independent expected outcomes and export a bundle.

    Returns the attempts and the exported record. ``translations`` caches rule-only
    translations between calls for the same files. Pass a fresh ``input_states``
    mapping to collect per-input verdicts without expanding the on-disk format.
    """
    from j2py import __version__
    from j2py.pipeline import _config_fingerprint, translate_file
    from j2py.translate.runtime import runtime_module_source

    def translated(path: Path) -> str:
        cache = translations if translations is not None else {}
        key = (path, source_digests[path])
        if key not in cache:
            cache[key] = translate_file(path, cfg=cfg, use_llm=False, validate=False).python_source
        return cache[key]

    _, params, returns = method_replay.parse_signature(signature)
    target_class = signature.partition("#")[0].rpartition(".")[2]
    python_name = translate_method_name(
        signature.partition("#")[2].partition("(")[0], snake_case=cfg.snake_case_methods
    )
    java_digest = sha256_file(fixture_path)
    if source_pin is not None and source_pin != java_digest:
        raise ValueError("review the changed Java source before execution")
    fixture = parse_file(fixture_path)
    if problem := source_error(fixture):
        raise ValueError(problem)
    source_digests = {fixture_path: java_digest}
    cases = list(cases or [])
    if reviewed is not None:
        cases += reviewed_cases(reviewed, signature=signature, java_digest=java_digest)
    summary = None
    if generate:
        generated, summary = method_replay.boundaries(signature)
        cases += generated
    if not cases:
        raise ValueError(f"no literal, reviewed or generated case for {signature}")
    dependencies = dependencies or []
    manifest = []
    owners = {target_class, *_dependencies_by_name(dependencies, target_class)}
    references = _qualified_references(fixture, owners, cfg) if dependencies else {}
    known_types: set[str] = set()
    for path in dependencies:
        source_digests[path] = sha256_file(path)
        parsed = parse_file(path)
        if problem := source_error(parsed):
            raise ValueError(f"dependency:{path.stem}:{problem}")
        known_types.update(package_types([parsed]))
        references.update(_qualified_references(parsed, owners, cfg))
        qualified = _target_class_fqn(parsed, target_class=path.stem)
        manifest.append([qualified, source_digests[path]])
    if not _declares_signature(fixture, target_class, signature, frozenset(known_types)):
        raise ValueError(f"signature does not match a supported declaration: {signature}")
    reference: dict[str, Any] | None = None
    unknown = [case for case in cases if case["expected"] == method_replay.UNKNOWN]
    if jvm is not None and unknown:
        from j2py.equivalence import method_reference

        try:
            reference, outcomes = method_reference.capture(
                signature,
                [fixture_path, *dependencies],
                [case["inputs"] for case in unknown],
                **jvm,
            )
        except method_reference.Unavailable as exc:
            # A missing JDK leaves the cases blocked. It is not a failure of the method.
            reference = {"kind": "jvm", "unavailable": str(exc)}
            outcomes = [["blocked", str(exc)]] * len(unknown)
        for case, outcome in zip(unknown, outcomes, strict=True):
            if outcome[0] == "blocked":
                case["reference"] = outcome
            else:
                case["expected"], case["reference"] = outcome, ["jvm"]
    for case in cases:
        next(method_replay.expand(case, params, returns))
    files = {"translated.py": translated(fixture_path)}
    for path in dependencies:
        files[f"dependencies/{path.stem}.py"] = translated(path)
    for path, captured in source_digests.items():
        if sha256_file(path) != captured:
            raise ValueError(f"java-changed-during-verification:{path.name}")
    record: dict[str, Any] = {
        "schema": method_replay.SCHEMA,
        "signature": signature,
        "python": [translate_class_name(target_class), python_name],
        "java_sha256": java_digest,
        "dependencies": manifest,
        "exceptions": sorted(
            [java, python] for java, python in cfg.effective_exception_map().items()
        ),
        "translation": method_replay.fingerprint(
            "translation", [__version__, _config_fingerprint(cfg), "rule-only", "no-validation"]
        ),
        "cases": cases,
    }
    if references:
        record["java_references"] = references
    if summary:
        record["generated"] = summary
    if reference:
        record["reference"] = reference
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "dependencies").mkdir()
    for name, text in {
        **files,
        "j2py_runtime.py": runtime_module_source(),
        "cases.json": json.dumps(record, indent=2),
    }.items():
        (destination / name).write_bytes(text.encode("utf-8"))
    (destination / "replay.py").write_bytes(Path(method_replay.__file__).read_bytes())
    attempts = method_replay.replay(destination, input_states=input_states)
    (destination / "attempts.json").write_text(json.dumps(attempts, indent=2), encoding="utf-8")
    return attempts, record


def method_state(
    input_states: dict[str, str], *, unresolved: bool = False
) -> tuple[str, dict[str, int]]:
    """Summarise distinct input IDs of one method independently of the number of attempts."""
    counts = dict(Counter(input_states.values()))
    if counts.get("divergent"):
        return "divergent", counts
    if counts.get("blocked") or unresolved:
        return "blocked", counts
    if counts.get("match"):
        return "verified", counts
    return "untested", counts


def _matches_case(attempt: dict[str, Any], case: dict[str, Any], signature_id: str) -> bool:
    """Check the retained typed data and its IDs without rerunning a method."""
    if not isinstance(attempt, dict) or not isinstance(case, dict):
        return False
    if any(
        attempt.get(k) != case.get(k)
        for k in ("origin", "inputs", "domain", "expected", "reference")
    ):
        return False
    expected_id = method_replay.fingerprint("outcome", case["expected"])
    if attempt.get("signature_id") != signature_id or attempt.get("expected_id") != expected_id:
        return False
    examples = attempt.get("counterexamples", [])
    if not isinstance(examples, list) or ("counterexamples" in attempt) != ("domain" in attempt):
        return False
    if "domain" in attempt:
        counts = attempt.get("states")
        if (
            not isinstance(counts, dict)
            or not counts.keys() <= set(_INPUT_STATES)
            or type(attempt.get("count")) is not int
            or any(type(n) is not int or n <= 0 for n in counts.values())
            or sum(counts.values()) != attempt["count"]
        ):
            return False
    for row in [attempt, *examples]:
        if not isinstance(row, dict):
            return False
        if "inputs" in row:
            ids = method_replay.point_ids(signature_id, row["inputs"], expected_id)
            if any(row.get(k) != v for k, v in ids.items()):
                return False
        case_id = row.get("case_id") if "inputs" in row else row.get("cases_id")
        if not case_id or row.get("run_key") != method_replay.fingerprint(
            "run", [case_id, attempt.get("implementation"), attempt.get("policy")]
        ):
            return False
        outcome = row.get("python_outcome")
        if "observed" in row and row["observed"] != outcome:
            return False
        if "python_exception" in row and outcome != ["throw", row["python_exception"]]:
            return False
        if "python_result" in row and outcome != ["value", row["python_result"]]:
            return False
        if "inputs" in row and row.get("state") in ("match", "divergent") and outcome is None:
            return False
        observed_id = method_replay.fingerprint("outcome", outcome) if outcome is not None else None
        if row.get("observed_id") != observed_id:
            return False
    return True


def check_evidence(
    bundle: Path,
    *,
    target_class: str,
    fixture_path: Path,
    cfg: TranslationConfig,
    dependencies: list[Path] | None = None,
    classpath: str | None = None,
    sourcepath: str | None = None,
    translations: dict[tuple[Path, str], str] | None = None,
) -> dict[str, Any]:
    """Report whether a verification bundle still describes the current Java and Python.

    ``translations`` caches rule-only translations between calls for the same files.
    """
    from j2py import __version__
    from j2py.pipeline import _config_fingerprint, translate_file
    from j2py.translate.runtime import runtime_module_source

    record = json.loads((bundle / "cases.json").read_bytes())
    if record.get("schema") != method_replay.SCHEMA or record["python"][0] != translate_class_name(
        target_class
    ):
        raise ValueError(f"{bundle} is not a verification bundle for {target_class}")

    def translated(path: Path) -> bytes:
        cache = translations if translations is not None else {}
        key = (path, sha256_file(path))
        if key not in cache:
            cache[key] = translate_file(path, cfg=cfg, use_llm=False, validate=False).python_source
        return cache[key].encode("utf-8")

    def matches(path: Path, data: bytes) -> bool:
        return path.is_file() and path.read_bytes() == data

    reasons = []
    if sha256_file(fixture_path) != record["java_sha256"]:
        reasons.append("java-changed")
    elif not _declares_signature(
        parse_file(fixture_path),
        target_class,
        record["signature"],
        package_types(parse_file(p) for p in dependencies or [] if p.is_file()),
    ):
        reasons.append("signature-changed")
    source = translated(fixture_path)
    if not matches(bundle / "translated.py", source):
        reasons.append("python-changed")
    current = _dependencies_by_name(dependencies or [], target_class)
    recorded = {
        qualified.rpartition(".")[2]: checksum
        for qualified, checksum in record.get("dependencies", [])
    }
    helpers: dict[str, bytes] = {}
    for name, java_digest in recorded.items():
        if name not in current or not current[name].is_file():
            reasons.append(f"dependency-missing:{name}")
            continue
        if sha256_file(current[name]) == java_digest:
            helpers[name] = translated(current[name])
            if matches(bundle / "dependencies" / f"{name}.py", helpers[name]):
                continue
        reasons.append(f"dependency-changed:{name}")
    reasons += [f"dependency-added:{name}" for name in sorted(set(current) - set(recorded))]
    runtime = runtime_module_source().encode("utf-8")
    if not matches(bundle / "j2py_runtime.py", runtime):
        reasons.append("runtime-changed")
    translation = method_replay.fingerprint(
        "translation", [__version__, _config_fingerprint(cfg), "rule-only", "no-validation"]
    )
    if translation != record["translation"]:
        reasons.append("translation-changed")

    if not matches(bundle / "replay.py", Path(method_replay.__file__).read_bytes()):
        reasons.append("replay-changed")
    reference = record.get("reference")
    if reference is not None and not isinstance(reference, dict):
        raise ValueError("invalid reference record")
    if reference and reference.get("unavailable"):
        reasons.append("reference-unavailable")
    elif reference:
        from j2py.equivalence import method_reference

        if any(reference.get(k) != v for k, v in method_reference.driver_identity().items()):
            reasons.append("jvm-driver-changed")
        for kind, value in (("classpath", classpath), ("sourcepath", sourcepath)):
            try:
                _, identities = method_reference.search_path(kind, value)
            except method_reference.Unavailable as exc:
                reasons.append(str(exc))
            else:
                if identities != reference.get(kind):
                    reasons.append(f"jvm-{kind}-changed" if identities else f"jvm-{kind}-missing")
    elif classpath is not None or sourcepath is not None:
        reasons.append("reference-missing")

    # The captured policy includes the original Java tool versions. Never probe the
    # local JDK, import replay.py, or execute Python project code to check freshness.
    attempts_file = bundle / "attempts.json"
    try:
        attempts = json.loads(attempts_file.read_bytes()) if attempts_file.is_file() else []
    except ValueError:
        attempts = []
    signature_id = method_replay.fingerprint("signature", record["signature"])
    if (
        not isinstance(attempts, list)
        or not attempts
        or len(attempts) != len(record["cases"])
        or any(
            not _matches_case(attempt, case, signature_id)
            for attempt, case in zip(attempts, record["cases"], strict=True)
        )
    ):
        reasons.append("attempts-changed")
    elif record.get("exceptions") != sorted(
        [k, v] for k, v in cfg.effective_exception_map().items()
    ):
        reasons.append("policy-changed")
    elif translation == record["translation"]:
        policy = method_replay.policy_id(record)
        if any(attempt.get("policy") != policy for attempt in attempts):
            reasons.append("policy-changed")
    if not reasons:
        implementation = method_replay.implementation_id(record, source, runtime, helpers)
        if any(
            row.get("implementation") != implementation or row.get("attempt_digest") != digest
            for row, digest in method_replay.attempt_digests(record, attempts)
        ):
            reasons.append("attempts-changed")
    return {
        "signature": record["signature"],
        "cases": len(record["cases"]),
        # Stale evidence says nothing about the current code, so its cases are untested.
        "state": "stale" if reasons else "current",
        "reasons": reasons,
    }


def show(value: Any) -> str:
    """Render a typed value or outcome for a person. The typed form stays the record."""
    if not isinstance(value, list) or not value:
        return json.dumps(value)
    tag, payload = str(value[0]), value[1] if len(value) > 1 else None
    if tag == "return":
        return show(value[1:])
    if tag == "value":
        # A Python result that the Java return type cannot hold, in its width-free form.
        return "null" if payload is None else show(payload)
    if tag in ("integer", "boolean"):
        return str(payload)
    if tag == "string":
        return show(["String", payload])
    if tag == "throw":
        return f"throws {payload}"
    if tag in ("unknown", "null"):
        return tag
    if tag in ("char", "String") and isinstance(payload, str):
        units = [int(payload[i : i + 4], 16) for i in range(0, len(payload), 4)]
        text = "".join(
            chr(u) if 0x20 <= u < 0x7F and chr(u) not in "\\\"'" else f"\\u{u:04x}" for u in units
        )
        return f"'{text}'" if tag == "char" else f'"{text}"'
    if tag.endswith("[]") and isinstance(payload, list):
        base = method_replay._UNBOXED.get(tag[:-2], tag[:-2])
        return "[" + ", ".join("null" if e is None else show([base, e]) for e in payload) + "]"
    if tag == "map" and isinstance(payload, list):
        return "{" + ", ".join(f"{show(k or _NULL)}={show(v or _NULL)}" for k, v in payload) + "}"
    if tag in ("list", "set") and isinstance(payload, list):
        return tag + "[" + ", ".join("null" if e is None else show(e) for e in payload) + "]"
    return str(payload)


class _Divergence(NamedTuple):
    group: str
    outcomes: tuple[str, str]
    size: int
    order: tuple[str, str, str, str]
    example: dict[str, Any]


def _outcome_kind(outcome: list[Any]) -> str:
    """Group observations without inferring the method's purpose from its return type."""
    if outcome[0] == "throw":
        return str(outcome[1])
    if outcome[0] == "return":
        tag, payload = outcome[1:]
    elif outcome[0] == "value":
        # A result outside the declared Java width still has an observable sign.
        tag, payload = outcome[1] or _NULL
    else:
        return str(outcome[0])
    if tag in method_replay._BITS or tag == "integer":
        return "-" if payload.startswith("-") else "0" if payload == "0" else "+"
    return str(payload if tag == "boolean" else tag)


def _divergences(attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Choose distinct retained inputs, covering different outcomes before repeats."""
    candidates = []
    for attempt in attempts:
        for result in attempt.get("counterexamples", [attempt]):
            if result["state"] != "divergent":
                continue
            if "python_outcome" in result:
                observed = result["python_outcome"]
            elif "observed" in result:
                observed = result["observed"]
            elif "python_exception" in result:
                observed = ["throw", result["python_exception"]]
            else:
                observed = ["value", result.get("python_result")]
            example = {
                "input_id": result["input_id"],
                "case_id": result["case_id"],
                "inputs": result["inputs"],
                "expected": attempt["expected"],
                "observed": observed,
                "reason": result.get("reason", "value-mismatch"),
                "origin": attempt["origin"][0],
            }
            left, right = _outcome_kind(attempt["expected"]), _outcome_kind(observed)
            group = "opposite-signs" if {left, right} == {"-", "+"} else example["reason"]
            size = sum(
                abs(int(value)) if tag in method_replay._BITS else len(value or [])
                for tag, value in result["inputs"]
            )
            order = (
                result["input_id"],
                result["case_id"],
                example["origin"],
                json.dumps(observed, sort_keys=True),
            )
            candidates.append(_Divergence(group, (left, right), size, order, example))

    # At most five passes. The stable tie-breaker excludes random attempt IDs.
    found: list[dict[str, Any]] = []
    groups: set[str] = set()
    outcomes: set[tuple[str, str]] = set()
    while candidates and len(found) < MAX_DIVERGENCES:
        # A repeated input can have conflicting expectations. Reserve it for a
        # different outcome when another input can show the same failure.
        alternatives: dict[str, set[tuple[str, str]]] = {}
        for candidate in candidates:
            if candidate.outcomes not in outcomes:
                key = candidate.example["input_id"]
                alternatives.setdefault(key, set()).add(candidate.outcomes)
        # Avoid using the sole witness of one outcome to show a different
        # one. Count inputs, so repeated origins do not inflate availability.
        frequency = Counter(outcome for choices in alternatives.values() for outcome in choices)
        unique = {
            key: sum(frequency[outcome] == 1 for outcome in choices)
            for key, choices in alternatives.items()
        }
        selected = min(
            candidates,
            key=lambda c: (
                c.group in groups,
                c.outcomes in outcomes,
                c.group != "opposite-signs",
                unique.get(c.example["input_id"], 0) - int(frequency[c.outcomes] == 1),
                len(alternatives.get(c.example["input_id"], ())),
                c.size,
                c.order,
            ),
        )
        found.append(selected.example)
        groups.add(selected.group)
        outcomes.add(selected.outcomes)
        input_id = selected.example["input_id"]
        candidates = [c for c in candidates if c.example["input_id"] != input_id]
    return found


def _unsaved_divergences(attempt: dict[str, Any]) -> int:
    """Count domain discrepancies without an individual observation on disk."""
    if "domain" not in attempt:
        return 0
    saved = sum(1 for r in attempt["counterexamples"] if r["state"] == "divergent")
    total: int = attempt["states"].get("divergent", 0)
    if type(total) is not int or not saved <= total <= attempt["count"]:
        raise ValueError("invalid-domain-count")
    return total - saved


def _report_divergences(row: dict[str, Any], attempts: list[dict[str, Any]]) -> None:
    """Use the pre-compression distinct count, including overlapping domains."""
    if row["state"] != "divergent":
        return
    examples = _divergences(attempts)
    row["divergences"] = examples
    row["divergence_summary"] = {
        "omitted": row["inputs"]["divergent"] - len(examples),
        "compressed_domains": any(_unsaved_divergences(a) for a in attempts),
        "attempts": f"{row['bundle']}/attempts.json",
        "replay": f"{row['bundle']}/replay.py",
    }


def show_divergence_summary(row: dict[str, Any]) -> str:
    """Describe the sample and any limits on inspecting individual observations."""
    sample = row["divergence_summary"]
    total = row["inputs"]["divergent"]
    inputs = "input" if total == 1 else "inputs"
    text = (
        f"Showing {len(row['divergences'])} of {total} divergent {inputs} "
        f"({sample['omitted']} omitted)."
    )
    if sample["compressed_domains"]:
        text += (
            f" Compressed domains retain counts and at most {method_replay.COUNTEREXAMPLES}"
            " examples each. Some individual outcomes were not saved."
        )
    return text


def verify_files(
    java_files: list[Path],
    *,
    cfg: TranslationConfig,
    export: Path | None = None,
    dependencies: list[Path] | None = None,
    cases_dir: Path | None = None,
    reserved: frozenset[Path] = frozenset(),
    jvm: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Summarise every static method of the given Java files by verification state.

    Without ``export`` nothing is translated or run and each supported method is
    ``untested``. With it, each method runs on boundary inputs and any reviewed cases,
    and gets a pytest bundle under ``export``.
    """
    owners = Counter(path.stem for path in java_files)
    # Scan names before selecting any method. A later file can shadow a JDK name
    # and need not be named after its package-private declaration.
    sources = [*java_files, *(dependencies or [])]
    known_types = package_types(map(parse_file, sources)) if len(sources) > 1 else frozenset()
    file_errors = []
    rows: list[dict[str, Any]] = []
    translations: dict[tuple[Path, str], str] = {}
    jobs: list[tuple[dict[str, Any], str, Path | None]] = []
    reviewed: dict[Path, str] = {}
    matched: set[Path] = set()
    destinations: set[Path] = set()
    source_pins: dict[Path, str] = {}
    for path in java_files:
        if export is not None:
            source_pins[path] = sha256_file(path)
        parsed = parse_file(path)
        if problem := source_error(parsed):
            file_errors.append({"file": str(path), "state": "blocked", "reason": problem})
            continue
        target_class = path.stem
        selectors = static_methods(parsed, target_class=target_class)
        owner = (
            _target_class_fqn(parsed, target_class=target_class)
            if selectors and owners[target_class] > 1
            else target_class
        )
        names = [selector.partition("(")[0] for selector in selectors]
        for selector, name in zip(selectors, names, strict=True):
            row: dict[str, Any] = {
                "file": str(path),
                "method": f"{owner}.{selector}",
                "signature": None,
                "state": "blocked",
                "reason": None,
                "inputs": {},
                "bundle": None,
                "sampled": False,
                "divergences": [],
            }
            rows.append(row)
            try:
                signature = method_signature(
                    parsed, target_class=target_class, selector=selector, known_types=known_types
                )
            except (method_replay.Blocked, ValueError) as exc:
                row["reason"] = str(exc)
                continue
            row["signature"] = signature
            if export is None:
                row.update(state="untested", reason="not-executed")
                continue
            label = f"{owner}.{name}"
            selected = None
            if cases_dir is not None:
                candidate = cases_dir / f"{label}.json"
                if any(output.is_relative_to(candidate.resolve()) for output in reserved):
                    raise ValueError(f"Output conflicts with reviewed cases: {candidate}")
                if candidate.exists() or candidate.is_symlink():
                    if not candidate.is_file():
                        raise ValueError(f"Expected a reviewed case file: {candidate}")
                    if candidate not in reviewed:
                        reviewed[candidate], _ = _read_reviewed(
                            candidate, java_digest=source_pins[path]
                        )
                    if reviewed[candidate] == signature:
                        matched.add(candidate)
                        selected = candidate
            if names.count(name) > 1:
                label += "." + method_replay.fingerprint("signature", signature)[:8]
            destination = (export / label).resolve()
            if destination in destinations or any(
                output.is_relative_to(destination) or destination.is_relative_to(output)
                for output in reserved
            ):
                raise ValueError(f"Output conflicts with verification bundle: {destination}")
            destinations.add(destination)
            jobs.append((row, label, selected))

    # Validate the complete request before creating bundles or starting a worker.
    for candidate in reviewed:
        if candidate not in matched:
            raise ValueError(f"{candidate.name}: signature does not match a selected method")
    if export is not None:
        export.mkdir(parents=True, exist_ok=True)
    for row, label, selected in jobs:
        assert export is not None
        path = Path(row["file"])
        input_states: dict[str, str] = {}
        try:
            attempts, record = verify_method(
                signature=row["signature"],
                fixture_path=path,
                cfg=cfg,
                destination=export / label,
                reviewed=selected,
                dependencies=[d for d in dependencies or [] if d.stem != path.stem],
                generate=True,
                jvm=jvm,
                translations=translations,
                input_states=input_states,
                source_pin=source_pins[path],
            )
        except ValueError as exc:
            row["reason"] = str(exc)
            continue
        state, counts = method_state(
            input_states, unresolved=any(a.get("unresolved") for a in attempts)
        )
        blocked = [
            result.get("reason")
            for attempt in attempts
            for result in attempt.get("counterexamples", [attempt])
            if result["state"] == "blocked"
        ]
        if not blocked and attempts:
            blocked = attempts[0].get("unresolved", [])
        row.update(
            state=state,
            reason=blocked[0] if state == "blocked" and blocked else None,
            inputs=counts,
            bundle=label,
            sampled=record.get("generated", {}).get("sampled") == "true",
        )
        _report_divergences(row, attempts)
        if state == "untested":
            row["reason"] = "no-reference"
    totals = {state: sum(row["state"] == state for row in rows) for state in STATES}
    return {
        "schema": SUMMARY_SCHEMA,
        "executed": export is not None,
        "reference": "jvm" if jvm is not None else None,
        "totals": totals,
        "methods": rows,
        "file_errors": file_errors,
    }


Region = tuple[Any, ...]
_INPUT_STATES = ("untested", "match", "blocked", "divergent")


def _evidence_file(path: Path) -> Path:
    """Check each directory as we descend from the supplied export root."""
    if (
        path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
    ):
        raise ValueError(f"unsafe-or-missing-file:{path.name}")
    return path


def _valid_bundle_name(row: dict[str, Any], overloaded: bool) -> bool:
    """Check the display selector and expected export label before using either as a path."""
    signature = row["signature"]
    match = method_replay._SIGNATURE.fullmatch(signature) if signature else None
    if not match:
        return False
    owner, method, params, _ = match.groups()
    selector, _, arguments = row["method"].partition("(")
    shown, _, name = selector.rpartition(".")
    simple = owner.rpartition(".")[2]
    if (
        shown not in (owner, simple)
        or name != method
        or Path(row["file"].replace("\\", "/")).stem != simple
        or not arguments.endswith(")")
    ):
        return False
    codes = []
    for declared in arguments[:-1].split(",") if arguments != ")" else []:
        base = declared.removesuffix("[]")
        code = _JVM_TYPES.get(_JDK_NAMES.get(base, base))
        if code is None:
            return False
        codes.append(("[" if declared != base else "") + code)
    if overloaded:
        selector += "." + method_replay.fingerprint("signature", signature)[:8]
    return bool("".join(codes) == params and selector == row["bundle"])


def _read_summary(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Read the method rows of an export. Later checks decide whether to believe them."""
    path = root / "verification.json"
    try:
        summary = json.loads(_evidence_file(path).read_bytes())
        if (
            summary["schema"] != SUMMARY_SCHEMA
            or summary["executed"] is not True
            or summary["reference"] not in (None, "jvm")
            or not isinstance(summary["methods"], list)
            or not isinstance(summary["file_errors"], list)
        ):
            raise ValueError("unsupported schema")
        errors = []
        for error in summary["file_errors"]:
            if (
                error["state"] != "blocked"
                or not isinstance(error["file"], str)
                or not isinstance(error["reason"], str)
            ):
                raise ValueError("invalid file error")
            errors.append({key: error[key] for key in ("file", "state", "reason")})
        rows = []
        for item in summary["methods"]:
            row = {
                key: item[key]
                for key in ("file", "method", "signature", "state", "reason", "inputs")
                + ("bundle", "sampled")
            }
            if (
                not all(isinstance(row[key], str) for key in ("file", "method"))
                or not all(isinstance(row[k], str | None) for k in ("signature", "reason"))
                or not isinstance(row["bundle"], str | None)
                or row["state"] not in STATES
                or not isinstance(row["sampled"], bool)
                or any(
                    key not in _INPUT_STATES or type(count) is not int or count < 0
                    for key, count in row["inputs"].items()
                )
            ):
                raise ValueError("unsupported method row")
            if row["signature"] is not None:
                method_replay.parse_signature(row["signature"])
            rows.append(row | {"divergences": []})
        if summary["totals"] != {
            state: sum(row["state"] == state for row in rows) for state in STATES
        } or any(type(count) is not int for count in summary["totals"].values()):
            raise ValueError("invalid method totals")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError(f"No readable verification.json from j2py verify in {root}") from exc
    return rows, errors


def _check_observation(outcome: Any, returns: str) -> None:
    """Check a retained result before using it to group and display discrepancies."""
    match outcome:
        # Distinct Python keys can have the same UTF-16 encoding. Only Java
        # inputs and expectations need distinct keys after encoding.
        case ["return", "set", list(members)] if returns == "Set":
            for member in members:
                method_replay._element(member)
        case ["return", "map", list(entries)] if returns == "Map":
            for key, value in entries:
                method_replay._element(key)
                method_replay._element(value)
        case ["return", _, _]:
            method_replay.neutral(returns, outcome[1:])
        case ["throw", str()] | ["value", None]:
            return
        case ["value", ["integer", str(number)]] if method_replay._DECIMAL.fullmatch(number):
            return  # A Python integer can fall outside the declared Java width.
        case ["value", ["boolean", "true" | "false"]]:
            return
        case ["value", ["string", str(text)]] if method_replay._UNITS.fullmatch(text):
            return
        case ["value", ["list" | "set", list(items)]]:
            for item in items:
                _check_observation(["value", item], returns)
        case ["value", ["map", list(pairs)]]:
            for pair in pairs:
                key, value = pair
                _check_observation(["value", key], returns)
                _check_observation(["value", value], returns)
        case _:
            raise ValueError("invalid-observation")


def _read_bundle(
    root: Path, row: dict[str, Any], *, overloaded: bool
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check a bundle against its own files, whatever the current source or runner is.

    A historical bundle can be coherent and stale at once. ``check_evidence`` covers
    freshness. Raise ValueError with a reason when the bundle contradicts itself.
    """
    if not _valid_bundle_name(row, overloaded):
        raise ValueError("unsafe-or-missing-bundle")
    bundle = root / row["bundle"]
    _evidence_file(bundle / "replay.py")

    def read(name: str) -> bytes:
        return _evidence_file(bundle / name).read_bytes()

    record: dict[str, Any]
    attempts: list[dict[str, Any]]
    record_data, attempts_data = read("cases.json"), read("attempts.json")
    try:
        record, attempts = json.loads(record_data), json.loads(attempts_data)
        if record["schema"] != method_replay.SCHEMA or record["signature"] != row["signature"]:
            raise ValueError("signature-mismatch")
        owner, params, returns = method_replay.parse_signature(record["signature"])
        if (
            not isinstance(record["python"], list)
            or len(record["python"]) != 2
            or not all(isinstance(name, str) and name for name in record["python"])
            or not isinstance(record.get("reference"), dict | None)
            or not isinstance(record["translation"], str)
            or not isinstance(record["cases"], list)
            or not isinstance(attempts, list)
        ):
            raise ValueError("malformed-evidence")
        # A smaller claimed search space could make a sample look exhaustive.
        # Derive only the generator's input identities, never Java expectations.
        derived, generated = method_replay.boundaries(record["signature"])
        retained = [
            (case["origin"], case["inputs"])
            for case in record["cases"]
            if case["origin"][:1] == ["generated"]
        ]
        if record.get("generated") != generated or retained != [
            (case["origin"], case["inputs"]) for case in derived
        ]:
            raise ValueError("invalid-generated-cases")
        if row["sampled"] != (generated["sampled"] == "true"):
            raise ValueError("summary-changed")
        signature_id = method_replay.fingerprint("signature", record["signature"])
        if not attempts or len(attempts) != len(record["cases"]):
            raise ValueError("attempts-changed")
        names: set[str] = set()
        for qualified, _ in record["dependencies"]:
            if not method_replay._JAVA_CLASS.fullmatch(qualified):
                raise ValueError("invalid-dependency")
            name = qualified.rpartition(".")[2]
            if name == owner or name in names:
                raise ValueError("invalid-dependency")
            names.add(name)
        helpers = {name: read(f"dependencies/{name}.py") for name in names}
        implementation = method_replay.implementation_id(
            record, read("translated.py"), read("j2py_runtime.py"), helpers
        )
        states: set[str] = set()
        for case, (attempt, digest) in zip(
            record["cases"], method_replay.attempt_digests(record, attempts), strict=True
        ):
            next(method_replay.expand(case, params, returns))
            if (
                not _matches_case(attempt, case, signature_id)
                or not isinstance(case["origin"], list)
                or not case["origin"]
                or not all(isinstance(item, str) for item in case["origin"])
                or not isinstance(attempt["attempt_id"], str)
                or attempt["implementation"] != implementation
                or attempt["policy"] != attempts[0]["policy"]
                or attempt["attempt_digest"] != digest
            ):
                raise ValueError("attempts-changed")
            if "domain" in case:
                box = _region(case, params)
                if _size(box) != attempt["count"]:
                    raise ValueError("invalid-domain-count")
                seen: set[str] = set()
                for example in attempt["counterexamples"]:
                    key = example["input_id"]
                    if key in seen or example["state"] not in ("divergent", "blocked"):
                        raise ValueError("invalid-counterexample")
                    seen.add(key)
                    for kind, value in zip(params, example["inputs"], strict=True):
                        method_replay.neutral(kind, value)
                    point = _region(example, params)
                    if _common(box, point) != point:
                        raise ValueError("counterexample-outside-domain")
            for result in [attempt, *attempt.get("counterexamples", [])]:
                if "python_outcome" in result:
                    _check_observation(result["python_outcome"], returns)
            if attempt["state"] == "match" and "python_outcome" in attempt:
                observed, expected = attempt["python_outcome"], case["expected"]
                if observed[0] != expected[0] or (
                    expected[0] == "return"
                    and observed[1:]
                    != method_replay._typed(method_replay.neutral(returns, expected[1:]), returns)
                ):
                    raise ValueError("contradictory-match")
            states.update(attempt["states"] if "domain" in case else [attempt["state"]])
        _check_input_counts(row["inputs"], attempts, params)
        unresolved = any(attempt.get("unresolved") for attempt in attempts)
        if method_state({s: s for s in states}, unresolved=unresolved)[0] != row["state"]:
            raise ValueError("summary-changed")
        if "divergent" in states or row["inputs"].get("divergent"):
            lower, upper = _divergence_bounds(attempts, params)
            if not lower <= row["inputs"].get("divergent", 0) <= upper:
                raise ValueError("summary-changed")
    except (KeyError, TypeError, AttributeError, IndexError, RecursionError) as exc:
        raise ValueError("malformed-evidence") from exc
    except (json.JSONDecodeError, OverflowError) as exc:
        raise ValueError("malformed-evidence") from exc
    return record, attempts


def _check_input_counts(
    counts: dict[str, int], attempts: list[dict[str, Any]], params: list[str]
) -> None:
    """Check distinct inputs at each replay priority, including overlapping domains.

    For points and uniform domains the bounds coincide. In a mixed domain the
    per-input states were compressed, so only reject counts we can disprove.
    """
    boxes = [_region(attempt, params) for attempt in attempts]
    sizes = [_size(box) for box in boxes]
    states: list[dict[str, int]] = []
    for attempt, size in zip(attempts, sizes, strict=True):
        tally = attempt["states"] if "domain" in attempt else {attempt["state"]: 1}
        if (
            any(
                state not in _INPUT_STATES or type(n) is not int or n <= 0
                for state, n in tally.items()
            )
            or not Counter(r["state"] for r in attempt.get("counterexamples", [])) <= Counter(tally)
            or sum(tally.values()) != size
            or attempt.get("count", 1) != size
            or max(tally, key=_INPUT_STATES.index) != attempt["state"]
        ):
            raise ValueError("invalid-attempt-counts")
        states.append(tally)
    regions = _regions([boxes])
    for rank in range(len(_INPUT_STATES)):
        # An input reaches this priority if at least one covering attempt does.
        at_least = _INPUT_STATES[rank:]
        reported = sum(counts.get(state, 0) for state in at_least)
        saved = [sum(tally.get(state, 0) for state in at_least) for tally in states]
        definite = possible = 0
        for region, (owners,) in regions.items():
            if any(saved[i] == sizes[i] for i in owners):
                definite += _size(region)
            if any(saved[i] for i in owners):
                possible += _size(region)
        if not max(definite, max(saved)) <= reported <= min(possible, sum(saved)):
            raise ValueError("summary-changed")


def _region(case: dict[str, Any], params: list[str]) -> Region:
    """Describe the inputs of a case as one box. A point is a box of size one."""
    axes: list[Any] = []
    values = case["inputs"] if "inputs" in case else case["domain"]
    for axis, kind in zip(values, params, strict=True):
        if kind in method_replay._VALUE_TYPES:
            axes.append(tuple(method_replay._ordinal(kind, axis[n]) for n in (1, -1)))
        else:
            axes.append(json.dumps(axis))
    return tuple(axes)


def _size(region: Region) -> int:
    size = 1
    for axis in region:
        size *= 1 if isinstance(axis, str) else axis[1] - axis[0] + 1
    return size


def _common(one: Region, other: Region) -> Region | None:
    axes: list[Any] = []
    for a, b in zip(one, other, strict=True):
        if isinstance(a, str):
            if a != b:
                return None
            axes.append(a)
        else:
            low, high = max(a[0], b[0]), min(a[1], b[1])
            if low > high:
                return None
            axes.append((low, high))
    return tuple(axes)


def _outside(region: Region, inner: Region) -> Iterator[Region]:
    """Split the part of ``region`` outside the contained box ``inner`` into boxes."""
    for n, (axis, kept) in enumerate(zip(region, inner, strict=True)):
        if isinstance(axis, str):
            continue
        for low, high in ((axis[0], kept[0] - 1), (kept[1] + 1, axis[1])):
            if low <= high:
                yield (*inner[:n], (low, high), *region[n + 1 :])


def _regions(sides: list[list[Region]]) -> dict[Region, tuple[list[int], ...]]:
    """Cut the inputs of both revisions into disjoint boxes and name the cases in each.

    Domains share one expectation per case, so this counts every point exactly without
    expanding it or inventing an individual observation.
    """
    regions: dict[Region, tuple[list[int], ...]] = {}
    wide: set[Region] = set()
    work = 0
    for side, boxes in enumerate(sides):
        for number, box in enumerate(boxes):
            pending = [box]
            while pending:
                part = pending.pop()
                if part in regions:
                    regions[part][side].append(number)
                    continue
                # Two different points cannot overlap, so a point only meets wider boxes.
                candidates = wide if _size(part) == 1 else regions
                work += len(candidates) + 1
                if work > MAX_COMPARISON_WORK:
                    raise method_replay.Blocked("comparison-limit")
                for found in candidates:
                    shared = _common(found, part)
                    if shared is not None:
                        break
                else:
                    owners: tuple[list[int], ...] = tuple([] for _ in sides)
                    owners[side].append(number)
                    regions[part] = owners
                    if _size(part) > 1:
                        wide.add(part)
                    continue
                assert shared is not None
                owners = regions.pop(found)
                wide.discard(found)
                for piece in (shared, *_outside(found, shared)):
                    regions[piece] = tuple(list(numbers) for numbers in owners)
                    if _size(piece) > 1:
                        wide.add(piece)
                pending += [shared, *_outside(part, shared)]
    return regions


def _divergence_bounds(attempts: list[dict[str, Any]], params: list[str]) -> tuple[int, int]:
    """Bound distinct failures without inventing the missing points of a mixed domain."""
    saved = {
        result["input_id"]: result
        for attempt in attempts
        for result in attempt.get("counterexamples", [attempt])
        if result["state"] == "divergent"
    }
    minimum: dict[Region, int] = {}
    missing: Counter[Region] = Counter()
    for attempt in attempts:
        if unsaved := _unsaved_divergences(attempt):
            box = _region(attempt, params)
            minimum[box] = max(minimum.get(box, 0), attempt["states"]["divergent"])
            missing[box] += unsaved
    if not missing:
        return len(saved), len(saved)

    points = {_region(result, params) for result in saved.values()}
    minimum.update(dict.fromkeys(points, 1))
    # Give each disjoint piece to one owner, starting with known failures. Each
    # owner's share can lose at most the non-divergent count of its entire domain.
    boxes = sorted(minimum, key=lambda box: (_size(box) - minimum[box], box))
    assigned: Counter[Region] = Counter()
    available: Counter[Region] = Counter()
    for piece, (owners,) in _regions([boxes]).items():
        size = _size(piece)
        assigned[boxes[owners[0]]] += size
        if piece not in points:
            for index in owners:
                available[boxes[index]] += size
    lower = sum(max(0, assigned[box] - (_size(box) - minimum[box])) for box in boxes)
    # Repeated domains cannot add more distinct points than remain outside the
    # saved sample. Overlapping domains also share the union's overall capacity.
    upper = len(saved) + sum(min(n, available[box]) for box, n in missing.items())
    return max(lower, max(minimum.values())), min(upper, sum(assigned.values()))


def _expectations(attempts: list[dict[str, Any]], returns: str) -> dict[str, list[Any]]:
    """Return the distinct known Java outcomes, equal under the comparison contract."""
    known: dict[str, list[Any]] = {}
    for attempt in attempts:
        expected = attempt["expected"]
        if expected != method_replay.UNKNOWN:
            value = expected
            if expected[0] == "return":
                value = ["return", method_replay.neutral(returns, expected[1:])]
            known.setdefault(json.dumps(value), expected)
    return known


def _observation(attempts: list[dict[str, Any]], inputs: list[Any] | None) -> dict[str, Any]:
    """Summarise the attempts that cover a region, without guessing at unsaved points."""
    ranked = ("untested", "match", "mixed", "blocked", "divergent")
    state = "untested"
    observed: dict[str, Any] = {}
    case_ids = []
    for attempt in attempts:
        found = attempt
        if "domain" in attempt:
            # A range has no single case ID. Only saved points have individual results.
            saved = (r for r in attempt["counterexamples"] if r["inputs"] == inputs)
            default = {"state": "mixed"} if len(attempt["states"]) > 1 else attempt
            found = next(saved, default)
        case_ids.append(found.get("case_id"))
        state = max(state, found["state"], key=ranked.index)
        if "python_outcome" in found:
            observed.setdefault(json.dumps(found["python_outcome"]), found["python_outcome"])
    return {
        "state": state,
        "observed": list(observed.values()),
        "origins": [attempt["origin"] for attempt in attempts],
        "attempt_ids": [attempt["attempt_id"] for attempt in attempts],
        "case_ids": case_ids,
    }


def _compare_inputs(
    signature: str, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Pair two sets of attempts by typed input and keep both sides of each difference."""
    _, params, returns = method_replay.parse_signature(signature)
    sides = (before, after)
    counts = dict.fromkeys(INPUT_CHANGES, 0)
    changes = []
    boxes = [[_region(attempt, params) for attempt in attempts] for attempts in sides]
    for region, owners in sorted(_regions(boxes).items()):
        covering = [[side[n] for n in found] for side, found in zip(sides, owners, strict=True)]
        old, new = (_expectations(attempts, returns) for attempts in covering)
        if len(old) > 1 or len(new) > 1:
            kind = "contradictory"
        elif not covering[0]:
            kind = "added"
        elif not covering[1]:
            kind = "removed"
        elif not old or not new:
            kind = "unreferenced"
        else:
            kind = "unchanged" if old.keys() == new.keys() else "changed"
        size = _size(region)
        counts[kind] += size
        if kind == "unchanged" or (kind == "unreferenced" and not old and not new):
            continue
        inputs = []
        for axis, param in zip(region, params, strict=True):
            if isinstance(axis, str):
                inputs.append(json.loads(axis))
            else:
                ends = axis[:1] if axis[0] == axis[1] else axis
                inputs.append([param, *(method_replay._payload(param, n) for n in ends)])
        point = inputs if size == 1 else None
        change: dict[str, Any] = {"kind": kind, "count": size, "inputs": inputs}
        for name, attempts, known in zip(("before", "after"), covering, (old, new), strict=True):
            change[name] = {"expected": list(known.values()), **_observation(attempts, point)}
        changes.append(change)
    changes.sort(key=lambda change: INPUT_CHANGES.index(change["kind"]))
    return counts, changes


def _changed_keys(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


def _possible_causes(
    before: dict[str, Any], after: dict[str, Any], changes: list[dict[str, Any]]
) -> list[str]:
    """List every recorded difference that could explain a changed Java outcome."""
    changed = [change for change in changes if change["kind"] == "changed"]
    if not changed:
        return []
    causes = ["java-source"] if before["java_sha256"] != after["java_sha256"] else []
    causes += [
        f"dependency:{name}"
        for name in _changed_keys(dict(before["dependencies"]), dict(after["dependencies"]))
    ]
    causes += [
        f"reference:{key}"
        for key in _changed_keys(before["reference"] or {}, after["reference"] or {})
    ]
    if any(
        origin[0] != "generated"
        for change in changed
        for side in ("before", "after")
        for origin in change[side]["origins"]
    ):
        causes.append("reviewed-cases")
    return causes or ["not-recorded"]


def _policy_change(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare policies. The Python version and isolation level exist only in the digest."""
    parts = ("runner", "exceptions", "translation", "reference")
    reasons = [part for part in parts if before[part] != after[part]]
    changed = bool(reasons) or before["policy"] != after["policy"]
    return {"changed": changed, "reasons": reasons or ["not-recorded"] * changed}


def compare_evidence(
    java_files: list[Path],
    *,
    baseline: Path,
    evidence: Path,
    cfg: TranslationConfig,
    dependencies: list[Path] | None = None,
    classpath: str | None = None,
    sourcepath: str | None = None,
) -> dict[str, Any]:
    """Compare the retained expectations of two exports by Java signature and typed input.

    Reads both exports and never runs or edits them. The result is the summary of
    ``evidence`` for the current source, with the differences under ``comparison``.
    """
    dependencies = dependencies or []
    inventory = verify_files(java_files, cfg=cfg, dependencies=dependencies)

    def keyed(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        found: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            found.setdefault(row["signature"] or f"unsupported {row['method']}", []).append(row)
        return found

    roots = {"before": baseline, "after": evidence}
    summaries = {}
    file_errors: list[dict[str, str]] = []
    for side, root in roots.items():
        summaries[side], errors = _read_summary(root)
        file_errors.extend(error | {"side": side} for error in errors)
    exports = {side: keyed(rows) for side, rows in summaries.items()}
    labels = {side: Counter(r["bundle"] for r in rows) for side, rows in summaries.items()}
    names = {
        side: Counter(r["method"].partition("(")[0] for r in rows)
        for side, rows in summaries.items()
    }
    current = keyed(inventory["methods"])
    translations: dict[tuple[Path, str], str] = {}
    summary_rows: list[dict[str, Any]] = []
    compared: list[dict[str, Any]] = []
    for key in dict.fromkeys([*exports["after"], *exports["before"], *current]):
        rows = {side: exports[side].get(key, []) for side in roots}
        shown = (rows["after"] or rows["before"] or current[key])[0]
        result: dict[str, Any] = {
            "method": shown["method"],
            "signature": shown["signature"],
            "status": "unchanged",
            "reason": None,
            "freshness": None,
            "stale_reasons": [],
            "inputs": dict.fromkeys(INPUT_CHANGES, 0),
            "causes": [],
            "policy": None,
            "before": None,
            "after": None,
            "changes": [],
        }
        compared.append(result)
        saved: dict[str, list[dict[str, Any]]] = {}
        problems = {}
        limits = {}
        for side, found in rows.items():
            if not found:
                continue
            row = found[0]
            result[side] = {k: row[k] for k in ("state", "reason", "inputs", "bundle", "sampled")}
            try:
                if len(found) > 1:
                    raise ValueError("duplicate-method")
                if row["bundle"] is None:
                    if (
                        row["state"] not in ("blocked", "untested")
                        or row["inputs"]
                        or row["sampled"]
                    ):
                        raise ValueError("unsafe-or-missing-bundle")
                    continue
                if labels[side][row["bundle"]] > 1:
                    raise ValueError("duplicate-bundle")
                overloaded = names[side][row["method"].partition("(")[0]] > 1
                record, saved[side] = _read_bundle(roots[side], row, overloaded=overloaded)
                runner = roots[side] / row["bundle"] / "replay.py"
                result[side].update(
                    java_sha256=record["java_sha256"],
                    dependencies=record["dependencies"],
                    implementation=saved[side][0]["implementation"],
                    policy=saved[side][0]["policy"],
                    exceptions=record.get("exceptions"),
                    translation=record["translation"],
                    reference=record.get("reference"),
                    runner=sha256_file(runner) if runner.is_file() else None,
                )
            except method_replay.Blocked as exc:
                limits[side] = str(exc)
            except (OSError, ValueError) as exc:
                problems[side] = str(exc) if isinstance(exc, ValueError) else "unreadable-evidence"

        if "after" in saved and "after" not in problems:
            owner = current.get(key, [])
            if len(owner) != 1:
                result["stale_reasons"] = ["method-not-in-source"]
            else:
                source = Path(owner[0]["file"])
                try:
                    status = check_evidence(
                        evidence / rows["after"][0]["bundle"],
                        target_class=source.stem,
                        fixture_path=source,
                        cfg=cfg,
                        dependencies=[d for d in dependencies if d.stem != source.stem],
                        classpath=classpath,
                        sourcepath=sourcepath,
                        translations=translations,
                    )
                    result["stale_reasons"] = status["reasons"]
                except ValueError as exc:
                    result["stale_reasons"] = [str(exc)]
            result["freshness"] = "stale" if result["stale_reasons"] else "current"
        for row in rows["after"]:
            row = dict(row)
            if "after" in problems:
                row.update(state="blocked", reason=f"inconsistent-evidence:{problems['after']}")
            elif "after" in limits:
                row.update(state="blocked", reason=limits["after"])
            elif result["stale_reasons"]:
                row.update(state="untested", reason=f"stale:{result['stale_reasons'][0]}")
            elif "after" in saved:
                _report_divergences(row, saved["after"])
            summary_rows.append(row)
        if not rows["after"]:
            # A current method without later evidence still counts in the headline totals.
            summary_rows += [
                row | ({"reason": "no-evidence"} if row["signature"] else {})
                for row in current.get(key, [])
            ]

        if problems:
            side, reason = next(iter(problems.items()))
            result.update(status="inconsistent", reason=f"{side}:{reason}")
        elif limits:
            result.update(status="blocked", reason=next(iter(limits.values())))
        elif not rows["before"] and not rows["after"]:
            supported = shown["signature"] is not None
            result.update(
                status="missing" if supported else "blocked",
                reason="no-evidence" if supported else shown["reason"],
            )
        elif not rows["before"]:
            result["status"] = "added"
        elif not rows["after"]:
            result["status"] = "missing" if key in current else "removed"
        elif len(saved) < 2:
            side = "after" if "after" not in saved else "before"
            result.update(status=rows[side][0]["state"], reason=rows[side][0]["reason"])
        else:
            old, new = result["before"], result["after"]
            result["policy"] = _policy_change(old, new)
            try:
                counts, changes = _compare_inputs(key, saved["before"], saved["after"])
            except method_replay.Blocked as exc:
                result.update(status="blocked", reason=str(exc))
                continue
            result.update(
                inputs=counts, changes=changes, causes=_possible_causes(old, new, changes)
            )
            if counts["contradictory"]:
                result.update(status="inconsistent", reason="contradictory-expectations")
            elif counts["changed"]:
                result["status"] = "changed"
            elif not counts["unchanged"]:
                result.update(status="untested", reason="no-common-expectation")
    return {
        "schema": SUMMARY_SCHEMA,
        "executed": False,
        "reference": None,
        "totals": {state: sum(r["state"] == state for r in summary_rows) for state in STATES},
        "methods": summary_rows,
        "file_errors": inventory["file_errors"],
        "comparison": {
            "baseline": str(baseline),
            "evidence": str(evidence),
            "file_errors": file_errors,
            "totals": {s: sum(r["status"] == s for r in compared) for s in COMPARISON_STATUSES},
            "changed_inputs": sum(r["inputs"]["changed"] for r in compared),
            "methods": compared,
        },
    }


def show_inputs(inputs: list[Any]) -> str:
    """Render typed inputs, writing a range of a compared domain as its two ends."""
    return ", ".join(
        f"{show([v[0], v[1]])}..{show([v[0], v[2]])}" if len(v) == 3 else show(v) for v in inputs
    )


def show_side(side: dict[str, Any]) -> str:
    """Render the expectations of one revision, all of them if they disagree."""
    return " and ".join(show(value) for value in side["expected"]) or "no expected outcome"


def show_counts(row: dict[str, Any]) -> str:
    """Describe how the inputs of two revisions relate, with the compared denominator."""
    counts = row["inputs"]
    total = counts["changed"] + counts["unchanged"]
    text = [f"{counts['changed']} of {total} expected outcomes changed"] if total else []
    text += [
        f"{counts[kind]} {kind}"
        for kind in INPUT_CHANGES
        if kind not in ("changed", "unchanged") and counts[kind]
    ]
    return ", ".join(text)
