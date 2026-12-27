from __future__ import annotations


class ChainedStreamMaps:

    @staticmethod
    def add_then_double(rows: list[int]) -> list[int]:
        return [total * 2 for row in rows for total in [row + 1]]

    @staticmethod
    def filter_between_maps(rows: list[int]) -> list[int]:
        return [total * total for row in rows if row > 0 for total in [row + 1] if total * 2 > 4]
