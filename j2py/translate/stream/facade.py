"""Stream pipeline expression helpers."""

from __future__ import annotations

from dataclasses import replace

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import ImportSet, TranslationContext
from j2py.translate.expr.facade import translate_expression
from j2py.translate.java_types import java_expression_type
from j2py.translate.node_utils import first_child_by_type
from j2py.translate.rules.naming import translate_field_name
from j2py.translate.rules.types import java_element_type_from_java_container
from j2py.translate.stream.collectors import (
    stream_collector_from_terminal,
    translate_stream_terminal,
)
from j2py.translate.stream.ops import (
    initial_stream_state,
    translate_stream_intermediates,
)


def _translate_stream_pipeline(node: JavaNode, ctx: TranslationContext) -> str | None:
    """Translate simple-to-medium stream pipelines to Python comps or small helpers.

    Hybrid policy (addressing plan open question): rewrite to clean, reviewable
    Python (list/set comps, .join, or small accumulation helpers) for common
    cases where the mapping is direct and doesn't obscure the original logic.
    For complex/unsupported intermediates (custom flatMap mappers, custom
    collectors, reduce, etc.) we fall back to the general translated chain so
    the intentional "streamy" structure remains visible to reviewers. This keeps
    line-level correspondence and avoids over-Pythonification.
    """
    chain = _stream_chain(node)
    if chain is None:
        return None

    source_node, operations = chain
    if not operations or operations[-1][0] not in {"collect", "toList"}:
        return None

    terminal_name, terminal_arg = operations[-1]
    collector = stream_collector_from_terminal(node, terminal_name, terminal_arg, ctx)
    if collector is None:
        return None

    # A later operation or collector can reject the whole rewrite. Keep the
    # diagnostics, but only emit imports and helpers if their caller survives.
    candidate = replace(
        ctx,
        diagnostics=replace(ctx.diagnostics, imports=ImportSet()),
        # Lambda translation temporarily mutates these before restoring its
        # bindings. Never expose a stream alias to a later Java declaration.
        expression_aliases=ctx.expression_aliases.copy(),
        local_names=ctx.local_names.copy(),
        variable_types=ctx.variable_types.copy(),
        variable_java_types=ctx.variable_java_types.copy(),
        pending_local_helpers=ctx.pending_local_helpers.copy(),
        body_local_imports=set(),
        hoisted_pre_stmts=ctx.hoisted_pre_stmts.copy(),
        pattern_bindings=ctx.pattern_bindings.copy(),
        pending_expression_comments=ctx.pending_expression_comments.copy(),
    )
    source = translate_expression(source_node, candidate)
    element_type = java_element_type_from_java_container(
        java_expression_type(source_node, candidate) or ""
    )
    state = initial_stream_state(
        source, element_type, _stream_item_name(source, candidate), operations, candidate
    )
    translated_state = translate_stream_intermediates(node, operations[:-1], state, candidate)
    if translated_state is None:
        return None

    result = translate_stream_terminal(
        node,
        source=source,
        state=translated_state,
        collector=collector,
        terminal_arg=terminal_arg,
        ctx=candidate,
    )
    if result is not None:
        ctx.diagnostics.imports.update(candidate.diagnostics.imports)
        ctx.pending_local_helpers[:] = candidate.pending_local_helpers
        ctx.body_local_imports.update(candidate.body_local_imports)
        ctx.hoisted_pre_stmts[:] = candidate.hoisted_pre_stmts
        ctx.pattern_bindings[:] = candidate.pattern_bindings
        ctx.pending_expression_comments[:] = candidate.pending_expression_comments
        ctx.temporary_counter = candidate.temporary_counter
    return result


def _stream_chain(node: JavaNode) -> tuple[JavaNode, list[tuple[str, JavaNode | None]]] | None:
    if node.type != "method_invocation":
        return None
    receiver = node.child_by_field("object")
    name_node = node.child_by_field("name")
    args_node = node.child_by_field("arguments") or first_child_by_type(node, "argument_list")
    if receiver is None or name_node is None:
        return None

    method_name = name_node.text
    args = (
        [child for child in args_node.named_children if not is_comment(child)] if args_node else []
    )
    arg = args[0] if args else None
    if method_name == "stream":
        return receiver, []

    previous = _stream_chain(receiver)
    if previous is None:
        return None
    source, operations = previous
    return source, [*operations, (method_name, arg)]


def _stream_item_name(source: str, ctx: TranslationContext) -> str:
    base = _stream_source_base_name(source)

    # Common collection variable names that are plurals (or singular-looking but used
    # for lists). The previous heuristic turned "status"->"statu", "address"->"addres",
    # "statuses"->"statuse", "classes"->"classe" etc. Use explicit map + safer stripping.
    plural_fixes = {
        "statuses": "status",
        "status": "status",
        "addresses": "address",
        "address": "address",
        "classes": "class",
        "class": "class",  # e.g. List<Class<?>>
        "entries": "entry",
        "interfaces": "interface",
        "boxes": "box",
        "types": "type",
        "cases": "case",
        "values": "value",
    }
    if base in plural_fixes:
        base = plural_fixes[base]
    elif base.endswith("ies") and len(base) > 3:
        base = f"{base[:-3]}y"
    elif base.endswith("es") and len(base) > 2:
        base = base[:-2]
    elif base.endswith("s") and len(base) > 1:
        base = base[:-1]

    if not base or len(base) < 2:
        base = "item"
    name = translate_field_name(base, snake_case=ctx.cfg.snake_case_fields)
    if not name.isidentifier():
        return "item"
    return name


def _stream_source_base_name(source: str) -> str:
    base = source.rsplit(".", 1)[-1].strip()
    while base.endswith("()"):
        base = base[:-2]
    if base.startswith("get_"):
        base = base[4:]
        if "_" in base:
            base = base.rsplit("_", 1)[-1]
    base = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in base)
    return base.strip("_")
