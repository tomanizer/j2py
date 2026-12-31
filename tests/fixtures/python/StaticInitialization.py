from __future__ import annotations

from typing import ClassVar

from j2py_runtime import _j2py_signed


class StaticInitialization:
    ROOT: ClassVar[StaticInitialization]
    shared: ClassVar[StaticInitialization.Deep]
    total: ClassVar[int]
    twice: ClassVar[int]

    class Deep:
        FIRST: ClassVar[StaticInitialization.Deep]

        class Deeper:
            ONLY: ClassVar[StaticInitialization.Deep.Deeper]
            ABOVE: ClassVar[StaticInitialization.Deep]

        def __init__(self, step: int) -> None:
            self.size: int = 5
            if step > 0:
                self.size = _j2py_signed(StaticInitialization.Deep.FIRST.size + step, 32)

    class Limits:
        MAX: int = 10

    @staticmethod
    def copy() -> StaticInitialization.Deep:
        return StaticInitialization.Deep(StaticInitialization.shared.size)


StaticInitialization.ROOT = StaticInitialization()
StaticInitialization.Deep.FIRST = StaticInitialization.Deep(0)
StaticInitialization.shared = StaticInitialization.Deep(1)
StaticInitialization.total = StaticInitialization.Limits.MAX + 1
StaticInitialization.twice = _j2py_signed(StaticInitialization.total * 2, 32)
StaticInitialization.Deep.Deeper.ONLY = StaticInitialization.Deep.Deeper()
StaticInitialization.Deep.Deeper.ABOVE = StaticInitialization.Deep.FIRST
