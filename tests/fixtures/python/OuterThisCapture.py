from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from j2py_runtime import _j2py_print, _j2py_utf16_compare

if TYPE_CHECKING:
    from com.example.Task import Task


class Task(Protocol):
    def run(self) -> None: ...


class OuterThisCapture:
    def __init__(self) -> None:
        self.name: str | None = None

    class InnerTask:
        def __init__(self, _outer_self: object) -> None:
            self._outer_self = _outer_self

        def owner(self) -> str:
            return self._outer_self.name

        def compare_owner(self, other: str) -> int:
            return _j2py_utf16_compare(self._outer_self.name, other)

    def create_task(self) -> Task:

        _outer_self = self

        class _J2pyAnonymous1(Task):
            # @Override
            def run(self) -> None:
                _j2py_print(_outer_self.name)
                _outer_self.process()
        return _J2pyAnonymous1()

    def process(self) -> None:
        _j2py_print(self.name)

    def create_inner(self) -> OuterThisCapture.InnerTask:
        return self.InnerTask(self)
