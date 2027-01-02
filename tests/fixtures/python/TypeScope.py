from __future__ import annotations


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

    def total(self) -> int:
        class Local(TypeScope.Shared):
            pass
        return Local().code() + TypeScope.FromOther().code() + TypeScope.Other.Shared().code()
