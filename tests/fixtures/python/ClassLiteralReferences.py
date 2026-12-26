from __future__ import annotations

from typing import Any, Protocol

from j2py_runtime import __j2py_todo__


class ClassLiteralReferences:
    DOGS: ClassLiteralReferences.Rule = lambda value: isinstance(value, ClassLiteralReferences.Dog)
    IS_STRING: ClassLiteralReferences.Rule = lambda value: __j2py_todo__('String.class::isInstance')

    class Animal:
        pass

    class Dog(Animal):
        pass

    class Named(Protocol):
        pass

    class Rule(Protocol):
        def test(self, value: object) -> bool: ...

    class ClassRule(Protocol):
        def test(self, value: type[Any]) -> bool: ...

    @staticmethod
    def animal_rule() -> ClassLiteralReferences.Rule:
        return lambda value: isinstance(value, ClassLiteralReferences.Animal)

    @staticmethod
    def assignable_rule() -> ClassLiteralReferences.ClassRule:
        return lambda value: issubclass(value, ClassLiteralReferences.Animal)

    @staticmethod
    def owner_rule() -> ClassLiteralReferences.Rule:
        return lambda value: isinstance(value, ClassLiteralReferences)

    @staticmethod
    def animals(values: list[object]) -> list[object]:
        return [value for value in values if isinstance(value, ClassLiteralReferences.Animal)]

    @staticmethod
    def string_rule() -> ClassLiteralReferences.ClassRule:
        return lambda value: __j2py_todo__('String.class::isAssignableFrom')

    @staticmethod
    def qualified_string_rule() -> ClassLiteralReferences.Rule:
        return lambda value: __j2py_todo__('java.lang.String.class::isInstance')

    @staticmethod
    def named_rule() -> ClassLiteralReferences.Rule:
        return lambda value: __j2py_todo__('Named.class::isInstance')

    @staticmethod
    def strings(values: list[object]) -> list[object]:
        return [value for value in values if __j2py_todo__('String.class::isInstance')]
