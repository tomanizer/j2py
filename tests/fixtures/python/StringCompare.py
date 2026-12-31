from __future__ import annotations

from j2py_runtime import (
    _j2py_format_first,
    _j2py_int_text,
    _j2py_string_join,
    _j2py_string_value,
    _j2py_to_string,
    _j2py_utf16_compare,
    _j2py_utf16_slice,
)


class StringCompare:
    # final

    def __init__(self) -> None:
        self.label: str | None = None

    def compare_label(self, other: StringCompare) -> int:
        return _j2py_utf16_compare(self.label, other.label)

    @staticmethod
    def compare(left: str, right: str) -> int:
        return _j2py_utf16_compare(left, right)

    @staticmethod
    def suffix(left: str, right: str) -> int:
        return _j2py_utf16_compare(_j2py_utf16_slice(left, 1), right)

    @staticmethod
    def formatted(value: str, other: str) -> int:
        return _j2py_utf16_compare(_j2py_string_value(value), other)

    @staticmethod
    def formatted_array(values: list[str], other: str) -> int:
        return _j2py_utf16_compare(_j2py_format_first(values), other)

    @staticmethod
    def joined(values: list[str], other: str) -> int:
        return _j2py_utf16_compare(_j2py_string_join(",", values), other)

    @staticmethod
    def joined_lookup(m: dict[str, str], other: str) -> int:
        return _j2py_utf16_compare(_j2py_string_join(",", [m.get("k")]), other)

    @staticmethod
    def from_map(values: dict[str, str], other: str) -> int:
        return _j2py_utf16_compare(values.get("key"), other)

    @staticmethod
    def hex_difference(n: int, other: str) -> int:
        return _j2py_utf16_compare(_j2py_int_text(n, 64, 'x'), other)

    @staticmethod
    def characters(left: str, right: str) -> int:
        return _j2py_utf16_compare(left, right)

    @staticmethod
    def boxed(left: str, right: str) -> int:
        return _j2py_utf16_compare(left, right)

    @staticmethod
    def objects(left: object, right: object) -> int:
        return _j2py_utf16_compare(_j2py_to_string(left), _j2py_to_string(right))
