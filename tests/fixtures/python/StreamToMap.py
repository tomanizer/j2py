from __future__ import annotations

from collections.abc import Iterable

from j2py_runtime import _j2py_signed


class StreamToMap:

    @staticmethod
    def index(rows: list[int]) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, int]:
            result = {}
            for row in source:
                key = _j2py_signed(row + 1, 32)
                value = _j2py_signed(row * 10, 32)
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)
