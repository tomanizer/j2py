from __future__ import annotations

from j2py_runtime import _j2py_print as _j2py_print_


class PrintValues:
    # final

    @staticmethod
    def write(ready: bool, previous: bool, label: str) -> None:
        _j2py_print_(label, end="")
        print(": ", end="")
        _j2py_print = ready and previous is not None
        _j2py_print_(_j2py_print)
        _j2py_print_(previous, end="")
        system = 2
        while system > 0:
            _j2py_print_(system, end="")
            system -= 1
        print()
