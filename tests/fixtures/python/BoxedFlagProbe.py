from __future__ import annotations

from j2py_runtime import _j2py_unbox


class BoxedFlagProbe:
    # final

    @staticmethod
    def negate(value: bool) -> bool:
        if value is None:
            return None
        return not _j2py_unbox(value)

    @staticmethod
    def flags() -> list[bool]:
        return [False, True]
