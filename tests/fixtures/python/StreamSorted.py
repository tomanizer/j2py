from __future__ import annotations

from collections.abc import Callable
from functools import cmp_to_key as _j2py_cmp_to_key
from typing import Any

from j2py_runtime import (
    _j2py_index_of,
    _j2py_integer_compare,
    _j2py_signed,
    _j2py_utf16_compare,
)


class StreamSorted:

    @staticmethod
    def descending(values: list[int]) -> list[int]:

        def _j2py_compare_1(a: int, b: int) -> int:
            return _j2py_signed(b - a, 32)
        return sorted(values, key=_j2py_cmp_to_key(_j2py_compare_1))

    @staticmethod
    def negated(xs: list[int]) -> list[int]:

        def _j2py_compare_1(a: int, b: int) -> int:
            return -_j2py_integer_compare(a, b)
        return sorted(xs, key=_j2py_cmp_to_key(_j2py_compare_1))

    @staticmethod
    def by_sign(xs: list[int]) -> list[int]:

        def _j2py_compare_1(a: int, b: int) -> int:
            return _j2py_integer_compare(-1 if a < 0 else 1, -1 if b < 0 else 1)
        return sorted(xs, key=_j2py_cmp_to_key(_j2py_compare_1))

    @staticmethod
    def by_position(words: list[str]) -> list[str]:

        def _j2py_compare_1(a: str, b: str) -> int:
            return _j2py_integer_compare(_j2py_index_of(a, "x"), _j2py_index_of(b, "x"))
        return sorted(words, key=_j2py_cmp_to_key(_j2py_compare_1))

    @staticmethod
    def by_text(words: list[str]) -> list[str]:

        def _j2py_compare_1(a: str, b: str) -> int:
            return _j2py_utf16_compare(a, b)
        return sorted(words, key=_j2py_cmp_to_key(_j2py_compare_1))

    @staticmethod
    def nested(xs: list[int], ys: list[int]) -> list[list[int]]:

        def _j2py_compare_1(item: int) -> Callable[[int], Any]:
            def compare(a: int, b: int) -> int:
                return _j2py_signed(a - b, 32) if item > 0 else _j2py_signed(b - a, 32)
            return _j2py_cmp_to_key(compare)
        return [sorted(ys, key=_j2py_compare_1(item)) for item in xs]
