#!/usr/bin/env python3
"""Harvest Phase 1 literal-oracle equivalence tests from Java test sources."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from j2py.config.loader import ConfigLoader
from j2py.parse.java_ast import JavaNode, ParsedFile, parse_file
from j2py.translate.node_utils import first_child_by_type
from j2py.translate.rules.literals import translate_literal, translate_string_literal
from j2py.translate.rules.naming import camel_to_snake, safe_identifier, translate_method_name

SUPPORTED_ASSERTIONS = {
    "assertEquals",
    "assertFalse",
    "assertNotNull",
    "assertNull",
    "assertTrue",
}

LITERAL_NODE_TYPES = {
    "binary_integer_literal",
    "character_literal",
    "decimal_floating_point_literal",
    "decimal_integer_literal",
    "false",
    "hex_floating_point_literal",
    "hex_integer_literal",
    "null_literal",
    "octal_integer_literal",
    "string_literal",
    "true",
}

_CFG = ConfigLoader().add_defaults().build()
_REPO_ROOT = Path(__file__).resolve().parents[2]
_EQUIVALENCE_FIXTURES = _REPO_ROOT / "tests" / "fixtures" / "equivalence"


@dataclass(frozen=True)
class HarvestedAssertion:
    test_name: str
    line: int
    python_assertion: str


@dataclass(frozen=True)
class SkippedAssertion:
    line: int
    assertion: str
    reason: str
    source: str


@dataclass(frozen=True)
class HarvestResult:
    test_source: Path
    target_class: str
    java_fixture: str
    harvested: tuple[HarvestedAssertion, ...]
    skipped: tuple[SkippedAssertion, ...]

    @property
    def harvested_count(self) -> int:
        return len(self.harvested)

    @property
    def dropped_expression_oracle_count(self) -> int:
        return sum(1 for item in self.skipped if item.reason == "expression-oracle expected value")

    @property
    def unsupported_assertion_count(self) -> int:
        return sum(1 for item in self.skipped if item.reason == "unsupported assertion")

    @property
    def skipped_method_count(self) -> int:
        return sum(
            1
            for item in self.skipped
            if item.reason
            in {
                "target method not in fixture",
                "overloaded target method",
                "unsafe unqualified target call",
                "unsupported target call",
            }
        )


@dataclass(frozen=True)
class HarvestContext:
    target_class: str
    target_fqn: str
    static_imported_methods: frozenset[str]
    declared_methods: frozenset[str]
    overloaded_methods: frozenset[str]


def harvest_file(test_source: Path, *, target_class: str, java_fixture: str) -> HarvestResult:
    """Return literal-oracle assertions harvested from ``test_source``."""
    parsed = _parse_file_checked(test_source)
    context = _build_context(
        parsed,
        target_class=target_class,
        java_fixture=java_fixture,
    )
    harvested: list[HarvestedAssertion] = []
    skipped: list[SkippedAssertion] = []
    seen_assertions: set[tuple[int, int]] = set()
    used_test_names: dict[str, int] = {}

    for method in parsed.root.find_all("method_declaration"):
        if not _is_test_method(method):
            continue
        test_name = _dedupe_test_name(_test_method_name(method), used_test_names)
        for invocation in method.find_all("method_invocation"):
            key = (invocation.location.line, invocation.location.column)
            if key in seen_assertions:
                continue
            assertion_name = _method_invocation_name(invocation)
            if assertion_name is None or not assertion_name.startswith("assert"):
                continue
            seen_assertions.add(key)
            if assertion_name not in SUPPORTED_ASSERTIONS:
                skipped.append(
                    _skip(invocation, assertion_name, "unsupported assertion"),
                )
                continue
            harvested_assertion, skipped_assertion = _translate_assertion(
                invocation,
                assertion_name=assertion_name,
                test_name=test_name,
                context=context,
            )
            if harvested_assertion is not None:
                harvested.append(harvested_assertion)
            if skipped_assertion is not None:
                skipped.append(skipped_assertion)

    return HarvestResult(
        test_source=test_source,
        target_class=target_class,
        java_fixture=java_fixture,
        harvested=tuple(harvested),
        skipped=tuple(skipped),
    )


def render_pytest_draft(result: HarvestResult) -> str:
    """Render a reviewable pytest draft for harvested assertions."""
    fixture_var = _fixture_var_name(result.target_class)
    source_var = f"{fixture_var}_source"
    module_name = f"_{result.target_class}_harvest"

    lines = [
        f'"""Draft equivalence tests harvested from {result.test_source.name}.',
        "",
        "Review before committing. This file was generated from Phase 1 literal-oracle",
        "assertions only; skipped assertions are summarized at the bottom.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "import sys",
        "",
        "import pytest",
        "",
        "from tests.equivalence.harness import (",
        "    install_fixture_stubs,",
        "    load_translated_module,",
        "    translate_rule_layer,",
        ")",
        "",
        f'JAVA_CLASS = "{result.java_fixture}"',
        "",
        "pytestmark = pytest.mark.equivalence",
        "",
        "",
        '@pytest.fixture(scope="module")',
        f"def {source_var}() -> str:",
        "    return translate_rule_layer(JAVA_CLASS)",
        "",
        "",
        '@pytest.fixture(scope="module")',
        f"def {fixture_var}({source_var}: str):",
        "    stub_modules = install_fixture_stubs(JAVA_CLASS)",
        "    try:",
        f'        module = load_translated_module({source_var}, "{module_name}")',
        f"        yield module.{result.target_class}",
        "    finally:",
        f'        sys.modules.pop("{module_name}", None)',
        "        for name in reversed(stub_modules):",
        "            sys.modules.pop(name, None)",
        "",
    ]

    by_test = _group_harvested_assertions(result.harvested)
    if by_test:
        for test_name, assertions in by_test.items():
            lines.extend(["", f"def {test_name}({fixture_var}) -> None:"])
            for assertion in assertions:
                source_ref = f"{result.test_source.name}:{assertion.line}"
                lines.append(f"    {assertion.python_assertion}  # {source_ref}")
    else:
        lines.extend(
            [
                "",
                '@pytest.mark.skip(reason="no Phase 1 literal-oracle assertions harvested")',
                f"def test_no_harvested_assertions({fixture_var}) -> None:",
                f"    assert {fixture_var} is not None",
            ]
        )

    lines.extend(
        [
            "",
            "",
            "# Harvest summary",
            f"# harvested assertions: {result.harvested_count}",
            f"# dropped expression-oracle assertions: {result.dropped_expression_oracle_count}",
            f"# unsupported assertions: {result.unsupported_assertion_count}",
            f"# skipped target calls: {result.skipped_method_count}",
        ]
    )
    for skipped in result.skipped:
        lines.append(
            f"# skipped {result.test_source.name}:{skipped.line} "
            f"{skipped.assertion} - {skipped.reason}: {skipped.source}"
        )
    lines.append("")
    return "\n".join(lines)


def _group_harvested_assertions(
    assertions: Iterable[HarvestedAssertion],
) -> dict[str, list[HarvestedAssertion]]:
    grouped: dict[str, list[HarvestedAssertion]] = {}
    for assertion in assertions:
        grouped.setdefault(assertion.test_name, []).append(assertion)
    return grouped


def _dedupe_test_name(test_name: str, used_test_names: dict[str, int]) -> str:
    used_test_names[test_name] = used_test_names.get(test_name, 0) + 1
    suffix = used_test_names[test_name]
    return test_name if suffix == 1 else f"{test_name}_{suffix}"


def _parse_file_checked(path: Path) -> ParsedFile:
    parsed = parse_file(path)
    if parsed.has_errors:
        locations = ", ".join(
            f"{error.type}@{error.location.line}:{error.location.column}" for error in parsed.errors
        )
        raise ValueError(f"Cannot harvest from Java source with parse errors: {path} ({locations})")
    return parsed


def _build_context(parsed: ParsedFile, *, target_class: str, java_fixture: str) -> HarvestContext:
    fixture = _parse_file_checked(_resolve_java_fixture(java_fixture))
    target_fqn = _target_class_fqn(fixture, target_class=target_class)
    static_imported_methods = _target_static_imports(
        parsed,
        target_fqn=target_fqn,
    )
    return HarvestContext(
        target_class=target_class,
        target_fqn=target_fqn,
        static_imported_methods=frozenset(static_imported_methods),
        declared_methods=frozenset(_declared_methods(fixture, target_class=target_class)),
        overloaded_methods=frozenset(_overloaded_methods(fixture, target_class=target_class)),
    )


def _resolve_java_fixture(java_fixture: str) -> Path:
    path = Path(java_fixture)
    if path.is_file():
        return path
    fixture_path = _EQUIVALENCE_FIXTURES / java_fixture
    if fixture_path.is_file():
        return fixture_path
    raise FileNotFoundError(f"Java fixture not found: {java_fixture}")


def _target_class_fqn(parsed: ParsedFile, *, target_class: str) -> str:
    if _target_class_node(parsed.root, target_class=target_class) is None:
        raise ValueError(f"Target class {target_class!r} not found in {parsed.path}")
    package_node = first_child_by_type(parsed.root, "package_declaration")
    if package_node is None:
        return target_class
    package_name = first_child_by_type(package_node, "identifier", "scoped_identifier")
    if package_name is None:
        return target_class
    return f"{package_name.text}.{target_class}"


def _target_static_imports(parsed: ParsedFile, *, target_fqn: str) -> set[str]:
    methods: set[str] = set()
    for import_node in parsed.root.find_all("import_declaration"):
        if not any(child.text == "static" for child in import_node.children):
            continue
        named = import_node.named_children
        if any(child.type == "asterisk" for child in named):
            continue
        imported = next((child.text for child in named if child.type == "scoped_identifier"), "")
        prefix = f"{target_fqn}."
        if imported.startswith(prefix):
            methods.add(imported.rsplit(".", 1)[-1])
    return methods


def _overloaded_methods(parsed: ParsedFile, *, target_class: str) -> set[str]:
    counts = Counter(_direct_target_method_names(parsed, target_class=target_class))
    return {name for name, count in counts.items() if count > 1}


def _declared_methods(parsed: ParsedFile, *, target_class: str) -> set[str]:
    return set(_direct_target_method_names(parsed, target_class=target_class))


def _direct_target_method_names(parsed: ParsedFile, *, target_class: str) -> list[str]:
    target_class_node = _target_class_node(parsed.root, target_class=target_class)
    if target_class_node is None:
        return []
    class_body = first_child_by_type(target_class_node, "class_body")
    if class_body is None:
        return []
    return [
        name
        for method in class_body.named_children
        if method.type == "method_declaration"
        if _is_static_method_declaration(method)
        if (name := _method_declaration_name(method)) is not None
    ]


def _is_static_method_declaration(method: JavaNode) -> bool:
    modifiers = first_child_by_type(method, "modifiers")
    return modifiers is not None and any(child.text == "static" for child in modifiers.children)


def _target_class_node(root: JavaNode, *, target_class: str) -> JavaNode | None:
    for class_node in root.find_all("class_declaration", "interface_declaration"):
        name_node = class_node.child_by_field("name") or first_child_by_type(
            class_node, "identifier", "type_identifier"
        )
        if name_node is not None and name_node.text == target_class:
            return class_node
    return None


def _method_declaration_name(method: JavaNode) -> str | None:
    name_node = method.child_by_field("name") or first_child_by_type(method, "identifier")
    return name_node.text if name_node is not None else None


def _is_test_method(method: JavaNode) -> bool:
    name_node = method.child_by_field("name") or first_child_by_type(method, "identifier")
    if name_node is not None and name_node.text.startswith("test"):
        return True
    modifiers = first_child_by_type(method, "modifiers")
    return modifiers is not None and "@Test" in modifiers.text


def _test_method_name(method: JavaNode) -> str:
    name_node = method.child_by_field("name") or first_child_by_type(method, "identifier")
    raw_name = name_node.text if name_node is not None else f"line_{method.location.line}"
    translated = translate_method_name(raw_name)
    return translated if translated.startswith("test_") else f"test_{translated}"


def _translate_assertion(
    invocation: JavaNode,
    *,
    assertion_name: str,
    test_name: str,
    context: HarvestContext,
) -> tuple[HarvestedAssertion | None, SkippedAssertion | None]:
    args = _assertion_args(invocation)
    if assertion_name == "assertEquals":
        args = _drop_optional_message_arg(args, expected_arg_count=2)
        if len(args) != 2:
            return None, _skip(invocation, assertion_name, "unsupported assertion arity")
        expected, actual = args
        expected_py = _literal_to_python(expected)
        if expected_py is None:
            return None, _skip(invocation, assertion_name, "expression-oracle expected value")
        actual_py, skip_reason = _target_call_to_python(actual, context=context)
        if actual_py is None:
            return None, _skip(invocation, assertion_name, skip_reason or "unsupported target call")
        return (
            HarvestedAssertion(
                test_name=test_name,
                line=invocation.location.line,
                python_assertion=f"assert {actual_py} == {expected_py}",
            ),
            None,
        )

    args = _drop_optional_message_arg(args, expected_arg_count=1)
    if len(args) != 1:
        return None, _skip(invocation, assertion_name, "unsupported assertion arity")
    actual_py, skip_reason = _target_call_to_python(args[0], context=context)
    if actual_py is None:
        return None, _skip(invocation, assertion_name, skip_reason or "unsupported target call")
    if assertion_name == "assertTrue":
        assertion = f"assert {actual_py} is True"
    elif assertion_name == "assertFalse":
        assertion = f"assert {actual_py} is False"
    elif assertion_name == "assertNull":
        assertion = f"assert {actual_py} is None"
    elif assertion_name == "assertNotNull":
        assertion = f"assert {actual_py} is not None"
    else:
        return None, _skip(invocation, assertion_name, "unsupported assertion")
    return (
        HarvestedAssertion(
            test_name=test_name,
            line=invocation.location.line,
            python_assertion=assertion,
        ),
        None,
    )


def _assertion_args(invocation: JavaNode) -> list[JavaNode]:
    args_node = invocation.child_by_field("arguments") or first_child_by_type(
        invocation, "argument_list"
    )
    if args_node is None:
        return []
    return list(args_node.named_children)


def _drop_optional_message_arg(args: list[JavaNode], *, expected_arg_count: int) -> list[JavaNode]:
    """Strip a JUnit failure-message argument so the remaining args are the oracle.

    JUnit 4 places the message first (``assertEquals(message, expected, actual)``);
    JUnit 5 places it last (``assertEquals(expected, actual, message)``). Only a
    ``string_literal`` is treated as a message — a trailing numeric ``delta`` arg is
    left in place so the caller skips it rather than harvesting an exact-equality
    oracle from an approximate comparison. When both ends are string literals the
    position is ambiguous, so the args are returned unchanged and the assertion is
    skipped on arity rather than guessed.
    """
    if len(args) != expected_arg_count + 1:
        return args
    leading_message = args[0].type == "string_literal"
    trailing_message = args[-1].type == "string_literal"
    if leading_message and trailing_message:
        return args
    if trailing_message:
        return args[:-1]
    if leading_message:
        return args[1:]
    return args


def _method_invocation_name(invocation: JavaNode) -> str | None:
    args_node = invocation.child_by_field("arguments") or first_child_by_type(
        invocation, "argument_list"
    )
    for child in reversed(invocation.named_children):
        if args_node is not None and child.node == args_node.node:
            continue
        if child.type == "identifier":
            return child.text
    return None


def _target_call_to_python(
    node: JavaNode, *, context: HarvestContext
) -> tuple[str | None, str | None]:
    if node.type != "method_invocation":
        return None, "unsupported target call"
    args_node = node.child_by_field("arguments") or first_child_by_type(node, "argument_list")
    if args_node is None:
        return None, "unsupported target call"
    identifiers = [
        child.text
        for child in node.named_children
        if child.type == "identifier" and child.node != args_node.node
    ]
    if len(identifiers) == 2:
        receiver, method_name = identifiers
        if receiver != context.target_class:
            return None, "unsupported target call"
    elif len(identifiers) == 1:
        method_name = identifiers[0]
        if method_name not in context.static_imported_methods:
            return None, "unsafe unqualified target call"
    else:
        return None, "unsupported target call"

    if method_name not in context.declared_methods:
        return None, "target method not in fixture"

    if method_name in context.overloaded_methods:
        return None, "overloaded target method"

    rendered_args: list[str] = []
    for arg in args_node.named_children:
        rendered = _literal_to_python(arg)
        if rendered is None:
            return None, "unsupported target call"
        rendered_args.append(rendered)

    fixture_var = _fixture_var_name(context.target_class)
    method = translate_method_name(method_name)
    return f"{fixture_var}.{method}({', '.join(rendered_args)})", None


def _fixture_var_name(target_class: str) -> str:
    return safe_identifier(camel_to_snake(target_class))


def _literal_to_python(node: JavaNode) -> str | None:
    if node.type == "string_literal":
        return translate_string_literal(node.text)
    if node.type == "null_literal":
        return "None"
    if node.type in {"true", "false"}:
        return translate_literal(node.text, _CFG)
    if node.type == "unary_expression":
        children = node.children
        if len(children) == 2 and children[0].text in {"-", "+"}:
            literal = _literal_to_python(children[1])
            return f"{children[0].text}{literal}" if literal is not None else None
        return None
    if node.type in LITERAL_NODE_TYPES:
        return translate_literal(node.text, _CFG)
    return None


def _skip(invocation: JavaNode, assertion_name: str, reason: str) -> SkippedAssertion:
    return SkippedAssertion(
        line=invocation.location.line,
        assertion=assertion_name,
        reason=reason,
        source=" ".join(invocation.text.split()),
    )


_JVM_TYPES = {
    "boolean": "Z",
    "byte": "B",
    "short": "S",
    "char": "C",
    "int": "I",
    "long": "J",
    **{
        name: f"Ljava/lang/{name};"
        for name in ("Boolean", "Byte", "Short", "Character", "Integer", "Long", "String")
    },
    "CharSequence": "Ljava/lang/CharSequence;",
    **{name: f"Ljava/util/{name};" for name in ("List", "Set", "Map")},
}


def _method_replay() -> Any:
    """Import the standalone replay module from a package or a script run."""
    if __package__:
        from tools.harvest import method_replay
    else:
        import method_replay
    return method_replay


def _erased(type_text: str) -> str:
    return re.sub(r"<.*>", "", "".join(type_text.replace("final", "", 1).split()))


def _method_signature(fixture: ParsedFile, *, target_class: str, selector: str) -> str:
    """Resolve the erased JVM signature of one static method.

    The selector is a method name, or a name with Java parameter types such as
    ``toBoolean(String,String,String)`` to choose one overload.
    """
    blocked = _method_replay().Blocked
    chosen = re.fullmatch(r"(\w+)(?:[(](.*)[)])?", "".join(selector.split()))
    if not chosen:
        raise ValueError(f"invalid method selector {selector!r}")
    method_name = chosen.group(1)
    wanted = None if chosen.group(2) is None else [t for t in chosen.group(2).split(",") if t]
    class_node = _target_class_node(fixture.root, target_class=target_class)
    body = first_child_by_type(class_node, "class_body") if class_node else None
    methods = []
    for method in body.named_children if body else []:
        if method.type != "method_declaration" or _method_declaration_name(method) != method_name:
            continue
        parameters = method.child_by_field("parameters")
        types = []
        for parameter in parameters.named_children if parameters else []:
            node = parameter.child_by_field("type")
            types.append(
                _erased(node.text)
                if parameter.type == "formal_parameter" and node is not None
                else _erased(parameter.text)
            )
        if wanted is None or wanted == types:
            methods.append((method, types))
    if not methods:
        raise ValueError(f"method {selector!r} not found in {target_class}")
    if len(methods) > 1:
        raise blocked("ambiguous-overload")
    method, types = methods[0]
    if not _is_static_method_declaration(method):
        raise blocked("not-static")
    returns = method.child_by_field("type")
    codes = []
    for text in [_erased(returns.text) if returns else "unknown", *types]:
        base, dimensions = text.replace("[]", ""), text.count("[]")
        code = _JVM_TYPES.get(base)
        if code is None or dimensions > 1 or (dimensions and code.startswith("Ljava/util/")):
            raise blocked(f"unsupported-type:{text}")
        codes.append("[" * dimensions + code)
    owner = _target_class_fqn(fixture, target_class=target_class)
    return f"{owner}#{method_name}({''.join(codes[1:])}){codes[0]}"


def _typed_literal(kind: str, value: object) -> list[str | None]:
    """Type one harvested Python literal as a value of a Java type."""
    reference = kind[:1].isupper()
    kind = {
        "Boolean": "boolean",
        "Byte": "byte",
        "Short": "short",
        "Character": "char",
        "Integer": "int",
        "Long": "long",
    }.get(kind, kind)
    if value is None and reference:
        return ["null", None]
    if kind in ("byte", "short", "int", "long") and type(value) is int:
        return [kind, str(value)]
    if kind == "boolean" and type(value) is bool:
        return [kind, "true" if value else "false"]
    if kind == "char" and type(value) is str and len(value) == 1 and ord(value) < 0x10000:
        return [kind, format(ord(value), "04x")]
    if kind == "String" and type(value) is str:
        return [kind, value.encode("utf-16-be", "surrogatepass").hex()]
    raise ValueError(f"literal {value!r} is not a Java {kind}")


def _literal_cases(
    result: HarvestResult, *, python_name: str, params: list[str], returns: str
) -> list[dict[str, object]]:
    """Read harvested exact assertions as data. Never execute assertion text."""
    target = f"{_fixture_var_name(result.target_class)}.{python_name}"
    digest = hashlib.sha256(result.test_source.read_bytes()).hexdigest()
    cases: list[dict[str, object]] = []
    for assertion in result.harvested:
        statement = ast.parse(assertion.python_assertion).body[0]
        test = statement.test if isinstance(statement, ast.Assert) else None
        if not (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Call)
            and ast.unparse(test.left.func) == target
            and isinstance(test.ops[0], ast.Eq | ast.Is)
        ):
            continue
        try:
            arguments = [ast.literal_eval(node) for node in test.left.args]
            inputs = [_typed_literal(k, v) for k, v in zip(params, arguments, strict=True)]
            expected = _typed_literal(returns, ast.literal_eval(test.comparators[0]))
        except ValueError as exc:
            raise ValueError(f"{result.test_source.name}:{assertion.line}: {exc}") from None
        cases.append(
            {
                "origin": [
                    "literal",
                    result.test_source.name,
                    assertion.test_name,
                    str(assertion.line),
                    digest,
                ],
                "inputs": inputs,
                "expected": ["return", *expected],
            }
        )
    return cases


def _reviewed_cases(path: Path, *, signature: str, java_digest: str) -> list[dict[str, object]]:
    """Load reviewed synthetic cases pinned to one signature and Java source."""
    reviewed = json.loads(path.read_bytes())
    if reviewed.get("signature") != signature:
        raise ValueError(f"{path.name} is not for {signature}")
    if reviewed.get("java_sha256") != java_digest:
        raise ValueError("review the changed Java source before execution")
    cases = reviewed.get("cases")
    if not isinstance(cases, list) or any(
        not isinstance(case, dict)
        or set(case) not in ({"origin", "inputs", "expected"}, {"origin", "domain", "expected"})
        or not isinstance(case["origin"], list)
        or case["origin"][:1] != ["synthetic"]
        for case in cases
    ):
        raise ValueError(f"{path.name} needs synthetic cases with origin, inputs and expected")
    return cases


def _verify_method(
    *,
    method_name: str,
    target_class: str,
    java_fixture: str,
    literals: HarvestResult | None,
    reviewed: Path | None,
    dependencies: list[str],
    destination: Path,
    generate: bool = False,
    jvm: dict[str, str | None] | None = None,
) -> int:
    """Compare one isolated method with independent expected results and export a bundle."""
    from j2py import __version__
    from j2py.config.default import EXCEPTION_MAP
    from j2py.pipeline import _config_fingerprint, translate_file
    from j2py.translate.runtime import runtime_module_source

    method_replay = _method_replay()
    fixture_path = _resolve_java_fixture(java_fixture)
    try:
        signature = _method_signature(
            _parse_file_checked(fixture_path), target_class=target_class, selector=method_name
        )
    except method_replay.Blocked as exc:
        print(json.dumps([{"method": method_name, "state": "blocked", "reason": str(exc)}]))
        return 2
    _, params, returns = method_replay.parse_signature(signature)
    python_name = translate_method_name(signature.partition("#")[2].partition("(")[0])
    java_digest = hashlib.sha256(fixture_path.read_bytes()).hexdigest()
    cases: list[dict[str, object]] = []
    if literals is not None:
        cases += _literal_cases(literals, python_name=python_name, params=params, returns=returns)
    if reviewed is not None:
        cases += _reviewed_cases(reviewed, signature=signature, java_digest=java_digest)
    summary = None
    if generate:
        generated, summary = method_replay.boundaries(signature)
        cases += generated
        note = "sampled from" if summary["sampled"] == "true" else "all of"
        print(
            f"generated {summary['count']} boundary cases, {note} {summary['space']} combinations",
            file=sys.stderr,
        )
    if not cases:
        raise ValueError(f"no literal, reviewed or generated case for {signature}")
    reference = None
    unknown = [case for case in cases if case["expected"] == method_replay.UNKNOWN]
    if jvm is not None and unknown:
        if __package__:
            from tools.harvest import method_reference
        else:
            import method_reference

        sources = [fixture_path, *(_resolve_java_fixture(d) for d in dependencies)]
        try:
            reference, outcomes = method_reference.capture(
                signature, sources, [case["inputs"] for case in unknown], **jvm
            )
        except method_reference.Unavailable as exc:
            # A missing JDK leaves the cases blocked. It is not a failure of the method.
            reference = {"kind": "jvm", "unavailable": str(exc)}
            outcomes = [["blocked", str(exc)]] * len(unknown)
            print(f"no JVM reference: {exc}", file=sys.stderr)
        for case, outcome in zip(unknown, outcomes, strict=True):
            if outcome[0] == "blocked":
                case["reference"] = outcome
            else:
                case["expected"], case["reference"] = outcome, ["jvm"]
    for case in cases:
        next(method_replay.expand(case, params, returns))
    translated = translate_file(fixture_path, cfg=_CFG, use_llm=False, validate=False)
    files = {"translated.py": translated.python_source}
    manifest = []
    for dependency in dependencies:
        path = _resolve_java_fixture(dependency)
        name = f"dependencies/{path.stem}.py"
        if name in files or path.stem == target_class:
            raise ValueError(f"duplicate dependency {path.stem}")
        files[name] = translate_file(path, cfg=_CFG, use_llm=False, validate=False).python_source
        manifest.append([path.stem, hashlib.sha256(path.read_bytes()).hexdigest()])
    record = {
        "schema": method_replay.SCHEMA,
        "signature": signature,
        "python": [target_class, python_name],
        "java_sha256": java_digest,
        "dependencies": manifest,
        "exceptions": sorted([java, python] for java, python in EXCEPTION_MAP.items()),
        "translation": method_replay.fingerprint(
            "translation", [__version__, _config_fingerprint(_CFG), "rule-only", "no-validation"]
        ),
        "cases": cases,
    }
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
        "replay.py": Path(method_replay.__file__).read_text(encoding="utf-8"),
    }.items():
        (destination / name).write_bytes(text.encode("utf-8"))
    attempts = method_replay.replay(destination)
    report = json.dumps(attempts, indent=2)
    (destination / "attempts.json").write_text(report, encoding="utf-8")
    print(report)
    states = {a["state"] for a in attempts}
    return 2 if "blocked" in states else int("divergent" in states)


def _check_evidence(
    bundle: Path, *, target_class: str, java_fixture: str, dependencies: list[str]
) -> int:
    """Report whether a verification bundle still describes the current Java and Python."""
    from j2py import __version__
    from j2py.pipeline import _config_fingerprint, translate_file
    from j2py.translate.runtime import runtime_module_source

    method_replay = _method_replay()
    record = json.loads((bundle / "cases.json").read_bytes())
    if record.get("schema") != method_replay.SCHEMA or record["python"][0] != target_class:
        raise ValueError(f"{bundle} is not a verification bundle for {target_class}")

    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def translated(path: Path) -> bytes:
        source = translate_file(path, cfg=_CFG, use_llm=False, validate=False).python_source
        return source.encode("utf-8")

    fixture_path = _resolve_java_fixture(java_fixture)
    reasons = []
    if digest(fixture_path.read_bytes()) != record["java_sha256"]:
        reasons.append("java-changed")
    if translated(fixture_path) != (bundle / "translated.py").read_bytes():
        reasons.append("python-changed")
    current = {path.stem: path for path in map(_resolve_java_fixture, dependencies)}
    for name, java_digest in record.get("dependencies", []):
        if name not in current:
            reasons.append(f"dependency-missing:{name}")
        elif (
            digest(current[name].read_bytes()) != java_digest
            or translated(current[name]) != (bundle / "dependencies" / f"{name}.py").read_bytes()
        ):
            reasons.append(f"dependency-changed:{name}")
    reasons += [
        f"dependency-added:{name}"
        for name in sorted(set(current) - set(dict(record.get("dependencies", []))))
    ]
    if runtime_module_source().encode("utf-8") != (bundle / "j2py_runtime.py").read_bytes():
        reasons.append("runtime-changed")
    translation = method_replay.fingerprint(
        "translation", [__version__, _config_fingerprint(_CFG), "rule-only", "no-validation"]
    )
    if translation != record["translation"]:
        reasons.append("translation-changed")
    report = {
        "signature": record["signature"],
        "cases": len(record["cases"]),
        # Stale evidence says nothing about the current code, so its cases are untested.
        "state": "stale" if reasons else "current",
        "reasons": reasons,
    }
    print(json.dumps(report, indent=2))
    return int(bool(reasons))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-source", type=Path, help="Java test source file")
    parser.add_argument("--target-class", required=True, help="Java class under test")
    parser.add_argument(
        "--java-fixture",
        required=True,
        help="Vendored Java fixture filename passed to translate_rule_layer()",
    )
    parser.add_argument("--write", type=Path, default=None, help="Write the pytest draft to a file")
    parser.add_argument(
        "--verify-method",
        metavar="NAME",
        help="Opt in to executing one translated static method, such as isAscii or "
        "'toBoolean(String,String,String)' for one overload",
    )
    parser.add_argument(
        "--cases", type=Path, help="Reviewed synthetic cases for --verify-method (JSON)"
    )
    parser.add_argument(
        "--boundaries",
        action="store_true",
        help="Add boundary inputs derived from the parameter types of --verify-method. "
        "They have no expected outcome and are reported as untested",
    )
    parser.add_argument(
        "--jvm-reference",
        action="store_true",
        help="Run the Java method in a local JVM to get the expected outcome of each "
        "--boundaries input. Without a JDK those inputs are blocked",
    )
    parser.add_argument("--jvm-classpath", metavar="PATH", help="Class path for --jvm-reference")
    parser.add_argument(
        "--jvm-sourcepath", metavar="PATH", help="Java source path for --jvm-reference"
    )
    parser.add_argument(
        "--dependency",
        action="append",
        default=[],
        metavar="JAVA",
        help="Java source of a class the verified method uses (repeatable)",
    )
    parser.add_argument(
        "--export", type=Path, metavar="NEW_DIR", help="New pytest bundle for --verify-method"
    )
    parser.add_argument(
        "--check-evidence",
        type=Path,
        metavar="BUNDLE",
        help="Report whether an exported bundle is stale for the current Java and its "
        "translation. Exit 1 when stale",
    )
    args = parser.parse_args()
    if (args.jvm_classpath or args.jvm_sourcepath) and not args.jvm_reference:
        parser.error("--jvm-classpath and --jvm-sourcepath need --jvm-reference")
    if args.jvm_reference and not (args.verify_method and args.boundaries):
        parser.error("--jvm-reference needs --verify-method and --boundaries")
    if args.check_evidence:
        if args.verify_method or args.test_source or args.cases or args.export or args.boundaries:
            parser.error("--check-evidence takes only --target-class, --java-fixture, --dependency")
        try:
            return _check_evidence(
                args.check_evidence,
                target_class=args.target_class,
                java_fixture=args.java_fixture,
                dependencies=args.dependency,
            )
        except (ValueError, OSError, KeyError) as exc:
            parser.error(str(exc))
    if args.verify_method:
        sourced = args.test_source or args.cases or args.boundaries
        if args.write or not args.export or not sourced:
            parser.error(
                "--verify-method needs --export, one of --test-source, --cases or --boundaries, "
                "and no --write"
            )
    elif args.cases or args.export or args.dependency or args.boundaries or not args.test_source:
        parser.error(
            "--test-source is required; --cases, --boundaries, --dependency and --export "
            "need --verify-method"
        )

    result = (
        harvest_file(
            args.test_source, target_class=args.target_class, java_fixture=args.java_fixture
        )
        if args.test_source
        else None
    )
    if args.verify_method:
        try:
            return _verify_method(
                method_name=args.verify_method,
                target_class=args.target_class,
                java_fixture=args.java_fixture,
                literals=result,
                reviewed=args.cases,
                dependencies=args.dependency,
                destination=args.export,
                generate=args.boundaries,
                jvm={"classpath": args.jvm_classpath, "sourcepath": args.jvm_sourcepath}
                if args.jvm_reference
                else None,
            )
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    assert result is not None
    draft = render_pytest_draft(result)
    if args.write is None:
        print(draft)
    else:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(draft, encoding="utf-8")
        print(f"Wrote {args.write}")
        print(
            "Harvest summary: "
            f"{result.harvested_count} harvested, "
            f"{result.dropped_expression_oracle_count} expression-oracle dropped, "
            f"{result.unsupported_assertion_count} unsupported assertions, "
            f"{result.skipped_method_count} skipped target calls"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
