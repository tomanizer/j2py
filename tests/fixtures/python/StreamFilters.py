from __future__ import annotations


class StreamFilters:

    @staticmethod
    def select(xs: list[int]) -> list[int]:
        return [item for item in xs if (item == 1 or item == 2) and item > 1]

    @staticmethod
    def range_(xs: list[int], strict: bool) -> list[int]:
        return [item for item in xs if (item > 2 if strict else item > 0) and item < 4]
