from __future__ import annotations

from j2py_runtime import _j2py_print, _j2py_string_value


class HelloWorld:

    def __init__(self, name: str, count: int) -> None:
        self.name = name
        self.count = count

    def get_name(self) -> str:
        return self.name

    def set_name(self, name: str) -> None:
        self.name = name

    def greet_all(self, people: list[str]) -> list[str]:
        greetings: list[str] = []
        for person in people:
            greetings.append(f"Hello, {_j2py_string_value(person)}!")
        return greetings

    @staticmethod
    def main(args: list[str]) -> None:
        hw = HelloWorld("World", 1)
        _j2py_print(hw.get_name())
