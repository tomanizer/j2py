from __future__ import annotations

from typing import cast

from j2py_runtime import _j2py_same_reference


class EqualsHash:
    class Key:
        def __init__(self) -> None:
            self.id_: int = 0

        # @Override
        def equals(self, o: object) -> bool:
            return (
            self is o
            or isinstance(o, EqualsHash.Key) and cast(EqualsHash.Key, o).id_ == self.id_
        )  # cast: (Key)

        def __eq__(self, other: object) -> bool:
            return self.equals(other)

        # @Override
        def hash_code(self) -> int:
            return self.id_

        def __hash__(self) -> int:
            return self.hash_code()

    class Marker:

        # @Override
        def equals(self, o: object) -> bool:
            return self is o

        def __eq__(self, other: object) -> bool:
            return self.equals(other)

        def __hash__(self) -> int:
            return super().__hash__()

    @staticmethod
    def equal(left: EqualsHash.Key, right: EqualsHash.Key) -> bool:
        return left.equals(right)

    @staticmethod
    def same(left: EqualsHash.Key, right: EqualsHash.Key) -> bool:
        return left is right

    @staticmethod
    def same_item(left: object, right: object) -> bool:
        return _j2py_same_reference(left, right)
