from __future__ import annotations

from functools import cmp_to_key as _j2py_cmp_to_key

from j2py_runtime import _j2py_signed, _j2py_utf16_compare


class StreamSorted:

    @staticmethod
    def descending(values: list[int]) -> list[int]:

        def _j2py_compare_1(a: int, b: int) -> int:
            return _j2py_signed(b - a, 32)
        return sorted(values, key=_j2py_cmp_to_key(_j2py_compare_1))

    @staticmethod
    def by_text(words: list[str]) -> list[str]:

        def _j2py_compare_1(a: str, b: str) -> int:
            return _j2py_utf16_compare(a, b)
        return sorted(words, key=_j2py_cmp_to_key(_j2py_compare_1))
