from __future__ import annotations

from j2py_runtime import _j2py_is_empty


class BooleanEmptiness:
    # final

    @staticmethod
    def snapshot(text: str) -> bool:
        return text is not None and not _j2py_is_empty(text)

    @staticmethod
    def assigned(items: list[str]) -> bool:
        present = not _j2py_is_empty(items)
        return present

    @staticmethod
    def has_tags(tags: set[str]) -> bool:
        return not _j2py_is_empty(tags)

    @staticmethod
    def has_keys(counts: dict[str, int]) -> bool:
        return counts is not None and not _j2py_is_empty(counts)
