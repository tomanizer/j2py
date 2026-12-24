from __future__ import annotations

from j2py_runtime import (
    _j2py_array_get,
    _j2py_idiv,
    _j2py_irem,
    _j2py_signed,
    _j2py_string_value,
    _j2py_utf16_length,
)


class Probe:

    @staticmethod
    def bump(n: int) -> int:
        return _j2py_signed(n + 1, 32)

    @staticmethod
    def remainder(n: int) -> int:
        return _j2py_irem(n, 3)

    @staticmethod
    def half(n: int) -> int:
        return _j2py_idiv(n, 2)

    @staticmethod
    def length(s: str) -> int:
        return _j2py_utf16_length(s)

    @staticmethod
    def label(s: str) -> str:
        return f"value={_j2py_string_value(s)}"

    @staticmethod
    def lookup(values: list[int], i: int) -> int:
        return _j2py_array_get(values, i)
