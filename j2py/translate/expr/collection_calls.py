"""Collection-like Java method call lowering helpers."""

from __future__ import annotations

from j2py.parse.java_ast import JavaNode
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.access import _checked_read
from j2py.translate.java_types import container_owner, java_type_of_value
from j2py.translate.member_resolution import java_type_shape_of_value
from j2py.translate.rules.types import (
    is_api_get_receiver_type,
    is_indexed_predicate_get_receiver_java_type,
    is_indexed_predicate_get_receiver_type,
    is_list_like_java_type,
    is_map_like_type,
)

_MAP_RECEIVER_EVIDENCE_METHODS = {"containsKey", "containsValue", "entrySet", "keySet"}
_NULL_REJECTING_MAPS = frozenset({"Hashtable", "Properties"})
_JDK_DICT_MAPS = _NULL_REJECTING_MAPS | {"Map", "HashMap", "LinkedHashMap", "TreeMap"}


def translate_collection_method_invocation(
    node: JavaNode,
    *,
    method_name: str,
    receiver: str,
    receiver_nodes: list[JavaNode],
    raw_receiver: str,
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    if method_name in _MAP_RECEIVER_EVIDENCE_METHODS and receiver:
        _remember_map_like_receiver(raw_receiver, ctx)

    if method_name == "add" and receiver:
        from j2py.translate.expr.types import _expression_py_type, _is_list_type

        receiver_type = _expression_py_type(receiver_nodes[0], ctx) if receiver_nodes else None
        if receiver_type is not None and _is_list_type(receiver_type):
            return f"{receiver}.append({args})"

    if method_name == "put" and receiver_nodes and len(arg_nodes) == 2:
        return _translate_map_put(node, receiver, receiver_nodes[0], arg_expressions, ctx)

    if method_name == "get" and receiver and args:
        return _translate_get_invocation(
            node,
            receiver=receiver,
            receiver_nodes=receiver_nodes,
            raw_receiver=raw_receiver,
            arg_nodes=arg_nodes,
            arg_expressions=arg_expressions,
            args=args,
            ctx=ctx,
        )

    return None


def _translate_map_put(
    node: JavaNode,
    receiver: str,
    receiver_node: JavaNode,
    arg_expressions: list[str],
    ctx: TranslationContext,
) -> str | None:
    owner = container_owner(receiver_node, ctx)
    if owner is None or not _is_dict_backed_map(owner, ctx):
        return None
    package, _, simple = owner.rpartition(".")
    operands = [receiver, *arg_expressions]
    if package == "java.util" and simple in _NULL_REJECTING_MAPS:
        operands.append("allow_null=False")
    elif package == "java.util" and simple == "TreeMap":
        ctx.diagnostics.warn(
            node, reason="verify sorted order and null keys of a TreeMap held in a dict"
        )
    return _checked_read(node, "_j2py_map_put", operands, ctx)


def _is_dict_backed_map(owner: str, ctx: TranslationContext) -> bool:
    """Whether this class becomes a plain dict, rather than a project type of that name."""
    package, _, simple = owner.rpartition(".")
    if ctx.cfg.collection_map.get(simple) != "dict":
        return False
    bindings = ctx.name_resolver.bindings
    if owner in bindings.declared_classes or owner in bindings.compilation_unit_types:
        return False
    return package in {"", "java.util"} or simple not in _JDK_DICT_MAPS


def _translate_get_invocation(
    node: JavaNode,
    *,
    receiver: str,
    receiver_nodes: list[JavaNode],
    raw_receiver: str,
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    args: str,
    ctx: TranslationContext,
) -> str:
    if len(arg_expressions) != 1:
        return f"{receiver}.get({args})"

    if receiver_nodes and receiver_nodes[0].type == "super":
        return f"{receiver}.get({args})"

    if receiver_nodes and _receiver_get_method_would_collide(receiver_nodes[0], ctx):
        return f"{receiver}.get({args})"

    if _is_remembered_map_like_receiver(raw_receiver, ctx):
        return f"{receiver}.get({args})"

    typed_result = _translate_typed_get_invocation(receiver, receiver_nodes, args, ctx)
    if typed_result is not None:
        return typed_result

    if raw_receiver.split(".")[-1][:1].isupper():
        return f"{receiver}.get({args})"
    receiver_shape = java_type_shape_of_value(receiver_nodes[0], ctx) if receiver_nodes else None
    ctx.diagnostics.record(
        node,
        supported=False,
        reason="ambiguous get invocation requires receiver collection type",
        category="missing_receiver_type" if receiver_shape is None else "opaque_receiver_shape",
        facts={
            "receiver": raw_receiver,
            **({"shape": receiver_shape.raw} if receiver_shape is not None else {}),
        },
    )
    return f"{receiver}.get({args})"


def _remember_map_like_receiver(raw_receiver: str, ctx: TranslationContext) -> None:
    if not raw_receiver:
        return
    ctx.map_like_receiver_names.add(raw_receiver)
    ctx.map_like_receiver_names.add(raw_receiver.rsplit(".", 1)[-1])


def _is_remembered_map_like_receiver(raw_receiver: str, ctx: TranslationContext) -> bool:
    if not raw_receiver:
        return False
    return (
        raw_receiver in ctx.map_like_receiver_names
        or raw_receiver.rsplit(".", 1)[-1] in ctx.map_like_receiver_names
    )


def _receiver_get_method_would_collide(
    receiver_node: JavaNode,
    ctx: TranslationContext,
) -> bool:
    from j2py.translate.expr.types import _is_this_receiver

    return (
        receiver_node.type in {"this", "field_access"}
        and "get" in ctx.class_method_return_types
        and _is_this_receiver(receiver_node)
    )


def _translate_typed_get_invocation(
    receiver: str,
    receiver_nodes: list[JavaNode],
    args: str,
    ctx: TranslationContext,
) -> str | None:
    from j2py.translate.expr.types import _expression_py_type, _is_list_type

    receiver_type = _expression_py_type(receiver_nodes[0], ctx) if receiver_nodes else None
    if receiver_type is not None and _is_list_type(receiver_type):
        return f"{receiver}[{args}]"
    if receiver_type is not None and is_map_like_type(receiver_type):
        return f"{receiver}.get({args})"
    if receiver_type is not None and is_api_get_receiver_type(receiver_type):
        return f"{receiver}.get({args})"
    if receiver_type is not None and is_indexed_predicate_get_receiver_type(receiver_type):
        return f"{receiver}.get({args})"
    if receiver_nodes:
        java_receiver_type = java_type_of_value(receiver_nodes[0], ctx)
        if java_receiver_type is not None and is_indexed_predicate_get_receiver_java_type(
            java_receiver_type,
        ):
            return f"{receiver}.get({args})"
        if java_receiver_type is not None and is_list_like_java_type(java_receiver_type):
            return f"{receiver}[{args}]"
    return None
