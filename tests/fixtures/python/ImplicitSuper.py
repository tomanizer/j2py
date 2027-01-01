from __future__ import annotations

from j2py_runtime import _j2py_signed, overloaded


class ImplicitSuper:
    class Base:

        @overloaded
        def __init__(self) -> None:
            self.size: int = 5
            pass

        @overloaded
        def __init__(self, size: int) -> None:  # type: ignore[no-redef]  # noqa: F811
            self.size: int = 5
            self.size = size

    class Plain(Base):
        def __init__(self) -> None:
            self.count: int = 0
            super().__init__()
            self.next_: int = self.size + 1

    class Written(Base):

        def __init__(self, size: int) -> None:
            super().__init__(size)
            self.doubled: int = self.size * 2
            self.doubled = _j2py_signed(self.doubled + 1, 32)
