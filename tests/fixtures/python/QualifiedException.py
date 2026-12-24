from __future__ import annotations


class QualifiedException:

    @staticmethod
    def price(cents: int) -> int:
        if cents < 0:
            raise ValueError("negative price")
        return cents


class NegativePrice(ValueError):
    pass
