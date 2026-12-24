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
from typing import Any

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
    if not isinstance(examples, list):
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
) -> dict[str, Any]:
    """Report whether a verification bundle still describes the current Java and Python."""
    from j2py import __version__
    from j2py.pipeline import _config_fingerprint, translate_file
    from j2py.translate.runtime import runtime_module_source

    record = json.loads((bundle / "cases.json").read_bytes())
    if record.get("schema") != method_replay.SCHEMA or record["python"][0] != translate_class_name(
        target_class
    ):
        raise ValueError(f"{bundle} is not a verification bundle for {target_class}")

    def translated(path: Path) -> bytes:
        source = translate_file(path, cfg=cfg, use_llm=False, validate=False).python_source
        return source.encode("utf-8")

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


def _divergences(attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collect the first inputs on which Python differs from the expected Java outcome."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for attempt in attempts:
        for result in attempt.get("counterexamples", [attempt]):
            if len(found) == MAX_DIVERGENCES:
                return found
            if result["state"] != "divergent" or result["input_id"] in seen:
                continue
            seen.add(result["input_id"])
            if "observed" in result:
                observed = result["observed"]
            elif "python_exception" in result:
                observed = ["throw", result["python_exception"]]
            else:
                observed = ["value", result.get("python_result")]
            found.append(
                {
                    "inputs": result["inputs"],
                    "expected": attempt["expected"],
                    "observed": observed,
                    "reason": result.get("reason", "value-mismatch"),
                    "origin": attempt["origin"][0],
                }
            )
    return found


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
            divergences=_divergences(attempts),
        )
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
