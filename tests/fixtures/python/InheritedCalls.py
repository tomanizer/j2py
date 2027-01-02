from __future__ import annotations

from j2py_runtime import _j2py_signed


class InheritedCalls:
    class Account:
        def __init__(self) -> None:
            self.balance: int = 0

        def get_balance(self) -> int:
            return self.balance

        def deposit(self, amount: int) -> None:
            self.balance = _j2py_signed(self.balance + amount, 32)

        @staticmethod
        def limit() -> int:
            return 1000

    class Savings(Account):
        def __init__(self) -> None:
            super().__init__()
            self.opening: int = self.get_balance()

        def multiply(self, factor: int) -> None:
            if self.get_balance() < InheritedCalls.Account.limit():
                self.deposit(self.get_balance() * factor)
