from __future__ import annotations

from j2py_runtime import StringBuilder, _j2py_is_empty


class BooleanEmptiness:
    # final

    def __init__(self) -> None:
        self._snapshot_info: str | None = None

    def has_snapshot(self) -> bool:
        return (
            self._snapshot_info is not None
            and not _j2py_is_empty(self._snapshot_info)
        )

    @staticmethod
    def empty(text: str) -> bool:
        return _j2py_is_empty(text)

    @staticmethod
    def snapshot(text: str) -> bool:
        return text is not None and not _j2py_is_empty(text)

    @staticmethod
    def by_capacity(c: str) -> bool:
        return _j2py_is_empty(str(StringBuilder(ord(c))))

    @staticmethod
    def by_content(text: str) -> bool:
        return _j2py_is_empty(str(StringBuilder(text)))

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
