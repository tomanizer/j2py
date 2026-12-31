from __future__ import annotations

from j2py_runtime import _j2py_is_empty, _j2py_string_value


class PatternMatchSwitch:

    def describe(self, obj: object) -> str:

        def _j2py_switch_1(_j2py_subject: object) -> str:
            match _j2py_subject:
                case int() as i:
                    return f"int: {_j2py_string_value(i)}"
                case str() as s if _j2py_is_empty(s):
                    return "empty string"
                case str() as s:
                    return f"string: {_j2py_string_value(s)}"
                case None:
                    return "null"
                case _:
                    return f"other: {_j2py_string_value(obj)}"
        result = _j2py_switch_1(obj)
        return result
