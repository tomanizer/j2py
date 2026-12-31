from __future__ import annotations

from j2py_runtime import _j2py_map_put, _j2py_signed, _j2py_utf16_length


class MapUpdate:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def load(self) -> dict[str, int]:
        return self.counts

    def update(self) -> str:
        names: dict[str, str] = {}
        _j2py_map_put(names, "key", "alpha")
        return names.get("key")

    def replace(self, names: dict[str, str], key: str, value: str) -> str:
        previous = _j2py_map_put(names, key, value)
        return previous

    def count(self, key: str, value: int) -> int:
        return _j2py_map_put(self.load(), key, value)

    def previous_length(self, names: dict[str, str]) -> int:
        return _j2py_utf16_length(_j2py_map_put(names, "key", "beta"))

    def index(self, squares: dict[int, int], i: int) -> int:
        _j2py_operand_1 = squares
        i += 1
        _j2py_map_put(_j2py_operand_1, (i - 1), _j2py_signed(i * i, 32))
        return i

    def strict(self, table: dict[str, str], key: str, value: str) -> str:
        return _j2py_map_put(table, key, value, allow_null=False)
