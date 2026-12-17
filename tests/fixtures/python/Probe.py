from __future__ import annotations


class Probe:

    @staticmethod
    def bump(n: int) -> int:
        return n + 1

    @staticmethod
    def remainder(n: int) -> int:
        return n % 3

    @staticmethod
    def half(n: int) -> int:
        return n // 2

    @staticmethod
    def length(s: str) -> int:
        return len(s)

    @staticmethod
    def label(s: str) -> str:
        return f"value={s}"

    @staticmethod
    def lookup(values: list[int], i: int) -> int:
        return values[i]
