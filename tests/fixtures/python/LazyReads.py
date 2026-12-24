from __future__ import annotations

from j2py_runtime import _j2py_array_get, _j2py_array_length, _j2py_signed


class LazyReads:

    @staticmethod
    def load(values: list[int]) -> list[int]:
        if values is None:
            raise ValueError("unexpected read")
        return values

    @staticmethod
    def both(enabled: bool, values: list[int]) -> bool:
        i = 0
        if enabled:
            _j2py_arr_2 = LazyReads.load(values)
            i += 1
            _j2py_choice_3 = _j2py_array_get(_j2py_arr_2, i) > 0
        else:
            _j2py_choice_3 = False
        return _j2py_choice_3

    @staticmethod
    def either(enabled: bool, values: list[int]) -> bool:
        i = 0
        if enabled:
            _j2py_choice_2 = True
        else:
            _j2py_arr_1 = LazyReads.load(values)
            _j2py_index_1 = i
            i += 1
            _j2py_value_1 = _j2py_array_get(_j2py_arr_1, _j2py_index_1)
            _j2py_choice_2 = _j2py_value_1 > 0
        return _j2py_choice_2

    @staticmethod
    def choose(enabled: bool, yes: list[int], no: list[int]) -> int:
        i = 0
        if enabled:
            _j2py_arr_2 = LazyReads.load(yes)
            i += 1
            _j2py_choice_4 = _j2py_array_get(_j2py_arr_2, i)
        else:
            _j2py_arr_3 = LazyReads.load(no)
            _j2py_index_3 = i
            i += 1
            _j2py_value_3 = _j2py_array_get(_j2py_arr_3, _j2py_index_3)
            _j2py_choice_4 = _j2py_value_3
        result = _j2py_choice_4
        return _j2py_signed(result + i, 32)

    @staticmethod
    def nested(first: bool, second: bool, values: list[int]) -> bool:
        i = 0
        if first:
            if second:
                _j2py_choice_3 = True
            else:
                _j2py_arr_2 = LazyReads.load(values)
                i += 1
                _j2py_choice_3 = _j2py_array_get(_j2py_arr_2, i) > 0
            _j2py_choice_4 = (_j2py_choice_3)
        else:
            _j2py_choice_4 = False
        return _j2py_choice_4

    @staticmethod
    def alternative(first: bool, second: bool, values: list[int]) -> int:
        i = 0
        if first:
            return 7
        else:
            if second:
                _j2py_arr_2 = LazyReads.load(values)
                i += 1
                _j2py_choice_3 = _j2py_array_get(_j2py_arr_2, i) > 0
            else:
                _j2py_choice_3 = False
            if _j2py_choice_3:
                return i
        return i

    @staticmethod
    def count(values: list[int]) -> int:
        i = 0
        count = 0
        while True:
            if i < _j2py_array_length(values):
                _j2py_arr_1 = values
                _j2py_index_1 = i
                i += 1
                _j2py_value_1 = _j2py_array_get(_j2py_arr_1, _j2py_index_1)
                _j2py_choice_2 = _j2py_value_1 > 0
            else:
                _j2py_choice_2 = False
            if not (_j2py_choice_2):
                break
            count += 1
            if count > _j2py_array_length(values):
                return -1
        return count
