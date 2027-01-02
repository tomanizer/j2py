"""Method invocation and Java standard-library call shims."""

from __future__ import annotations

from dataclasses import dataclass

from j2py.parse.java_ast import JavaNode
from j2py.translate.comments import is_comment
from j2py.translate.diagnostics import TranslationContext
from j2py.translate.expr.access import (
    _checked_read,
    _is_value_operand,
    _unbox_argument,
    record_component_read,
)
from j2py.translate.expr.collection_calls import translate_collection_method_invocation
from j2py.translate.expr.facade import _ordered_expressions, _save_before, translate_expression
from j2py.translate.expr.jdk_calls import translate_jdk_instance_method_invocation
from j2py.translate.expr.static_calls import (
    translate_static_imported_method,
    translate_static_method_invocation,
)
from j2py.translate.framework_dispatch import translate_jdbc_template_method_invocation
from j2py.translate.java_types import declares_method, is_objects_hash_call
from j2py.translate.member_resolution import (
    inherited_method,
    java_type_shape_signature,
    resolve_unqualified_member,
    source_overload_target,
    static_import_method_fallback,
    wildcard_static_import_binding,
)
from j2py.translate.node_utils import first_child_by_type, unwrap_parens
from j2py.translate.rules.naming import (
    translate_attribute_method_name,
    translate_method_name,
)
from j2py.translate.rules.types import type_simple_name


@dataclass(frozen=True)
class _MethodInvocationParts:
    arg_nodes: list[JavaNode]
    arg_expressions: list[str]
    args: str
    forwarded_varargs: tuple[int, str] | None
    method_name: str
    receiver_nodes: list[JavaNode]
    raw_receiver: str


def _route_static_instance_collision_to_static(
    py_method: str,
    args: str,
    ctx: TranslationContext,
) -> bool:
    """Whether a receiverless collision call should dispatch to the static rename."""
    if py_method not in ctx.static_instance_static_aliases:
        return True
    if args:
        return True
    instance_zero = py_method in ctx.static_instance_instance_zero_arg_names
    static_zero = py_method in ctx.static_instance_static_zero_arg_names
    if static_zero and not instance_zero:
        return True
    if instance_zero and not static_zero:
        return False
    if static_zero and instance_zero:
        return not ctx.in_instance_method
    return False


def _translate_method_invocation(node: JavaNode, ctx: TranslationContext) -> str:
    from j2py.translate.stream.facade import _translate_stream_pipeline

    stream_pipeline = _translate_stream_pipeline(node, ctx)
    if stream_pipeline is not None:
        return stream_pipeline

    before_args = len(ctx.hoisted_pre_stmts)
    parts = _method_invocation_parts(node, ctx)
    if parts is None:
        ctx.diagnostics.record(node, supported=False, reason="malformed method invocation")
        return f"__j2py_todo__({node.text!r})"

    static_call = _translate_static_or_platform_method_invocation(node, parts, ctx)
    if static_call is not None:
        return static_call

    receiver = _receiver_expression(parts, ctx, before_args)
    overload_call = _translate_source_proven_overload_call(node, parts, receiver, ctx)
    if overload_call is not None:
        return overload_call

    special_call = _translate_receiver_special_method_invocation(node, parts, receiver, ctx)
    if special_call is not None:
        return special_call

    return _translate_generic_method_invocation(node, parts, receiver, ctx)


def _method_invocation_parts(
    node: JavaNode,
    ctx: TranslationContext,
) -> _MethodInvocationParts | None:
    args_node = first_child_by_type(node, "argument_list")

    named = node.named_children
    if args_node is None or len(named) < 2:
        return None

    arg_nodes = _argument_nodes(args_node)
    args_index = named.index(args_node)
    method_node = named[args_index - 1]
    method_name = method_node.text
    receiver_nodes = named[: args_index - 1]
    raw_receiver = receiver_nodes[0].text if receiver_nodes else ""
    arg_expressions = _ordered_expressions(arg_nodes, ctx, _translate_argument)
    # The nullable parameter of Objects.hashCode cannot be an unrelated
    # project method's null varargs array.
    if not (method_name == "hashCode" and len(arg_nodes) == 1 and is_objects_hash_call(node, ctx)):
        arg_expressions = _mark_null_varargs_array_arg(method_name, arg_nodes, arg_expressions, ctx)
    arg_expressions, forwarded_varargs = _spread_forwarded_varargs(
        node,
        arg_nodes,
        arg_expressions,
        ctx,
    )
    args = ", ".join(arg_expressions)

    return _MethodInvocationParts(
        arg_nodes=arg_nodes,
        arg_expressions=arg_expressions,
        args=args,
        forwarded_varargs=forwarded_varargs,
        method_name=method_name,
        receiver_nodes=receiver_nodes,
        raw_receiver=raw_receiver,
    )


def _mark_null_varargs_array_arg(
    method_name: str,
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    ctx: TranslationContext,
) -> list[str]:
    """Mark Java ``target(..., null)`` calls that pass a null varargs array."""
    if not arg_nodes:
        return arg_expressions
    target_signatures = ctx.class_method_params.get(method_name, ())
    if not target_signatures:
        return arg_expressions

    from j2py.translate.classes.model import ParameterInfo

    last_index = len(arg_nodes) - 1
    if unwrap_parens(arg_nodes[last_index]).type != "null_literal":
        return arg_expressions

    for signature in target_signatures:
        params = [param for param in signature if isinstance(param, ParameterInfo)]
        spread_index = next((i for i, param in enumerate(params) if param.is_spread), None)
        if spread_index == last_index:
            ctx.diagnostics.imports.need_line("from j2py_runtime import _j2py_null_varargs")
            marked = list(arg_expressions)
            marked[last_index] = "_j2py_null_varargs"
            return marked
    return arg_expressions


def _spread_forwarded_varargs(
    node: JavaNode,
    arg_nodes: list[JavaNode],
    arg_expressions: list[str],
    ctx: TranslationContext,
) -> tuple[list[str], tuple[int, str] | None]:
    """Preserve Java varargs forwarding when one varargs parameter is passed through.

    A Java body like ``target(value, delimiters)`` inside ``source(..., char... delimiters)``
    forwards the individual varargs elements to another varargs call. The translated
    Python method receives ``delimiters`` as a tuple, so the call site must use
    ``*delimiters`` unless the normalized value is ``None`` for an omitted Java varargs
    default.
    """
    if not ctx.spread_param_names or not arg_nodes:
        return arg_expressions, None

    method_name = node.child_by_field("name")
    target_name = method_name.text if method_name is not None else ""
    target_signatures = ctx.class_method_params.get(target_name, ())
    if not target_signatures or not any(
        any(param.is_spread for param in signature) for signature in target_signatures
    ):
        return arg_expressions, None

    forwarded = list(arg_expressions)
    forwarded_varargs: tuple[int, str] | None = None
    for index, (arg_node, arg_expression) in enumerate(
        zip(arg_nodes, arg_expressions, strict=True),
    ):
        inner = unwrap_parens(arg_node)
        if inner.type != "identifier" or inner.text not in ctx.spread_param_names:
            continue
        if not _argument_targets_spread_parameter(arg_node, index, target_signatures, ctx):
            continue
        forwarded[index] = arg_expression
        forwarded_varargs = (index, arg_expression)
    return forwarded, forwarded_varargs


def _argument_targets_spread_parameter(
    arg_node: JavaNode,
    index: int,
    target_signatures: tuple[tuple[object, ...], ...],
    ctx: TranslationContext,
) -> bool:
    from j2py.translate.classes.model import ParameterInfo
    from j2py.translate.java_types import java_expression_type

    inner = unwrap_parens(arg_node)
    arg_type = java_expression_type(arg_node, ctx) or ctx.variable_java_types.get(inner.text)
    for signature in target_signatures:
        params = [param for param in signature if isinstance(param, ParameterInfo)]
        spread_index = next((i for i, param in enumerate(params) if param.is_spread), None)
        if spread_index is None or index < spread_index:
            continue
        if index > spread_index:
            return True
        spread_type = params[spread_index].java_type
        if arg_type is None or arg_type == spread_type or arg_type.strip() == f"{spread_type}[]":
            return True
    return False


def _translate_static_or_platform_method_invocation(
    node: JavaNode,
    parts: _MethodInvocationParts,
    ctx: TranslationContext,
) -> str | None:
    if (
        not parts.receiver_nodes
        and ctx.in_instance_method
        and parts.method_name in {"getMessage", "getCause", "initCause"}
    ):
        py_method = translate_method_name(parts.method_name, snake_case=ctx.cfg.snake_case_methods)
        return f"self.{py_method}({parts.args})"

    if (
        not parts.receiver_nodes
        and parts.method_name == "values"
        and not parts.args
        and ctx.containing_class_name is not None
        and "values" not in ctx.class_methods
    ):
        enum_owner = ctx.name_resolver.bindings.file_type_paths.get(
            ctx.containing_class_name,
            ctx.containing_class_name,
        )
        return f"list({enum_owner})"

    if (
        not parts.receiver_nodes
        and parts.method_name == "getClass"
        and not parts.arg_nodes
        and ctx.in_instance_method
        and _is_value_operand(node)
    ):
        return _checked_read(node, "_j2py_get_class", ["self"], ctx)

    if not parts.receiver_nodes and parts.method_name == "hashCode":
        arity = len(parts.arg_nodes)
        declared = declares_method("hashCode", ctx.containing_class_name, arity, ctx)
        if declared and arity == 0 and ctx.in_instance_method:
            # Object.hashCode() is virtual even beside an inherited static overload.
            method = translate_method_name("hashCode", snake_case=ctx.cfg.snake_case_methods)
            return f"self.{method}()"
        if declared:
            return None
        if arity == 0 and declared is None and ctx.in_instance_method:
            ctx.diagnostics.warn(node, reason="verify inherited hashCode dispatch")
            args = ["self"] if ctx.cfg.snake_case_methods else ["self", "snake_case=False"]
            return _checked_read(node, "_j2py_hash_code", args, ctx)
        if arity == 0 or declared is None:
            ctx.diagnostics.record(
                node, supported=False, reason="hashCode requires a declared project method"
            )
            return None
        if arity == 1 and is_objects_hash_call(node, ctx):
            ctx.diagnostics.warn(
                node,
                reason="inherited Object.hashCode() can hide this static import in Java",
            )
            return translate_static_method_invocation(
                node,
                raw_receiver="java.util.Objects",
                method_name=parts.method_name,
                arg_nodes=parts.arg_nodes,
                args=parts.arg_expressions,
                ctx=ctx,
            )

    # A declared method takes precedence over a known import. For an
    # unresolved wildcard, keep the existing call-site review diagnostic.
    local_method = not parts.receiver_nodes and (
        resolve_unqualified_member(parts.method_name, ctx) is not None
        or inherited_method(node, parts.method_name, ctx) == "instance"
    )
    if not parts.receiver_nodes and parts.method_name in ctx.static_method_imports:
        if local_method:
            return None
        static_call = translate_static_imported_method(
            node,
            imported_name=ctx.static_method_imports[parts.method_name],
            binding=ctx.static_member_bindings.get(parts.method_name),
            arg_nodes=parts.arg_nodes,
            args=parts.arg_expressions,
            ctx=ctx,
        )
        if static_call is not None:
            return static_call

    if not parts.receiver_nodes and ctx.wildcard_static_imports:
        for owner in ctx.wildcard_static_imports.values():
            binding = wildcard_static_import_binding(owner, parts.method_name, ctx, kind="method")
            if binding is None:
                continue
            if local_method:
                return None
            static_call = translate_static_imported_method(
                node,
                imported_name=f"{binding.owner}.{binding.member}",
                binding=binding,
                arg_nodes=parts.arg_nodes,
                args=parts.arg_expressions,
                ctx=ctx,
            )
            if static_call is not None:
                return static_call
    if not parts.receiver_nodes:
        owner_path = ctx.name_resolver.bindings.wildcard_static_method_owners.get(parts.method_name)
        if owner_path is not None:
            if local_method:
                return None
            py_method = translate_method_name(
                parts.method_name, snake_case=ctx.cfg.snake_case_methods
            )
            return f"{owner_path}.{py_method}({parts.args})"

    if not parts.receiver_nodes and ctx.wildcard_static_imports:
        ctx.diagnostics.warn(
            node,
            reason=(
                f"wildcard static import could not resolve member {parts.method_name}; "
                "verify unqualified call"
            ),
            category="wildcard_static_import_unresolved",
            facts={
                "member": parts.method_name,
                "owners": ",".join(sorted(ctx.wildcard_static_imports.values())),
            },
        )

    static_call = translate_static_method_invocation(
        node,
        raw_receiver=parts.raw_receiver,
        method_name=parts.method_name,
        arg_nodes=parts.arg_nodes,
        args=parts.arg_expressions,
        ctx=ctx,
    )
    if static_call is not None:
        return static_call

    if parts.raw_receiver == "System.out" and parts.method_name == "println":
        return f"print({parts.args})"

    return None


def _receiver_expression(
    parts: _MethodInvocationParts, ctx: TranslationContext, before_args: int
) -> str:
    if not parts.receiver_nodes:
        return ""
    # The router translates arguments first to recognise static calls. At run time
    # an instance receiver (including its own updates) comes before every argument.
    pending = ctx.hoisted_pre_stmts
    if len(pending) == before_args:
        return translate_expression(parts.receiver_nodes[0], ctx)
    arg_statements = pending[before_args:]
    del pending[before_args:]
    receiver = translate_expression(parts.receiver_nodes[0], ctx)
    if receiver not in {"self", ctx.containing_class_name}:
        receiver = _save_before(receiver, ctx, len(pending))
    pending.extend(arg_statements)
    return receiver


def _translate_receiver_special_method_invocation(
    node: JavaNode,
    parts: _MethodInvocationParts,
    receiver: str,
    ctx: TranslationContext,
) -> str | None:
    if not receiver:
        return None

    if not parts.arg_nodes and (java_type := ctx.variable_java_types.get(parts.raw_receiver)):
        bindings = ctx.name_resolver.bindings
        declaration = bindings.declared_classes.get(
            bindings.concrete_type_paths.get(java_type, java_type)
        )
        if declaration is not None and declaration.is_record:
            field = record_component_read(node, declaration, parts.method_name, receiver, ctx)
            if field is not None:
                return field

    jdbc_call = translate_jdbc_template_method_invocation(
        node,
        method_name=parts.method_name,
        receiver=receiver,
        receiver_nodes=parts.receiver_nodes,
        arg_nodes=parts.arg_nodes,
        arg_expressions=parts.arg_expressions,
        ctx=ctx,
    )
    if jdbc_call is not None:
        return jdbc_call

    collection_call = translate_collection_method_invocation(
        node,
        method_name=parts.method_name,
        receiver=receiver,
        receiver_nodes=parts.receiver_nodes,
        raw_receiver=parts.raw_receiver,
        arg_nodes=parts.arg_nodes,
        arg_expressions=parts.arg_expressions,
        args=parts.args,
        ctx=ctx,
    )
    if collection_call is not None:
        return collection_call

    jdk_instance_call = translate_jdk_instance_method_invocation(
        node,
        method_name=parts.method_name,
        receiver=receiver,
        raw_receiver=parts.raw_receiver,
        receiver_nodes=parts.receiver_nodes,
        arg_nodes=parts.arg_nodes,
        arg_expressions=parts.arg_expressions,
        args=parts.args,
        ctx=ctx,
    )
    if jdk_instance_call is not None:
        return jdk_instance_call
    return None


def _translate_source_proven_overload_call(
    node: JavaNode,
    parts: _MethodInvocationParts,
    receiver: str,
    ctx: TranslationContext,
) -> str | None:
    targets = ctx.overload_call_targets.get(parts.method_name)
    if not targets:
        return None

    from j2py.translate.java_types import java_expression_type

    java_types = [java_expression_type(arg, ctx) for arg in parts.arg_nodes]
    if any(java_type is None for java_type in java_types):
        ctx.diagnostics.warn(
            node,
            reason=f"overload call {parts.method_name} lacks source Java argument types",
            category="overload_erasure_collision",
            facts={"method": parts.method_name},
        )
        return None
    argument_types = [java_type or "Object" for java_type in java_types]
    match = source_overload_target(targets, argument_types, ctx.cfg)
    if match is None:
        ctx.diagnostics.warn(
            node,
            reason=f"overload call {parts.method_name} did not match one body-backed branch",
            category="overload_erasure_collision",
            facts={
                "method": parts.method_name,
                "java_shapes": "|".join(java_type_shape_signature(argument_types, ctx.cfg)),
            },
        )
        return None

    target, unbox = match
    if receiver and not _receiver_is_current_overload_owner(parts, receiver, ctx):
        return None
    if target.is_static:
        owner = receiver or ctx.containing_class_name
    else:
        owner = receiver or ("self" if ctx.in_instance_method else None)
    if not owner:
        return None
    callable_expr = f"{owner}.{target.helper_name}"
    forwarded = _render_forwarded_varargs_call(callable_expr, parts)
    args = _unbox_argument(node, parts.args, argument_types[0], ctx) if unbox else parts.args
    return forwarded or f"{callable_expr}({args})"


def _receiver_is_current_overload_owner(
    parts: _MethodInvocationParts,
    receiver: str,
    ctx: TranslationContext,
) -> bool:
    """Whether a receiver can use helpers emitted on the current class."""
    if not ctx.containing_class_name:
        return False
    if receiver in {"self", ctx.containing_class_name}:
        return True
    if parts.raw_receiver in {"this", ctx.containing_class_name}:
        return True
    if not parts.receiver_nodes:
        return True

    from j2py.translate.java_types import java_expression_type

    receiver_type = java_expression_type(parts.receiver_nodes[0], ctx)
    if receiver_type is None:
        ctx.diagnostics.warn(
            parts.receiver_nodes[0],
            reason=(
                f"overload call {parts.method_name} receiver type is unknown; "
                "leaving normal receiver dispatch"
            ),
            category="missing_receiver_type",
            facts={"method": parts.method_name, "receiver": parts.raw_receiver or receiver},
        )
        return False
    return type_simple_name(receiver_type) == ctx.containing_class_name


def _translate_generic_method_invocation(
    node: JavaNode,
    parts: _MethodInvocationParts,
    receiver: str,
    ctx: TranslationContext,
) -> str:
    if receiver in {"self", ""}:
        py_method = translate_method_name(
            parts.method_name,
            snake_case=ctx.cfg.snake_case_methods,
        )
        dispatched = _translate_unqualified_dispatch(node, parts, receiver, py_method, ctx)
        if dispatched is not None:
            return dispatched
    else:
        py_method = _translate_receiver_method_name(parts, ctx)

    if receiver:
        forwarded = _render_forwarded_varargs_call(f"{receiver}.{py_method}", parts)
        if forwarded is not None:
            return forwarded
        return f"{receiver}.{py_method}({parts.args})"
    if ctx.in_instance_method and py_method in ctx.class_methods:
        forwarded = _render_forwarded_varargs_call(f"self.{py_method}", parts)
        if forwarded is not None:
            return forwarded
        return f"self.{py_method}({parts.args})"
    callable_expr = py_method
    if not receiver:
        callable_expr = _inherited_callable(node, parts.method_name, py_method, ctx)
    forwarded = _render_forwarded_varargs_call(callable_expr, parts)
    if forwarded is not None:
        return forwarded
    return f"{callable_expr}({parts.args})"


def _inherited_callable(
    node: JavaNode,
    method_name: str,
    py_method: str,
    ctx: TranslationContext,
) -> str:
    """Add the receiver that Java leaves out when it calls an inherited method."""
    found = inherited_method(node, method_name, ctx)
    if found == "unknown":
        ctx.diagnostics.warn(
            node,
            reason=f"verify that a supertype from another file declares {method_name}",
        )
    if found == "ambiguous":
        _warn_about_overload_kind(node, method_name, ctx)
    if found in {"instance", "ambiguous", "unknown"} and ctx.in_instance_method:
        return f"self.{py_method}"
    if found == "unknown" and ctx.containing_class_name:
        owner = ctx.containing_class_name
        return f"{ctx.name_resolver.bindings.file_type_paths.get(owner, owner)}.{py_method}"
    return py_method


def _warn_about_overload_kind(node: JavaNode, method_name: str, ctx: TranslationContext) -> None:
    ctx.diagnostics.warn(
        node, reason=f"verify the choice between a static and an instance method {method_name}"
    )


def _render_forwarded_varargs_call(
    callable_expr: str,
    parts: _MethodInvocationParts,
) -> str | None:
    if parts.forwarded_varargs is None:
        return None
    index, arg_expression = parts.forwarded_varargs
    if index != len(parts.arg_expressions) - 1:
        return None
    prefix = ", ".join(parts.arg_expressions[:index])
    without_forward = f"{callable_expr}({prefix})" if prefix else f"{callable_expr}()"
    with_forward_args = f"{prefix}, {arg_expression}" if prefix else arg_expression
    return (
        f"({without_forward} if {arg_expression} is None else {callable_expr}({with_forward_args}))"
    )


def _translate_unqualified_dispatch(
    node: JavaNode,
    parts: _MethodInvocationParts,
    receiver: str,
    py_method: str,
    ctx: TranslationContext,
) -> str | None:
    if receiver:
        return None

    static_py_method = ctx.static_instance_static_aliases.get(py_method, py_method)
    if (
        static_py_method in ctx.class_static_methods
        and ctx.containing_class_name
        and _route_static_instance_collision_to_static(py_method, parts.args, ctx)
    ):
        owner = ctx.name_resolver.bindings.file_type_paths.get(
            ctx.containing_class_name,
            ctx.containing_class_name,
        )
        callable_expr = f"{owner}.{static_py_method}"
        forwarded = _render_forwarded_varargs_call(callable_expr, parts)
        return forwarded or f"{callable_expr}({parts.args})"

    enclosing_class = ctx.enclosing_static_dispatch.get(py_method)
    if enclosing_class and ctx.in_instance_method:
        found = inherited_method(node, parts.method_name, ctx)
        if found == "instance":
            return None  # An inherited method hides a method of the enclosing class.
        if found == "ambiguous":
            _warn_about_overload_kind(node, parts.method_name, ctx)
    if enclosing_class and _route_static_instance_collision_to_static(
        py_method,
        parts.args,
        ctx,
    ):
        owner = ctx.name_resolver.bindings.file_type_paths.get(enclosing_class, enclosing_class)
        return f"{owner}.{static_py_method}({parts.args})"

    if parts.method_name in ctx.self_dispatch_methods and ctx.in_instance_method:
        return f"self.{py_method}({parts.args})"

    if (
        parts.method_name in ctx.static_dispatch_methods
        and ctx.static_dispatch_class_name
        and _route_static_instance_collision_to_static(py_method, parts.args, ctx)
    ):
        callable_expr = f"{ctx.static_dispatch_class_name}.{static_py_method}"
        forwarded = _render_forwarded_varargs_call(callable_expr, parts)
        return forwarded or f"{callable_expr}({parts.args})"

    binding = resolve_unqualified_member(parts.method_name, ctx, kind="method")
    if binding is not None:
        if (
            binding.python_owner == ctx.containing_class_name
            and not _route_static_instance_collision_to_static(py_method, parts.args, ctx)
        ):
            return None
        if binding.python_owner:
            owner = ctx.name_resolver.bindings.file_type_paths.get(
                binding.python_owner,
                binding.python_owner,
            )
            callable_expr = f"{owner}.{binding.python_member}"
            forwarded = _render_forwarded_varargs_call(callable_expr, parts)
            if forwarded is not None:
                return forwarded
            return f"{callable_expr}({parts.args})"
        return static_import_method_fallback(binding, parts.arg_expressions, ctx.cfg)

    return None


def _translate_receiver_method_name(
    parts: _MethodInvocationParts,
    ctx: TranslationContext,
) -> str:
    if parts.receiver_nodes and _receiver_is_declared_type(parts.receiver_nodes[0], ctx):
        return translate_method_name(
            parts.method_name,
            snake_case=ctx.cfg.snake_case_methods,
        )
    return translate_attribute_method_name(
        parts.method_name,
        snake_case=ctx.cfg.snake_case_methods,
    )


def _receiver_is_declared_type(node: JavaNode, ctx: TranslationContext) -> bool:
    from j2py.translate.expr.types import _expression_py_type

    receiver_type = _expression_py_type(node, ctx)
    if receiver_type is None:
        return False
    simple = type_simple_name(receiver_type)
    if ctx.containing_class_name in {simple, receiver_type}:
        return True
    return simple in ctx.declared_type_fields or receiver_type in ctx.declared_type_fields


def _argument_nodes(args_node: JavaNode) -> list[JavaNode]:
    return [child for child in args_node.named_children if not is_comment(child)]


_ASSIGN_OR_UPDATE = frozenset({"assignment_expression", "update_expression"})


def _translate_argument(node: JavaNode, ctx: TranslationContext) -> str:
    inner = unwrap_parens(node)
    if inner.type in _ASSIGN_OR_UPDATE:
        from j2py.translate.expr.ops import _desugar_embedded_assign

        return _desugar_embedded_assign(inner, ctx)
    return translate_expression(node, ctx)
