from __future__ import annotations

from typing import overload

from j2py_runtime import _j2py_is_char, _j2py_is_empty, _j2py_utf16_char


class Utf16Overload:
    # final

    @staticmethod
    @overload
    def first(ch: str) -> str: ...
    @staticmethod
    @overload
    def first(text: str) -> str: ...
    @staticmethod  # type: ignore[misc]  # positional dispatcher for named stubs
    def first(*args: object) -> str:
        if len(args) == 1 and args[0] is None:
            text = args[0]
            return (
                "\u0000"
                if text is None or _j2py_is_empty(text)
                else _j2py_utf16_char(text, 0)
            )
        if len(args) == 1 and _j2py_is_char(args[0]):
            ch = args[0]
            return ch
        if len(args) == 1 and isinstance(args[0], str):
            text = args[0]
            return (
                "\u0000"
                if text is None or _j2py_is_empty(text)
                else _j2py_utf16_char(text, 0)
            )
        raise TypeError("first overload dispatch failed")
