from __future__ import annotations

from typing import overload

from j2py_runtime import _j2py_signed


class FinalFields:

    @overload
    def __init__(self, number: int, text: str) -> None: ...
    @overload
    def __init__(self, number: int, text: str | None, owner: str | None) -> None: ...
    def __init__(self, number: int, text: str | None, owner: str | None = None) -> None:
        self.major: int
        self.group: str
        self.info: str | None
        self.notes: list[str]
        self.reads: int = 0
        self.major = number
        self.group = "" if owner is None else owner
        self.info = text
        self.notes = []

    @staticmethod
    def unknown() -> FinalFields:
        return FinalFields(0, None, None)

    def get_group(self) -> str:
        self.reads = _j2py_signed(self.reads + 1, 32)
        return self.group

    def has_info(self) -> bool:
        return self.info is not None

    def total(self) -> int:
        return self.major + len(self.notes) + self.reads
