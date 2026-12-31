from __future__ import annotations

from j2py_runtime import _j2py_get_class, _j2py_signed, _j2py_string_hash


class ValueSemantics:
    # final

    @staticmethod
    def hash_of(s: str) -> int:
        return _j2py_string_hash(s, nullable=True)

    @staticmethod
    def increment(s: str) -> int:
        return _j2py_signed(_j2py_string_hash(s) + 1, 32)

    @staticmethod
    def same_type(a: str, b: str) -> bool:
        if a is None or b is None:
            return False
        return _j2py_get_class(a) is _j2py_get_class(b)

    def accepts(self, other: object) -> bool:
        if other is None:
            return False
        return _j2py_get_class(self) is _j2py_get_class(other)
