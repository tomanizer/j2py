from __future__ import annotations

from j2py_runtime import _j2py_index_of, _j2py_last_index_of, _j2py_list_index_of


class IndexSearch:

    def first(self, names: list[str], name: str) -> int:
        return _j2py_list_index_of(names, name)

    def last(self, names: list[str], name: str) -> int:
        return _j2py_list_index_of(names, name, last=True)

    def last_dot(self, path: str) -> int:
        return _j2py_last_index_of(path, ".")

    def dot_before(self, path: str, end: int) -> int:
        return _j2py_last_index_of(path, ".", end)

    def code_point(self, text: str, code: int) -> int:
        return _j2py_index_of(text, code)
