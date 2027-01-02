from __future__ import annotations


class BooleanConversions:

    def primitive(self, value: bool) -> bool:
        return (value)

    def text(self, value: str) -> bool:
        return (lambda v: v is not None and v.lower() == 'true')(value)

    def parse(self, value: str) -> bool:
        return (lambda v: v is not None and v.lower() == 'true')(value)
