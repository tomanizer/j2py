from __future__ import annotations

from j2py_runtime import _j2py_to_string, _j2py_utf16_compare, _j2py_utf16_slice


class StringCompare:
    # final

    @staticmethod
    def compare(left: str, right: str) -> int:
        return _j2py_utf16_compare(left, right)

    @staticmethod
    def suffix(left: str, right: str) -> int:
        return _j2py_utf16_compare(_j2py_utf16_slice(left, 1), right)

    @staticmethod
    def objects(left: object, right: object) -> int:
        return _j2py_utf16_compare(_j2py_to_string(left), _j2py_to_string(right))
