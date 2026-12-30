"""Behavioral tests for the vendored runtime overload dispatcher (ADR 0009)."""

from __future__ import annotations

import gc
import re
import threading
import time
from collections.abc import Callable

import pytest

from j2py.translate.runtime import (
    EnumSet,
    RuntimeException,
    StringBuilder,
    __j2py_todo__,
    _j2py_arraycopy,
    _j2py_decode_int,
    _j2py_idiv,
    _j2py_long_hash_code,
    _j2py_monitor,
    _j2py_string_from_value,
    _j2py_string_join,
    _j2py_string_value,
    overloaded,
)
from j2py.translate.runtime.j2py_runtime import (
    _j2py_index_of,
    _j2py_monitor_registry,
    _j2py_utf16_compare,
)


def test_utf16_search_only_accepts_matches_at_unit_boundaries() -> None:
    # The first two units contain 78 00 at an odd byte offset.
    assert _j2py_index_of("\u7800\u0100", "x") == -1
    assert _j2py_index_of("\u7800\u0100x", "x") == 2
    assert _j2py_index_of("a😀", 0xDE00) == 2
    assert _j2py_index_of("a😀", 0x1F600) == 1
    assert _j2py_index_of("a😀", -1) == -1
    assert _j2py_index_of("a😀", 0x110000) == -1
    assert _j2py_index_of("a😀", "", 99) == 3
    assert _j2py_index_of("x" * 100, "x", "a") == 97
    with pytest.raises(LookupError):
        _j2py_index_of("abc", "a", None, null_error=LookupError)
    with pytest.raises(LookupError):
        _j2py_index_of(None, "x", null_error=LookupError)
    with pytest.raises(LookupError):
        _j2py_index_of("x", None, null_error=LookupError)


def test_utf16_comparator_uses_first_different_unit_then_length() -> None:
    assert _j2py_utf16_compare("😀", "\ue000") == -1987
    assert _j2py_utf16_compare("alpha", "zeta") == -25
    assert _j2py_utf16_compare("prefix😀", "prefix") == 2
    assert _j2py_utf16_compare("\ud83d\ude00", "😀") == 0
    assert _j2py_utf16_compare("\ud800", "\ud801") == -1
    with pytest.raises(ValueError):
        _j2py_utf16_compare("text", None, null_error=ValueError)


def test_idiv_truncates_toward_zero() -> None:
    assert _j2py_idiv(20, 6) == 3
    assert _j2py_idiv(-20, 6) == -3
    assert _j2py_idiv(20, -6) == -3
    assert _j2py_idiv(-20, -6) == 3


def test_idiv_rejects_zero_divisor() -> None:
    with pytest.raises(ZeroDivisionError):
        _j2py_idiv(1, 0)


def test_string_builder_runtime_helper_matches_common_append_patterns() -> None:
    builder = StringBuilder(16)

    assert builder.append("ab").append(["c", "d"]).append(None).append("wxyz", 1, 3) is builder
    assert str(builder) == "abcdnullxy"


def test_enum_set_runtime_helper_preserves_ordinal_order_and_java_repr() -> None:
    import enum

    class Color(enum.Enum):
        RED = "RED"
        GREEN = "GREEN"
        BLUE = "BLUE"

    # Construction order must not affect iteration order: EnumSet iterates in
    # the enum's ordinal (declaration) order, matching Java.
    of_set = EnumSet.of(Color.BLUE, Color.RED)
    assert [member.name for member in of_set] == ["RED", "BLUE"]
    # Java EnumSet.toString renders bare names in brackets.
    assert str(of_set) == "[RED, BLUE]"

    assert str(EnumSet.all_of(Color)) == "[RED, GREEN, BLUE]"
    assert str(EnumSet.none_of(Color)) == "[]"
    assert str(EnumSet.complement_of(EnumSet.of(Color.GREEN))) == "[RED, BLUE]"
    assert str(EnumSet.range(Color.RED, Color.GREEN)) == "[RED, GREEN]"
    assert str(EnumSet.copy_of([Color.BLUE, Color.RED])) == "[RED, BLUE]"

    # Set semantics still hold (membership, length, dedup, set operators).
    assert Color.RED in of_set
    assert len(EnumSet.of(Color.RED, Color.RED)) == 1
    assert str(EnumSet.of(Color.RED) | EnumSet.of(Color.BLUE)) == "[RED, BLUE]"

    empty = EnumSet.none_of(Color)
    copied = EnumSet.copy_of(empty)
    assert copied._enum_cls is Color
    assert str(copied) == "[]"

    with pytest.raises(TypeError, match="Cannot add str to EnumSet of Color"):
        EnumSet.of(Color.RED).add("RED")

    class Size(enum.Enum):
        SMALL = "SMALL"

    with pytest.raises(TypeError, match="same Enum type"):
        EnumSet.range(Color.RED, Size.SMALL)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="from_member ordinal"):
        EnumSet.range(Color.BLUE, Color.RED)


def test_arraycopy_runtime_helper_handles_overlapping_ranges() -> None:
    values = ["a", "b", "c", "d"]

    _j2py_arraycopy(values, 0, values, 1, 3)

    assert values == ["a", "a", "b", "c"]
    with pytest.raises(IndexError):
        _j2py_arraycopy(values, -1, values, 0, 1)
    with pytest.raises(IndexError):
        _j2py_arraycopy(values, 0, values, 3, 2)


def test_long_hash_code_runtime_helper_matches_java_contract() -> None:
    assert _j2py_long_hash_code(0) == 0
    assert _j2py_long_hash_code(1) == 1
    assert _j2py_long_hash_code(0x0000000100000000) == 1
    assert _j2py_long_hash_code(-1) == 0


def test_decode_int_runtime_helper_matches_java_prefixes() -> None:
    assert _j2py_decode_int("42") == 42
    assert _j2py_decode_int("-42") == -42
    assert _j2py_decode_int("0xFF") == 255
    assert _j2py_decode_int("#1A") == 26
    assert _j2py_decode_int("077") == 63
    for invalid in [" 123", "--1", "+-1", "0x-1", "#-1", "1_2"]:
        with pytest.raises(ValueError):
            _j2py_decode_int(invalid)


def test_string_from_value_runtime_helper_handles_common_constructors() -> None:
    assert _j2py_string_from_value(["a", "b"]) == "ab"
    assert _j2py_string_from_value([65, 66]) == "AB"
    assert _j2py_string_from_value(StringBuilder().append(["x", "y"])) == "xy"
    assert _j2py_string_from_value("already") == "already"


def test_string_value_runtime_helper_matches_java_null_text() -> None:
    assert _j2py_string_value(None) == "null"
    assert _j2py_string_value(True) == "true"
    assert _j2py_string_value(False) == "false"
    assert _j2py_string_value(["a", "b"]) == "ab"
    assert _j2py_string_value("already") == "already"
    assert _j2py_string_value(5) == "5"


def test_string_join_runtime_helper_treats_single_string_as_one_element() -> None:
    assert _j2py_string_join("-", "abc") == "abc"
    assert _j2py_string_join("-", ["a", "b", "c"]) == "a-b-c"
    assert _j2py_string_join("-", (["a", "b", "c"],)) == "a-b-c"


def test_runtime_exception_exposes_throwable_get_message() -> None:
    exc = RuntimeException("boom")

    assert isinstance(exc, Exception)
    assert exc.get_message() == "boom"
    assert RuntimeException().get_message() == ""
    assert RuntimeException("message", ValueError("cause")).get_message() == "message"


class TypeReference:
    def __init__(self, name: str) -> None:
        self.name = name


class MemberCategory:
    pass


class Base:
    pass


class Derived(Base):
    pass


def test_dispatch_picks_overload_by_argument_type() -> None:
    class Hints:
        @overloaded
        def register_type(self, type: TypeReference, type_hint: Callable[[str], None]) -> str:
            return "reference+consumer"

        @overloaded  # noqa: F811
        def register_type(self, type: type, *categories: MemberCategory) -> str:  # noqa: F811
            return f"class+{len(categories)}"

    hints = Hints()
    assert hints.register_type(TypeReference("X"), lambda value: None) == "reference+consumer"
    assert hints.register_type(str, MemberCategory(), MemberCategory()) == "class+2"
    assert hints.register_type(str) == "class+0"


def test_dispatch_rejects_unmatched_arguments_with_type_error() -> None:
    class Single:
        @overloaded
        def accept(self, value: str) -> str:
            return value

    with pytest.raises(TypeError, match="no overload"):
        Single().accept(3.5)


def test_exact_type_match_beats_subclass_match() -> None:
    """Annotations resolve against module globals, as in translated output."""

    class Visitor:
        @overloaded
        def visit(self, node: Base) -> str:
            return "base"

        @overloaded  # noqa: F811
        def visit(self, node: Derived) -> str:  # noqa: F811
            return "derived"

    assert Visitor().visit(Derived()) == "derived"
    assert Visitor().visit(Base()) == "base"


def test_unresolvable_annotation_is_wildcard_and_loses_to_real_match() -> None:
    class Sink:
        @overloaded
        def put(self, value: UnknownJavaType) -> str:  # noqa: F821
            return "wildcard"

        @overloaded  # noqa: F811
        def put(self, value: int) -> str:  # noqa: F811
            return "int"

    assert Sink().put(3) == "int"
    assert Sink().put(object()) == "wildcard"


def test_arity_distinguishes_overloads() -> None:
    class Pad:
        @overloaded
        def pad(self, value: str) -> str:
            return self.pad(value, " ")

        @overloaded  # noqa: F811
        def pad(self, value: str, fill: str) -> str:  # noqa: F811
            return value + fill

    assert Pad().pad("a", "-") == "a-"
    assert Pad().pad("a") == "a "


def test_staticmethod_dispatch_does_not_bind_instance_receiver() -> None:
    class Names:
        @staticmethod
        @overloaded
        def get(value: object) -> str:
            return "object"

        @staticmethod
        @overloaded  # noqa: F811
        def get(value: str) -> str:  # noqa: F811
            return value

    assert Names.get(object()) == "object"
    assert Names.get("name") == "name"
    assert Names().get("name") == "name"


def test_constructor_dispatch_supports_delegation_via_self_init() -> None:
    class Context:
        @overloaded
        def __init__(self, name: str, files: list[str]) -> None:
            self.__init__(name, files, {"hints": True})

        @overloaded  # noqa: F811
        def __init__(self, name: str, files: list[str], hints: dict[str, bool]) -> None:  # noqa: F811
            self.name = name
            self.files = files
            self.hints = hints

        @overloaded  # noqa: F811
        def __init__(self, existing: Context, feature: str) -> None:  # noqa: F811
            self.name = existing.name + feature
            self.files = existing.files
            self.hints = existing.hints

    context = Context("base", ["a.py"])
    assert context.hints == {"hints": True}
    copy = Context(context, "-fork")
    assert copy.name == "base-fork"
    assert copy.files == ["a.py"]


def test_union_annotations_match_any_member() -> None:
    class Add:
        @overloaded
        def add(self, left: int | float, right: int | float) -> int | float:
            return left + right

        @overloaded  # noqa: F811
        def add(self, left: str, right: str) -> str:  # noqa: F811
            return left + right

    assert Add().add(1, 2.0) == 3.0
    assert Add().add("a", "b") == "ab"


def test_int_arguments_match_float_annotations_as_numeric_promotion() -> None:
    class Numeric:
        @overloaded
        def accept(self, value: float) -> str:
            return "float"

        @overloaded  # noqa: F811
        def accept(self, value: str) -> str:  # noqa: F811
            return "str"

    assert Numeric().accept(1) == "float"


def test_callable_union_keeps_callable_check() -> None:
    class MaybeCallback:
        @overloaded
        def accept(self, value: Callable[[str], None] | None) -> str:
            return "callback"

    maybe = MaybeCallback()
    assert maybe.accept(lambda value: None) == "callback"
    assert maybe.accept(None) == "callback"
    with pytest.raises(TypeError, match="no overload"):
        maybe.accept(object())


def test_indistinguishable_runtime_types_raise_instead_of_misdispatching() -> None:
    class Tie:
        @overloaded
        def pick(self, value: Erased[int]) -> str:  # noqa: F821
            return "first"

        @overloaded  # noqa: F811
        def pick(self, value: Erased[str]) -> str:  # noqa: F811, F821
            return "second"

    with pytest.raises(TypeError, match="ambiguous overload"):
        Tie().pick(object())


def test_j2py_todo_raises_not_implemented_error() -> None:
    with pytest.raises(NotImplementedError, match="untranslated Java construct"):
        __j2py_todo__("new int[rows][cols]")


def test_j2py_todo_includes_java_source_in_message() -> None:
    snippet = "someComplexExpression()"
    with pytest.raises(NotImplementedError, match=re.escape(snippet)):
        __j2py_todo__(snippet)


class _JavaObj:
    """Stand-in for a translated Java object: user-defined, so weakly referenceable."""


def test_j2py_monitor_is_a_context_manager() -> None:
    with _j2py_monitor(_JavaObj()):
        pass  # must not raise


def test_j2py_monitor_same_object_same_lock() -> None:
    obj = _JavaObj()
    m1 = _j2py_monitor(obj)
    m2 = _j2py_monitor(obj)
    assert m1._lock is m2._lock


def test_j2py_monitor_different_objects_different_locks() -> None:
    a, b = _JavaObj(), _JavaObj()
    assert _j2py_monitor(a)._lock is not _j2py_monitor(b)._lock


def test_j2py_monitor_is_reentrant() -> None:
    obj = _JavaObj()
    with _j2py_monitor(obj), _j2py_monitor(obj):  # must not deadlock — uses RLock
        pass


def test_j2py_monitor_blocks_concurrent_access() -> None:
    obj = _JavaObj()
    results: list[str] = []

    def writer(tag: str) -> None:
        with _j2py_monitor(obj):
            results.append(f"{tag}:enter")
            results.append(f"{tag}:exit")

    t1 = threading.Thread(target=writer, args=("A",))
    t2 = threading.Thread(target=writer, args=("B",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # Lock must prevent interleaving: each thread's enter/exit must be adjacent
    assert results.index("A:enter") + 1 == results.index("A:exit")
    assert results.index("B:enter") + 1 == results.index("B:exit")


class _ValueObj:
    """Distinct instances that compare equal — mirrors a translated Java value object."""

    def __init__(self, v: int) -> None:
        self.v = v

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _ValueObj) and self.v == other.v

    def __hash__(self) -> int:
        return hash(self.v)


def test_j2py_monitor_non_weak_referenceable_object_shares_lock() -> None:
    # object()/list/dict cannot be weakly referenced. The monitor must still bind
    # ONE lock per object (by identity) — a fresh lock per call would silently
    # provide no mutual exclusion at all (the bug this guards against).
    for obj in (object(), [1, 2, 3], {"k": "v"}):
        assert _j2py_monitor(obj)._lock is _j2py_monitor(obj)._lock


def test_j2py_monitor_distinct_non_weak_referenceable_objects_differ() -> None:
    assert _j2py_monitor(object())._lock is not _j2py_monitor(object())._lock


def test_j2py_monitor_uses_identity_not_equality() -> None:
    # Java monitors are per-object-identity; two equal-but-distinct objects must
    # NOT share a monitor (a hash/eq-keyed registry would wrongly merge them).
    a, b = _ValueObj(1), _ValueObj(1)
    assert a == b and hash(a) == hash(b)
    assert a is not b
    assert _j2py_monitor(a)._lock is not _j2py_monitor(b)._lock


def test_j2py_monitor_evicts_lock_when_object_collected() -> None:
    # A weakly-referenceable object's entry must be dropped on GC so its id()
    # cannot later be recycled onto an unrelated object that would inherit its lock.
    obj = _JavaObj()
    key = id(obj)
    _j2py_monitor(obj)
    assert key in _j2py_monitor_registry
    del obj
    gc.collect()
    assert key not in _j2py_monitor_registry


def test_j2py_monitor_serializes_non_weak_referenceable_object() -> None:
    # Behavioural proof of mutual exclusion on a non-weak-referenceable lock: a
    # no-op (fresh-lock-per-call) implementation would let B enter during A's hold.
    lock_obj: list[int] = []
    order: list[str] = []
    a_inside = threading.Event()

    def first() -> None:
        with _j2py_monitor(lock_obj):
            order.append("a-enter")
            a_inside.set()
            time.sleep(0.05)
            order.append("a-exit")

    def second() -> None:
        a_inside.wait()
        with _j2py_monitor(lock_obj):
            order.append("b-enter")

    t1 = threading.Thread(target=first)
    t2 = threading.Thread(target=second)
    t1.start()
    a_inside.wait()
    t2.start()
    t1.join()
    t2.join()

    assert order == ["a-enter", "a-exit", "b-enter"]
