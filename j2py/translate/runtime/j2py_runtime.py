"""Runtime overload dispatch for j2py-translated Python.

This module is emitted verbatim next to translated output as ``j2py_runtime.py``
and depends only on the standard library.

Java resolves overloads at compile time using static argument types. The
``overloaded`` decorator approximates that at runtime so each Java overload can
stay a separate, same-named Python ``def`` (preserving line-level correspondence
with the Java source). Dispatch semantics, per ADR 0009:

- Candidates are filtered by arity (varargs-aware), then scored per positional
  argument: exact type match (2) beats subclass match (1) beats wildcard (0).
- Annotations that have no runtime-checkable equivalent (erased generics,
  untranslated Java types, ``Any``/``object``) are wildcards.
- ``Callable[...]`` annotations match any callable argument.
- On equal scores a non-varargs overload beats a varargs one (as in Java); a
  remaining tie raises ``TypeError`` rather than silently picking the wrong
  Java overload.

Because dispatch happens on runtime types rather than static types, behaviour
can differ from Java when an argument's declared type differs from its runtime
type. Translated call sites pass the same values as the Java original, so this
is rarely observable in practice.
"""

from __future__ import annotations

import builtins
import inspect
import math
import struct
import threading
import weakref
from collections.abc import (
    Callable,
    Iterable,
    Iterator,
    MutableMapping,
    MutableSet,
    Sequence,
    Sized,
)
from decimal import Decimal
from typing import Any, ClassVar, Generic, NoReturn, Protocol, TypeGuard, TypeVar, cast, overload

_T_contra = TypeVar("_T_contra", contravariant=True)
_T = TypeVar("_T")

_j2py_null_varargs = object()

__all__ = [
    "Comparator",
    "Consumer",
    "EnumSet",
    "InvalidObjectException",
    "MalformedObjectNameException",
    "ObjectName",
    "Optional",
    "RuntimeException",
    "StringBuilder",
    "__j2py_todo__",
    "_j2py_array_get",
    "_j2py_array_length",
    "_j2py_array_to_string",
    "_j2py_get_class",
    "_j2py_hash_code",
    "_j2py_arraycopy",
    "_j2py_decode_int",
    "_j2py_signed",
    "_j2py_int_to_float",
    "_j2py_float32",
    "_j2py_round",
    "_j2py_floor",
    "_j2py_ceil",
    "_j2py_log",
    "_j2py_sqrt",
    "_j2py_unbox",
    "_j2py_is_char",
    "_j2py_is_empty",
    "_j2py_map_put",
    "_j2py_utf16_length",
    "_j2py_utf16_char",
    "_j2py_compare_to",
    "_j2py_utf16_compare",
    "_j2py_index_of",
    "_j2py_utf16_point",
    "_j2py_utf16_slice",
    "_j2py_index",
    "_j2py_idiv",
    "_j2py_irem",
    "_j2py_int_text",
    "_j2py_integer_compare",
    "_j2py_long_hash_code",
    "_j2py_monitor",
    "_j2py_null_varargs",
    "_j2py_string_from_value",
    "_j2py_string_hash",
    "_j2py_string_join",
    "_j2py_string_value",
    "_j2py_to_string",
    "bean",
    "component",
    "configuration",
    "configuration_properties",
    "controller",
    "delete_mapping",
    "get_mapping",
    "overloaded",
    "path_variable",
    "post_mapping",
    "put_mapping",
    "repository",
    "request_body",
    "request_mapping",
    "request_param",
    "response_status",
    "rest_controller",
    "service",
    "transactional",
]


class Comparator(Generic[_T_contra]):
    """Runtime wrapper for ``java.util.Comparator`` method references."""

    def __init__(self, compare_func: Callable[[_T_contra, _T_contra], int]) -> None:
        self._compare_func = compare_func

    def compare(self, left: _T_contra, right: _T_contra) -> int:
        return self._compare_func(left, right)

    def reversed(self) -> Comparator[_T_contra]:
        return Comparator(lambda left, right: -self.compare(left, right))


class Consumer(Protocol[_T_contra]):
    """Protocol placeholder for ``java.util.function.Consumer``."""

    def accept(self, value: _T_contra) -> None: ...


class Optional(Generic[_T]):
    """Small stand-in for common ``java.util.Optional`` value operations."""

    def __init__(self, value: _T | None) -> None:
        self._value = value

    @staticmethod
    def empty() -> Optional[Any]:
        return Optional(None)

    @staticmethod
    def of(value: _T) -> Optional[_T]:
        if value is None:
            raise ValueError("Optional.of() value must not be None")
        return Optional(value)

    @staticmethod
    def of_nullable(value: _T | None) -> Optional[_T]:
        return Optional(value)

    def is_empty(self) -> bool:
        return self._value is None

    isEmpty = is_empty

    def if_present(self, consumer: Callable[[_T], Any]) -> None:
        if self._value is not None:
            consumer(self._value)


class RuntimeException(Exception):
    """Runtime stand-in for ``java.lang.RuntimeException`` / ``Throwable`` basics."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self._j2py_cause: BaseException | None = None

    def get_message(self) -> str:
        return str(self.args[0]) if self.args else ""

    def init_cause(self, cause: BaseException) -> RuntimeException:
        self._j2py_cause = cause
        self.__cause__ = cause
        return self

    def get_cause(self) -> BaseException | None:
        return self._j2py_cause


class InvalidObjectException(RuntimeException):
    """Runtime stand-in for ``java.io.InvalidObjectException``."""


# Java intrinsic monitors are keyed by *object identity*, never by ``equals``/
# ``hashCode``. We therefore key the lock registry on ``id(obj)`` rather than on
# the object itself (a ``WeakKeyDictionary`` would route through ``__eq__``/
# ``__hash__`` and merge or drop locks for value-like objects). The reused-id
# hazard is handled two ways: weakly-referenceable objects get a finalizer that
# evicts their entry the moment they are collected (so the id cannot be recycled
# while a lock is registered for it), and objects that cannot be weakly
# referenced (``object()``, ``list``, ``dict``, ``str``, ``int``, ...) are pinned
# alive in ``_j2py_monitor_keepalive`` for the life of the process.
_j2py_monitor_registry: dict[int, threading.RLock] = {}
_j2py_monitor_keepalive: dict[int, Any] = {}
# Reentrant so a finalizer evicting a collected object (which may fire mid-insert
# on the same thread via cyclic GC) cannot deadlock against the registering call.
_j2py_monitor_registry_lock: threading.RLock = threading.RLock()


def _j2py_monitor_evict(key: int) -> None:
    """Drop the lock registered for the (now-dead) object whose id was ``key``."""
    with _j2py_monitor_registry_lock:
        _j2py_monitor_registry.pop(key, None)
        _j2py_monitor_keepalive.pop(key, None)


def _j2py_monitor_lock_for(obj: object) -> threading.RLock:
    """Return the unique ``RLock`` bound to ``obj`` by identity, creating it once."""
    key = id(obj)
    with _j2py_monitor_registry_lock:
        existing = _j2py_monitor_registry.get(key)
        if existing is not None:
            return existing
        lock = threading.RLock()
        _j2py_monitor_registry[key] = lock
        try:
            weakref.finalize(obj, _j2py_monitor_evict, key)
        except TypeError:
            # Not weakly referenceable — pin it so its id() cannot be recycled.
            _j2py_monitor_keepalive[key] = obj
        return lock


class _j2py_monitor:
    """Context manager providing Java object monitor semantics for ``synchronized(expr)``.

    Associates a single reentrant ``threading.RLock`` with each monitored object by
    identity, so concurrent threads synchronizing on the same Python object acquire
    the same lock — matching Java's per-object intrinsic monitor behaviour. ``RLock``
    mirrors the reentrancy of Java's intrinsic monitors.
    """

    __slots__ = ("_lock",)

    def __init__(self, obj: object) -> None:
        self._lock = _j2py_monitor_lock_for(obj)

    def __enter__(self) -> _j2py_monitor:
        self._lock.acquire()
        return self

    def __exit__(self, *args: object) -> None:
        self._lock.release()


def __j2py_todo__(java_source: str) -> NoReturn:
    """Raise NotImplementedError for an untranslated Java construct.

    j2py emits calls to this function in place of Java constructs that the
    rule layer could not translate. Reaching this at runtime signals a
    translation gap that requires manual attention.
    """
    raise NotImplementedError(f"untranslated Java construct: {java_source!r}")


class MalformedObjectNameException(Exception):
    """Placeholder for ``javax.management.MalformedObjectNameException``."""


class ObjectName:
    """Placeholder for ``javax.management.ObjectName`` static factories."""

    @staticmethod
    def get_instance(*args: object) -> ObjectName:
        raise NotImplementedError(
            "j2py platform stub: javax.management.ObjectName.getInstance",
        )


class StringBuilder:
    """Small stand-in for high-frequency ``java.lang.StringBuilder`` usage."""

    def __init__(
        self,
        _capacity: int | str | StringBuilder | None = 0,
        *,
        null_error: type[Exception] = AttributeError,
        size_error: type[Exception] = ValueError,
    ) -> None:
        if _capacity is None:
            raise null_error("null StringBuilder argument")
        if isinstance(_capacity, int) and _capacity < 0:
            raise size_error("negative StringBuilder capacity")
        self._parts: list[str] = [] if isinstance(_capacity, int) else [str(_capacity)]

    def is_empty(self) -> bool:
        return not any(self._parts)

    isEmpty = is_empty

    def append(self, value: Any, start: int | None = None, end: int | None = None) -> StringBuilder:
        if isinstance(value, list):
            text = "".join(value)
        else:
            text = "null" if value is None else str(value)
        if start is not None and end is not None:
            # char[] takes an offset and a count. CharSequence takes two endpoints.
            stop = start + end if isinstance(value, list) else end
            text = _j2py_utf16_slice(text, start, stop)
        self._parts.append(text)
        return self

    def __str__(self) -> str:
        return "".join(self._parts)


class EnumSet(MutableSet[Any]):
    """Order-preserving stand-in for ``java.util.EnumSet``.

    Java's ``EnumSet`` iterates in the enum's natural (ordinal) order and renders
    like ``[RED, BLUE]``. A plain Python ``set`` preserves neither, so translated
    code that iterates or prints an ``EnumSet`` would silently diverge. This class
    keeps set semantics while restoring ordinal iteration order and Java's
    ``toString`` form. The static factory methods mirror the JDK API so call sites
    keep line-level correspondence with the Java source.
    """

    def __init__(self, enum_cls: type | None = None, initial: Iterable[Any] = ()) -> None:
        self._enum_cls = enum_cls
        self._members: set[Any] = set()
        for member in initial:
            self.add(member)

    @staticmethod
    def _ordinal(member: Any) -> int:
        return list(type(member).__members__).index(member.name)

    @classmethod
    def _from_iterable(cls, iterable: Iterable[Any]) -> EnumSet:
        # Override so MutableSet's mixin operators (``|``, ``&``, ...) build an
        # EnumSet rather than calling ``cls(iterable)`` (which would be read as
        # the ``enum_cls`` argument).
        return cls(initial=iterable)

    def add(self, value: Any) -> None:
        if self._enum_cls is None:
            self._enum_cls = type(value)
        elif type(value) is not self._enum_cls:
            raise TypeError(
                f"Cannot add {type(value).__name__} to EnumSet of {self._enum_cls.__name__}",
            )
        self._members.add(value)

    def discard(self, value: Any) -> None:
        self._members.discard(value)

    def __contains__(self, value: object) -> bool:
        return value in self._members

    def __len__(self) -> int:
        return len(self._members)

    def __iter__(self) -> Iterator[Any]:
        return iter(sorted(self._members, key=self._ordinal))

    def __repr__(self) -> str:
        return "[" + ", ".join(member.name for member in self) + "]"

    __str__ = __repr__

    @classmethod
    def of(cls, *members: Any) -> EnumSet:
        return cls(initial=members)

    @classmethod
    def all_of(cls, enum_cls: Any) -> EnumSet:
        return cls(enum_cls=enum_cls, initial=list(cast(Any, enum_cls).__members__.values()))

    @classmethod
    def none_of(cls, enum_cls: Any) -> EnumSet:
        return cls(enum_cls=enum_cls)

    @classmethod
    def copy_of(cls, other: Iterable[Any]) -> EnumSet:
        enum_cls = other._enum_cls if isinstance(other, EnumSet) else None
        return cls(enum_cls=enum_cls, initial=other)

    @classmethod
    def complement_of(cls, other: Iterable[Any]) -> EnumSet:
        enum_cls = other._enum_cls if isinstance(other, EnumSet) else None
        if enum_cls is None:
            members = list(other)
            if not members:
                raise ValueError("Cannot infer EnumSet element type from an empty collection")
            enum_cls = type(members[0])
            excluded = set(members)
        else:
            excluded = set(other)
        return cls(
            enum_cls=enum_cls,
            initial=[
                member
                for member in cast(Any, enum_cls).__members__.values()
                if member not in excluded
            ],
        )

    @classmethod
    def range(cls, from_member: Any, to_member: Any) -> EnumSet:
        if type(from_member) is not type(to_member):
            raise TypeError("from_member and to_member must be of the same Enum type")
        enum_cls: Any = type(from_member)
        members = list(enum_cls)
        low = cls._ordinal(from_member)
        high = cls._ordinal(to_member)
        if low > high:
            raise ValueError("from_member ordinal must be <= to_member ordinal")
        return cls(enum_cls=enum_cls, initial=members[low : high + 1])


def _utf16_bytes(value: str | None, null_error: type[Exception]) -> bytes:
    if value is None:
        raise null_error("null string")
    return str(value).encode("utf-16-le", errors="surrogatepass")


def _j2py_is_char(value: object) -> TypeGuard[str]:
    """A Java char is one UTF-16 unit, including a possible unpaired surrogate."""
    return isinstance(value, str) and len(value) == 1 and ord(value) <= 0xFFFF


def _j2py_utf16_length(value: str, *, null_error: type[Exception] = AttributeError) -> int:
    """Return Java String.length(), including any unpaired surrogate units."""
    return len(_utf16_bytes(value, null_error)) // 2


def _j2py_utf16_compare(
    left: str | None, right: str | None, *, null_error: type[Exception] = AttributeError
) -> int:
    """Compare Java strings by UTF-16 code units, including unpaired surrogates."""
    a = _utf16_bytes(left, null_error)
    b = _utf16_bytes(right, null_error)
    for i in range(0, min(len(a), len(b)), 2):
        difference = int.from_bytes(a[i : i + 2], "little") - int.from_bytes(b[i : i + 2], "little")
        if difference:
            return difference
    return (len(a) - len(b)) // 2


def _j2py_compare_to(
    left: Any,
    right: Any,
    *,
    snake_case: bool = True,
    null_error: type[Exception] = AttributeError,
) -> int:
    """Dispatch through an erased Comparable without losing String's exact difference."""
    if left is None:
        raise null_error("null Comparable receiver")
    if type(left) is str:
        if right is None:
            raise null_error("null String argument")
        if type(right) is not str:
            raise TypeError("incompatible String comparison")
        return _j2py_utf16_compare(left, right, null_error=null_error)
    if type(left) in (int, bool, float, Decimal):
        if right is None:
            raise null_error("null Comparable argument")
        if type(left) is not type(right):
            raise TypeError("incompatible numeric comparison")
        if type(left) is float:
            if math.isnan(left) or math.isnan(right):
                return int(math.isnan(left)) - int(math.isnan(right))
            if left == right == 0.0:
                return int(math.copysign(1, left) - math.copysign(1, right)) // 2
        return int(left > right) - int(left < right)
    return int(left.compare_to(right) if snake_case else left.compareTo(right))


def _j2py_index_of(
    value: str,
    needle: str | int,
    start: int | str = 0,
    *,
    null_error: type[Exception] = AttributeError,
) -> int:
    """Find a Java substring or code point at a UTF-16 unit boundary."""
    if start is None:
        raise null_error("cannot unbox null")
    if isinstance(start, str):
        start = ord(start)
    data = _utf16_bytes(value, null_error)
    if isinstance(needle, int):
        if not 0 <= needle <= 0x10FFFF:
            return -1
        needle = chr(needle)
    target = _utf16_bytes(needle, null_error)
    offset = min(max(0, start) * 2, len(data))
    position = data.find(target, offset)
    while position >= 0 and position % 2:
        # A byte match spanning two adjacent code units is not a Java match.
        position = data.find(target, position + 1)
    return position // 2


def _j2py_last_index_of(
    value: str,
    needle: str | int,
    start: int | str | None = 0x7FFFFFFF,
    *,
    null_error: type[Exception] = AttributeError,
) -> int:
    """Find the last text or code point that begins at ``start`` or before it."""
    if start is None:
        raise null_error("cannot unbox null")
    if isinstance(start, str):
        start = ord(start)
    data = _utf16_bytes(value, null_error)
    if isinstance(needle, int):
        if not 0 <= needle <= 0x10FFFF:
            return -1
        needle = chr(needle)
    target = _utf16_bytes(needle, null_error)
    if start < 0:
        return -1
    end = min(start * 2 + len(target), len(data))
    position = data.rfind(target, 0, end)
    while position >= 0 and position % 2:
        # A byte match spanning two adjacent code units is not a Java match.
        position = data.rfind(target, 0, position + len(target) - 1)
    return position // 2


def _j2py_list_index_of(
    values: Sequence[object] | None,
    target: object,
    *,
    last: bool = False,
    by_reference: bool = False,
    null_error: type[Exception] = AttributeError,
) -> int:
    """Find an equal element, as List.indexOf does. Java's 1, 1.0 and true all differ.

    With ``by_reference``, the target is a Java array, which is only equal to itself.
    """
    if values is None:
        raise null_error("null list")
    positions = range(len(values))
    for position in reversed(positions) if last else positions:
        value = values[position]
        if value is target:
            return position
        if target is not None and not by_reference and _j2py_boxed_equals(target, value):
            return position
    return -1


def _j2py_boxed_equals(target: object, value: object) -> bool:
    """Call target.equals(value), where the target can be a boxed Java number."""
    if isinstance(target, (bool, int, float)) and type(value) is not type(target):
        return False
    if isinstance(target, float) and isinstance(value, float):
        # Double.equals: NaN equals NaN, and 0.0 differs from -0.0.
        if math.isnan(target) or math.isnan(value):
            return math.isnan(target) and math.isnan(value)
        return target == value and math.copysign(1, target) == math.copysign(1, value)
    if type(target) is list and type(value) is list:
        return len(target) == len(value) and all(
            left is right or (left is not None and _j2py_boxed_equals(left, right))
            for left, right in zip(target, value, strict=True)
        )
    if hasattr(type(target), "equals"):
        # Python's == would ask a subclass of the target first.
        return _j2py_object_equals(target, value)
    return bool(target == value)


def _j2py_utf16_slice(
    value: str, start: int, end: int | None = None, *, null_error: type[Exception] = AttributeError
) -> str:
    data = _utf16_bytes(value, null_error)
    if end is None:
        end = len(data) // 2
    if not 0 <= start <= end <= len(data) // 2:
        raise IndexError("string index out of range")
    return data[start * 2 : end * 2].decode("utf-16-le", errors="surrogatepass")


def _j2py_utf16_char(
    value: str, index: int, *, null_error: type[Exception] = AttributeError
) -> str:
    return _j2py_utf16_slice(value, index, index + 1, null_error=null_error)


def _j2py_utf16_point(
    value: str, index: int, *, null_error: type[Exception] = AttributeError
) -> int:
    data = _utf16_bytes(value, null_error)
    if not 0 <= index < len(data) // 2:
        raise IndexError("string index out of range")
    # Decode at most two units so a valid pair combines, even next to a lone surrogate.
    return ord(data[index * 2 : index * 2 + 4].decode("utf-16-le", errors="surrogatepass")[0])


def _j2py_unbox(value: _T | None, *, null_error: type[Exception] = AttributeError) -> _T:
    """Java rejects null before invoking a method with a primitive argument."""
    if value is None:
        raise null_error("cannot unbox null")
    return value


def _j2py_same_reference(left: object, right: object, *, primitive: bool = False) -> bool:
    """Compare two Java references that can hold an object or a boxed value.

    An object is only the same as itself, even if its class defines equals. Python does
    not keep the identity of equal strings and numbers, so those compare by value.
    With ``primitive``, the operands can also be an int and a double, which Java widens.
    """
    if isinstance(left, (str, int, float)):
        return (primitive or type(left) is type(right)) and left == right
    return left is right


def _j2py_int_to_float(value: int) -> float:
    """Widen an integral Java argument to binary32, rounding once to nearest even."""
    shift = value.bit_length() - 24
    if shift <= 0:
        return float(value)
    step = 1 << shift
    significand, remainder = divmod(value, step)
    if 2 * remainder > step or (2 * remainder == step and significand % 2 == 1):
        significand += 1
    return float(significand * step)


def _j2py_float32(value: float) -> float:
    """Cast a computed number to Java float without a double rounding step."""
    if isinstance(value, int):
        return _j2py_int_to_float(value)
    try:
        return float(struct.unpack(">f", struct.pack(">f", value))[0])
    except OverflowError:
        return math.copysign(math.inf, value)


def _j2py_round(value: float, bits: int) -> int:
    """Math.round(float) returns int, Math.round(double) returns long."""
    if math.isnan(value):
        return 0
    limit = 1 << (bits - 1)
    if value >= limit:
        return limit - 1
    if value <= -limit:
        return -limit
    # Adding 0.5 first loses the distinction between 0.5 and its predecessor.
    numerator, denominator = value.as_integer_ratio()
    whole, remainder = divmod(numerator, denominator)
    return whole + int(2 * remainder >= denominator)


def _j2py_floor(value: float) -> float:
    """Keep the double return type, negative zero, infinity and NaN."""
    if not math.isfinite(value) or value == 0:
        return float(value)
    return float(math.floor(value))


def _j2py_ceil(value: float) -> float:
    """A negative fraction between -1 and 0 rounds up to negative zero."""
    return -_j2py_floor(-value)


def _j2py_log(value: float) -> float:
    if value == 0:
        return -math.inf
    return math.nan if value < 0 else math.log(value)


def _j2py_sqrt(value: float) -> float:
    return math.nan if value < 0 else math.sqrt(value)


def _j2py_signed(value: int, bits: int, *, checked: bool = False) -> int:
    """Apply signed Java width after one operation, or fail for Math.*Exact."""
    sign = 1 << (bits - 1)
    if checked and not -sign <= value < sign:
        raise OverflowError("integer overflow")
    return ((value + sign) % (sign << 1)) - sign


def _j2py_index(index: int) -> int:
    """Reject negative Java array indices. The subscript checks the upper bound."""
    if index < 0:
        raise IndexError(index)
    return index


@overload
def _j2py_is_empty(
    value: Sized | Optional[Any] | StringBuilder | None,
    *,
    snake_case: bool = True,
    null_error: type[Exception] = AttributeError,
) -> bool: ...


@overload
def _j2py_is_empty(
    value: object, *, snake_case: bool = True, null_error: type[Exception] = AttributeError
) -> Any: ...


def _j2py_is_empty(
    value: object, *, snake_case: bool = True, null_error: type[Exception] = AttributeError
) -> Any:
    """Return a boolean for sized values or the project's own isEmpty result."""
    if value is None:
        raise null_error("null isEmpty receiver")
    method = "is_empty" if snake_case else "isEmpty"
    predicate = getattr(value, method, None)
    if callable(predicate):
        return predicate()
    if isinstance(value, Sized):
        return len(value) == 0
    raise TypeError(f"isEmpty requires a sized value or a {method} method")


def _j2py_map_put(
    target: MutableMapping[Any, _T] | None,
    key: object,
    value: _T | None,
    *,
    allow_null: bool = True,
    null_error: type[Exception] = AttributeError,
) -> _T | None:
    """Store one entry and return the value it replaces, as Map.put does."""
    if target is None:
        raise null_error("null map")
    if not allow_null and (key is None or value is None):
        raise null_error("null map entry")
    previous = target.get(key)
    # Most Java maps accept null values even though V has no nullable spelling.
    target[key] = cast(_T, value)
    return previous


def _j2py_array_length(
    values: Sequence[object] | None, *, null_error: type[Exception] = AttributeError
) -> int:
    if values is None:
        raise null_error("null array")
    return len(values)


def _j2py_array_get(
    values: Sequence[_T] | None, index: int, *, null_error: type[Exception] = AttributeError
) -> _T:
    """Java evaluates both operands before checking for null, then checks bounds."""
    if values is None:
        raise null_error("null array")
    return values[_j2py_index(index)]


def _j2py_idiv(left: int, right: int, bits: int = 32) -> int:
    """Return Java-style integer division truncated toward zero."""
    if right == 0:
        raise ZeroDivisionError("integer division by zero")
    if left == -(1 << (bits - 1)) and right == -1:
        return left
    quotient = abs(left) // abs(right)
    if (left < 0) != (right < 0):
        return -quotient
    return quotient


def _j2py_irem(left: int, right: int) -> int:
    """Integer remainder has the dividend's sign, including for long values."""
    magnitude = abs(left) % abs(right)
    return -magnitude if left < 0 else magnitude


def _j2py_string_hash(
    value: str | None, *, nullable: bool = False, null_error: type[Exception] = AttributeError
) -> int:
    """Java String.hashCode over UTF-16 units, with Objects.hashCode's null case."""
    if value is None:
        if nullable:
            return 0
        raise null_error("null String.hashCode receiver")
    if not isinstance(value, str):
        raise TypeError("String.hashCode requires a string")
    data = _utf16_bytes(value, null_error)
    result = 0
    for i in range(0, len(data), 2):
        unit = data[i] | (data[i + 1] << 8)
        result = (31 * result + unit) & 0xFFFFFFFF
    return _j2py_signed(result, 32)


def _j2py_hash_code(
    value: object,
    *,
    nullable: bool = False,
    kind: str = "",
    snake_case: bool = True,
    null_error: type[Exception] = AttributeError,
) -> int:
    """Dispatch a Java hashCode without using a Python value hash."""
    if value is None:
        if nullable:
            return 0
        raise null_error("null hashCode receiver")
    if isinstance(value, type):
        # Class has an identity hash. Never invoke an unbound instance method.
        return _j2py_signed(id(value), 32)
    method = getattr(value, "hash_code" if snake_case else "hashCode", None)
    if callable(method):
        code = method()
        if type(code) is not int:
            raise TypeError("hashCode must return a Java int")
        return _j2py_signed(code, 32)
    if type(value) is str:
        # Character and a one-unit String have the same hash.
        return _j2py_string_hash(value)
    if type(value) is bool:
        return 1231 if value else 1237
    if type(value) is int:
        if kind == "long":
            return _j2py_long_hash_code(value)
        if kind == "bigint":
            magnitude = abs(value)
            result = 0
            for i in reversed(range((magnitude.bit_length() + 31) // 32)):
                result = (31 * result + ((magnitude >> (32 * i)) & 0xFFFFFFFF)) & 0xFFFFFFFF
            return _j2py_signed(-result if value < 0 else result, 32)
        # The boxed integral types and BigInteger agree only on this common range.
        if kind == "int" or 0 <= value < 2**31:
            return _j2py_signed(value, 32)

    def element(item: object) -> int:
        return _j2py_hash_code(item, nullable=True, snake_case=snake_case)

    if kind == "list" and isinstance(value, list):
        result = 1
        for item in value:
            result = _j2py_signed(31 * result + element(item), 32)
        return result
    if isinstance(value, (set, frozenset, EnumSet)):
        return _j2py_signed(sum(element(v) for v in value), 32)
    if isinstance(value, dict):
        return _j2py_signed(sum(element(k) ^ element(v) for k, v in value.items()), 32)
    # For example, an erased list could represent an array and a negative
    # Python int could represent either an Integer or a Long.
    __j2py_todo__(f"hashCode needs a Java type or adapter for {type(value).__name__}")


def _j2py_int_text(
    value: int | str | None, bits: int, spec: str, *, null_error: type[Exception] = AttributeError
) -> str:
    """Unbox an integral argument before a JDK string conversion."""
    if value is None:
        raise null_error("null integral argument")
    number = ord(value) if isinstance(value, str) else value
    if spec == "c":
        return chr(number)
    if spec == "d":
        return str(number)
    return format(number & ((1 << bits) - 1), spec)


def _j2py_integer_compare(
    left: int | str, right: int | str, *, null_error: type[Exception] = AttributeError
) -> int:
    """Compare promoted integer arguments, unboxing only when a comparison runs."""
    if left is None or right is None:
        raise null_error("cannot unbox null")
    a = ord(left) if isinstance(left, str) else left
    b = ord(right) if isinstance(right, str) else right
    return (a > b) - (a < b)


def _j2py_long_hash_code(value: int) -> int:
    """Return Java ``Long.hashCode(long)`` for a Python integer value."""
    value &= 0xFFFFFFFFFFFFFFFF
    hashed = (value ^ (value >> 32)) & 0xFFFFFFFF
    return hashed - 0x100000000 if hashed >= 0x80000000 else hashed


def _j2py_decode_int(value: str) -> int:
    """Decode Java ``Integer.decode`` / ``Long.decode`` numeric prefixes."""
    text = value
    if text != text.strip():
        raise ValueError(f"invalid Java integer literal: {value!r}")
    sign = 1
    if text.startswith(("+", "-")):
        if text[0] == "-":
            sign = -1
        text = text[1:]
    if not text or "+" in text or "-" in text or "_" in text:
        raise ValueError(f"invalid Java integer literal: {value!r}")
    if text.startswith(("#", "0x", "0X")):
        digits = text[1:] if text.startswith("#") else text[2:]
        return sign * int(digits, 16)
    if len(text) > 1 and text.startswith("0"):
        return sign * int(text[1:], 8)
    return sign * int(text, 10)


def _j2py_get_class(value: object, *, null_error: type[Exception] = AttributeError) -> type[object]:
    """Read the exact runtime class, rejecting a null receiver before the next operand."""
    if value is None:
        raise null_error("null getClass receiver")
    return type(value)


def _j2py_arraycopy(src: Any, src_pos: int, dest: Any, dest_pos: int, length: int) -> None:
    """Mutate ``dest`` like ``System.arraycopy`` for Python sequence-backed arrays."""
    if src_pos < 0 or dest_pos < 0 or length < 0:
        raise IndexError("Array index out of range")
    if src_pos + length > len(src) or dest_pos + length > len(dest):
        raise IndexError("Array index out of range")
    segment = list(src[src_pos : src_pos + length])
    dest[dest_pos : dest_pos + length] = segment


def _j2py_array_to_string(values: Any) -> str:
    """Return Java ``Arrays.toString``-style text for one-dimensional arrays."""
    if values is None:
        return "null"
    return f"[{', '.join(str(value) for value in values)}]"


def _j2py_string_from_value(value: Any, charset: Any | None = None) -> str:
    """Return Java ``new String(...)`` behavior for common translated array shapes."""
    if isinstance(value, list):
        if not value or isinstance(value[0], str):
            return "".join(value)
        encoding = str(charset) if charset is not None else "utf-8"
        return bytes(value).decode(encoding)
    return str(value)


def _j2py_to_string(value: object, *, null_error: type[Exception] = AttributeError) -> str:
    """Evaluate an instance toString() call before the next comparison operand."""
    if value is None:
        raise null_error("null toString receiver")
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _j2py_string_value(value: Any, *, array_as_object: bool = False) -> str:
    """Convert a Java value without mistaking an array passed as Object for char[]."""
    if array_as_object and value is not None:
        __j2py_todo__("String.valueOf(Object) needs JVM array identity")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return "".join(value)
    return "null" if value is None else str(value)


def _j2py_format_first(values: Sequence[str | None] | None) -> str:
    """A literal %s consumes the first vararg. A null array supplies a null value."""
    if values is None:
        return "null"
    if not values:
        raise ValueError("missing argument for %s")
    return _j2py_string_value(values[0])


def _j2py_string_join(
    delimiter: str | None, elements: Any, *, null_error: type[Exception] = AttributeError
) -> str:
    """Join Java character sequences, spelling each null element as "null"."""
    if delimiter is None or elements is None:
        raise null_error("null String.join delimiter or elements")
    if isinstance(elements, str):
        return elements
    if (
        isinstance(elements, (list, tuple))
        and len(elements) == 1
        and isinstance(elements[0], (list, tuple))
    ):
        elements = elements[0]
    return str(delimiter).join("null" if item is None else str(item) for item in elements)


def _j2py_marker(target: Any, name: str, **metadata: Any) -> Any:
    payload = {"name": name, **metadata}
    try:
        existing = tuple(getattr(target, "__j2py_annotations__", ()))
        target.__j2py_annotations__ = (*existing, payload)
    except Exception:
        pass
    return target


def _j2py_marker_decorator(name: str, **metadata: Any) -> Callable[[Any], Any]:
    def decorate(target: Any) -> Any:
        return _j2py_marker(target, name, **metadata)

    return decorate


def _j2py_direct_marker(name: str) -> Callable[[Any], Any]:
    def decorate(target: Any) -> Any:
        return _j2py_marker(target, name)

    return decorate


def _j2py_route_marker(
    name: str,
    path: str = "",
    *,
    method: str | None = None,
    **metadata: Any,
) -> Callable[[Any], Any]:
    payload: dict[str, Any] = {"path": path, **metadata}
    if method is not None:
        payload["method"] = method
    return _j2py_marker_decorator(name, **payload)


rest_controller = _j2py_direct_marker("rest_controller")
controller = _j2py_direct_marker("controller")
component = _j2py_direct_marker("component")
service = _j2py_direct_marker("service")
repository = _j2py_direct_marker("repository")
configuration = _j2py_direct_marker("configuration")
bean = _j2py_direct_marker("bean")
transactional = _j2py_direct_marker("transactional")


def request_mapping(
    path: str = "",
    *,
    method: str | None = None,
    **metadata: Any,
) -> Callable[[Any], Any]:
    return _j2py_route_marker("request_mapping", path, method=method, **metadata)


def get_mapping(path: str = "", **metadata: Any) -> Callable[[Any], Any]:
    return _j2py_route_marker("get_mapping", path, method="GET", **metadata)


def post_mapping(path: str = "", **metadata: Any) -> Callable[[Any], Any]:
    return _j2py_route_marker("post_mapping", path, method="POST", **metadata)


def put_mapping(path: str = "", **metadata: Any) -> Callable[[Any], Any]:
    return _j2py_route_marker("put_mapping", path, method="PUT", **metadata)


def delete_mapping(path: str = "", **metadata: Any) -> Callable[[Any], Any]:
    return _j2py_route_marker("delete_mapping", path, method="DELETE", **metadata)


def response_status(status: int | str, **metadata: Any) -> Callable[[Any], Any]:
    return _j2py_marker_decorator("response_status", status=status, **metadata)


def configuration_properties(
    *,
    prefix: str = "",
    **metadata: Any,
) -> Callable[[Any], Any]:
    return _j2py_marker_decorator("configuration_properties", prefix=prefix, **metadata)


def path_variable(*args: Any, **metadata: Any) -> dict[str, Any]:
    return {"name": "path_variable", "args": args, **metadata}


def request_body(*args: Any, **metadata: Any) -> dict[str, Any]:
    return {"name": "request_body", "args": args, **metadata}


def request_param(*args: Any, **metadata: Any) -> dict[str, Any]:
    return {"name": "request_param", "args": args, **metadata}


_WILDCARD: Any = object()  # annotation cannot be checked at runtime
_CALLABLE: Any = object()  # annotation means "any callable"
_CALLABLE_NAMES = frozenset({"Callable", "typing.Callable", "collections.abc.Callable"})


def _resolve_annotation(annotation: object, globalns: dict[str, Any]) -> Any:
    """Map a (string) annotation to a runtime check: a type, a tuple, or a sentinel."""
    if annotation is inspect.Parameter.empty:
        return _WILDCARD
    text = str(annotation).strip()
    if not text or text in {"Any", "object", "typing.Any"}:
        return _WILDCARD
    if text == "None":
        return type(None)
    parts = _split_union(text)
    if len(parts) > 1:
        resolved = tuple(_resolve_annotation(part, globalns) for part in parts)
        if any(item is _WILDCARD for item in resolved):
            return _WILDCARD
        return resolved
    base = text.split("[", 1)[0].strip()
    if base in _CALLABLE_NAMES:
        return _CALLABLE
    target: Any = globalns
    for index, name in enumerate(base.split(".")):
        if index == 0:
            target = globalns.get(name, getattr(builtins, name, _WILDCARD))
        else:
            target = getattr(target, name, _WILDCARD)
        if target is _WILDCARD:
            return _WILDCARD
    return target if isinstance(target, type) else _WILDCARD


def _split_union(text: str) -> list[str]:
    """Split a type expression on top-level ``|`` only."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        if char == "|" and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _score_argument(argument: object, check: Any) -> int | None:
    """Score one argument against one resolved check; ``None`` means no match."""
    if check is _WILDCARD:
        return 0
    if check is _CALLABLE:
        return 1 if callable(argument) else None
    if isinstance(check, tuple):
        scores = [_score_argument(argument, item) for item in check]
        matched = [score for score in scores if score is not None]
        return max(matched) if matched else None
    if type(argument) is check:
        return 2
    if isinstance(argument, check):
        return 1
    if check is float and isinstance(argument, int):
        return 1
    return None


class _Overload:
    """One registered Java overload with lazily resolved dispatch checks."""

    __slots__ = ("func", "_param_names", "_checks", "_vararg_check", "has_vararg")

    def __init__(self, func: Callable[..., Any]) -> None:
        self.func = func
        self._param_names: tuple[str, ...] | None = None
        self._checks: tuple[Any, ...] = ()
        self._vararg_check: Any = _WILDCARD
        self.has_vararg = False

    def _resolve(self) -> None:
        globalns = getattr(self.func, "__globals__", {})
        names: list[str] = []
        checks: list[Any] = []
        for parameter in inspect.signature(self.func).parameters.values():
            if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
                self.has_vararg = True
                self._vararg_check = _resolve_annotation(parameter.annotation, globalns)
            elif parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                names.append(parameter.name)
                checks.append(_resolve_annotation(parameter.annotation, globalns))
        self._param_names = tuple(names)
        self._checks = tuple(checks)

    def match(self, args: tuple[object, ...], kwargs: dict[str, object]) -> int | None:
        """Return a dispatch score for the call, or ``None`` if it cannot apply."""
        if self._param_names is None:
            self._resolve()
        assert self._param_names is not None
        fixed = len(self._param_names)
        arity_ok = len(args) >= fixed if self.has_vararg else len(args) == fixed
        if not arity_ok:
            return None
        if any(name not in self._param_names for name in kwargs):
            return None
        score = 0
        for argument, check in zip(args, self._checks, strict=False):
            argument_score = _score_argument(argument, check)
            if argument_score is None:
                return None
            score += argument_score
        for argument in args[fixed:]:
            argument_score = _score_argument(argument, self._vararg_check)
            if argument_score is None:
                return None
            score += argument_score
        return score


class overloaded:  # noqa: N801 - decorator is intentionally lowercase
    """Collect same-named Java overloads and dispatch on runtime argument types.

    Every ``def`` decorated with ``@overloaded`` registers into a group keyed by
    its qualified name, so repeated same-named definitions in one class body all
    join the same dispatcher. The class attribute ends up bound to the group.
    """

    _registry: ClassVar[dict[tuple[str, str], overloaded]] = {}

    _overloads: list[_Overload]
    _qualname: str

    def __new__(cls, func: Callable[..., Any]) -> overloaded:
        key = (getattr(func, "__module__", "?"), func.__qualname__)
        group = cls._registry.get(key)
        if group is None:
            group = super().__new__(cls)
            group._overloads = []
            group._qualname = func.__qualname__
            group.__doc__ = func.__doc__
            cls._registry[key] = group
        group._overloads.append(_Overload(func))
        return group

    def __init__(self, func: Callable[..., Any]) -> None:
        # Registration happens in __new__ so re-decoration returns the group.
        pass

    def __get__(self, obj: object, objtype: type | None = None) -> Callable[..., Any]:
        if obj is None:
            return self

        def bound(*args: object, **kwargs: object) -> object:
            return self._dispatch((obj, *args), kwargs)

        return bound

    def __call__(self, *args: object, **kwargs: object) -> object:
        return self._dispatch(args, kwargs)

    def _dispatch(self, args: tuple[object, ...], kwargs: dict[str, object]) -> object:
        matches: list[tuple[int, int, _Overload]] = []
        for candidate in self._overloads:
            score = candidate.match(args, kwargs)
            if score is not None:
                # Mirror Java by preferring non-varargs overloads on equal scores.
                matches.append((score, 0 if candidate.has_vararg else 1, candidate))
        received = ", ".join(type(argument).__name__ for argument in args[1:])
        if not matches:
            raise TypeError(
                f"no overload of {self._qualname!r} matches argument types ({received})",
            )
        best_key = max(match[:2] for match in matches)
        best = [candidate for score, vararg, candidate in matches if (score, vararg) == best_key]
        if len(best) > 1:
            raise TypeError(
                f"ambiguous overload call to {self._qualname!r} for argument types "
                f"({received}); runtime types cannot distinguish the Java signatures",
            )
        return best[0].func(*args, **kwargs)


def _accepts_object(parameter: inspect.Parameter) -> bool:
    """Two methods with the same body are merged into one method for ``object | Key``."""
    annotation = parameter.annotation
    if parameter.kind is parameter.VAR_POSITIONAL:
        return False
    return annotation is object or "object" in str(annotation).split(" | ")


def _j2py_object_equals(
    this: object, other: object, *, null_error: type[Exception] = AttributeError
) -> bool:
    """Call equals(Object), as Java does if the argument is an Object, and not an overload."""
    if this is None:
        raise null_error("null receiver")
    for cls in type(this).__mro__:
        declared = cls.__dict__.get("equals")
        if isinstance(declared, overloaded):
            for candidate in declared._overloads:
                parameters = list(inspect.signature(candidate.func).parameters.values())
                if len(parameters) == 2 and _accepts_object(parameters[1]):
                    return bool(candidate.func(this, other))
        elif inspect.isfunction(declared):
            parameters = list(inspect.signature(declared).parameters.values())
            if (
                len(parameters) >= 2
                and _accepts_object(parameters[1])
                and all(extra.default is not extra.empty for extra in parameters[2:])
            ):
                return bool(declared(this, other))
        elif "__module__" not in cls.__dict__ and cls is not object:
            # A Java collection superclass is a Python list or dict, which compares contents.
            return cls.__eq__(this, other) is True  # type: ignore[call-arg]  # unbound method
    return this is other


def _j2py_object_hash(this: object) -> int:
    """Call hashCode(), as Java does, and not an overload such as hashCode(int)."""
    for cls in type(this).__mro__:
        declared = cls.__dict__.get("hash_code", cls.__dict__.get("hashCode"))
        functions = (
            [candidate.func for candidate in declared._overloads]
            if isinstance(declared, overloaded)
            else [declared]
            if inspect.isfunction(declared)
            else []
        )
        for function in functions:
            extra = list(inspect.signature(function).parameters.values())[1:]
            if all(p.default is not p.empty for p in extra):
                return int(function(this))
    return object.__hash__(this)
