from __future__ import annotations

from typing import ClassVar


class TypeScope:
    class Shared:

        def code(self) -> int:
            return 1

    class Early(Shared):
        pass

    class Other:
        class Shared:

            def code(self) -> int:
                return 2

    class FromOther(Other.Shared):
        pass

    Inner: ClassVar[type]  # written after TypeScope, which must exist first

    def total(self) -> int:
        class Local(TypeScope.Shared):
            pass
        return Local().code() + TypeScope.FromOther().code() + TypeScope.Other.Shared().code()


class _TypeScope_Inner(TypeScope):
    pass


_TypeScope_Inner.__name__, _TypeScope_Inner.__qualname__ = "Inner", "TypeScope.Inner"
TypeScope.Inner = _TypeScope_Inner
