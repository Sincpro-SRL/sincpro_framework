"""A handler that comes with interceptors of its own: registering it is all a project does.

A pipeline records its runs this way. The bus asks each handler, whatever it is, so nothing in the
core knows the name of a feature that can be left out.
"""

from collections.abc import Collection
from typing import Any

from sincpro_framework import BoundedContext, CallNext, DataTransferObject, Feature
from sincpro_framework.bus_pipeline.interceptors.interceptor import (
    BringsInterceptors,
    InterceptorRegistration,
)


class CommandCount(DataTransferObject):
    pass


class ResponseCount(DataTransferObject):
    of: str


class Order:
    pass


wrapped: list[tuple[str, str]] = []
"""The bounded context and the Command of each execution the interceptor saw."""


class Counted[T](Feature, BringsInterceptors):
    """A component that is registered with what it works on: `Counted[Order]`."""

    @classmethod
    def interceptors_of(
        cls, command: type, answered: Collection[type], bounded_context: str
    ) -> list[InterceptorRegistration]:
        def seen(dto: Any, call_next: CallNext[Any]) -> Any:
            wrapped.append((bounded_context, type(dto).__name__))
            return call_next(dto)

        return [InterceptorRegistration(seen, (command,))]

    def execute(self, dto: CommandCount) -> ResponseCount:
        return ResponseCount(of="order")


class Plain[T](Feature):
    """A component with nothing of its own to bring."""

    def execute(self, dto: CommandCount) -> ResponseCount:
        return ResponseCount(of="order")


def _answer(bus: BoundedContext) -> ResponseCount:
    wrapped.clear()
    response = bus(CommandCount(), ResponseCount)
    assert response is not None
    return response


def test_a_handler_is_wrapped_by_the_interceptors_it_brings():
    sales = BoundedContext("sales", log_after_execution=False)
    sales.feature(CommandCount)(Counted)

    assert _answer(sales).of == "order"
    assert wrapped == [("sales", "CommandCount")]


def test_one_registered_with_what_it_works_on_brings_them_too():
    sales = BoundedContext("sales", log_after_execution=False)
    sales.feature(CommandCount)(Counted[Order])

    assert _answer(sales).of == "order"
    assert wrapped == [("sales", "CommandCount")]


def test_one_with_none_of_its_own_is_registered_as_any_other():
    sales = BoundedContext("sales", log_after_execution=False)
    sales.feature(CommandCount)(Plain[Order])

    assert _answer(sales).of == "order"
    assert wrapped == []
