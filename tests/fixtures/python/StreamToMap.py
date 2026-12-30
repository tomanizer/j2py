from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from j2py_runtime import (
    _j2py_floor,
    _j2py_int_to_float,
    _j2py_round,
    _j2py_signed,
    _j2py_string_value,
    _j2py_unbox,
)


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

    @staticmethod
    def codes(rows: list[str]) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[str]) -> dict[int, int]:
            result = {}
            for row in source:
                key = _j2py_signed(abs(ord(_j2py_unbox(row))), 32)
                value = _j2py_signed((ord(_j2py_unbox(row)) + 1), 32, checked=True)
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    def keep(self, row: int) -> int:
        return row

    @staticmethod
    def references(rows: list[int], f: StreamToMap) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, int]:
            key_mapper_receiver = f
            if key_mapper_receiver is None:
                raise AttributeError("null receiver in Collectors.toMap")
            key_mapper = key_mapper_receiver.keep
            result = {}
            for row in source:
                key = key_mapper(row)
                value = int(_j2py_unbox(row))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def magnitudes(rows: list[int]) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, int]:
            result = {}
            for row in source:
                key = row
                value = _j2py_signed(abs(_j2py_unbox(row)), 64)
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def absolute(rows: list[int]) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, int]:
            result = {}
            for row in source:
                key = row
                value = _j2py_signed(abs(_j2py_unbox(row)), 32)
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def overflowed(rows: list[int]) -> dict[int, bool]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, bool]:
            result = {}
            for row in source:
                key = row
                value = _j2py_signed(abs(_j2py_unbox(row)), 32) < 0
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def character_arrays(rows: list[list[str]]) -> dict[int, str]:

        def _j2py_to_map_1(source: Iterable[list[str]]) -> dict[int, str]:
            result = {}
            for row in source:
                key = 1
                value = _j2py_string_value(_j2py_unbox(row))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def increment(rows: list[int]) -> list[int]:
        return [_j2py_signed(row + 1, 32) for row in rows]

    @staticmethod
    def mapped_round(rows: list[int]) -> list[int]:
        return [_j2py_round(_j2py_int_to_float(_j2py_unbox(row)), 32) for row in rows]

    @staticmethod
    def nearest(rows: list[int]) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, int]:
            result = {}
            for row in source:
                key = row
                value = _j2py_round(_j2py_int_to_float(_j2py_unbox(row)), 32)
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def floors(rows: list[int]) -> dict[int, float]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, float]:
            result = {}
            for row in source:
                key = row
                value = _j2py_floor(float(_j2py_unbox(row)))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def same_floor(rows: list[int]) -> dict[int, bool]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, bool]:
            result = {}
            for row in source:
                key = row
                value = _j2py_floor(float(_j2py_unbox(row))) == float(9007199254740993)
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def rounded_float(n: float) -> bool:
        return n == 4611686568183201792.0

    @staticmethod
    def rounded_double(n: float) -> bool:
        return n == 9007199254740992.0

    @staticmethod
    def precision(rows: list[int]) -> dict[bool, bool]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[bool, bool]:
            result = {}
            for row in source:
                key = StreamToMap.rounded_float(_j2py_int_to_float(_j2py_unbox(row)))
                value = StreamToMap.rounded_double(float(_j2py_unbox(row)))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def same_float(n: float) -> bool:
        return n == _j2py_int_to_float(16777217)

    @staticmethod
    def same_double(n: float) -> bool:
        return float(9007199254740993) == n

    @staticmethod
    def minus_one(n: float) -> bool:
        return n == _j2py_int_to_float(-1)

    @staticmethod
    def signed(rows: list[int]) -> dict[int, bool]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, bool]:
            result = {}
            for row in source:
                key = row
                value = StreamToMap.minus_one(_j2py_int_to_float(_j2py_unbox(row)))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def promoted(rows: list[int]) -> dict[bool, bool]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[bool, bool]:
            result = {}
            for row in source:
                key = StreamToMap.same_float(_j2py_int_to_float(_j2py_unbox(row)))
                value = StreamToMap.same_double(float(_j2py_unbox(row)))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def pick(n: int) -> int:
        return n

    @staticmethod
    def observed(rows: list[int]) -> dict[int, int]:

        def _j2py_to_map_1(source: Iterable[int]) -> dict[int, int]:
            result = {}
            for row in source:
                key = row
                _receiver = StreamToMap()
                value = StreamToMap.pick(_j2py_unbox(row))
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return _j2py_to_map_1(rows)

    @staticmethod
    def nested(xs: list[int], ys: list[int]) -> list[dict[int, int]]:

        def _j2py_to_map_1(source: Iterable[int], item: int) -> dict[Any, Any]:
            result = {}
            for item_2 in source:
                if not (item_2 > item):
                    continue
                key = item_2
                value = item
                if value is None:
                    raise AttributeError("null value in Collectors.toMap")
                if key in result:
                    raise RuntimeError("duplicate key in Collectors.toMap")
                result[key] = value
            return result
        return [_j2py_to_map_1(ys, item) for item in xs]
