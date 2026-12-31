"""`BusInteractionsMixin`: what a `BoundedContext` mixes in to register an `Interaction`.

    @sales.interaction
    class BuyTicket(Interaction[PurchaseState]):
        @sales.interaction.operation
        def validate(self, dto: ValidatePurchase) -> Quote: ...

The class is one ApplicationService answering every DTO its declaration lists: the methods it
marked, and the `start`, `read`, `list`, `heartbeat` and `presence` the base answers for it.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar, overload

from sincpro_framework.interactions.domain import exceptions
from sincpro_framework.interactions.domain.method import mark_operation, marked_by
from sincpro_framework.interactions.entrypoint.interaction import Interaction

InteractionT = TypeVar("InteractionT", bound=type)


class InteractionRegistration:
    """`billing.interaction`: registers an interaction class on the bus, and marks the methods it
    exposes as operations.

        @sales.interaction
        class BuyTicket(Interaction[PurchaseState]):
            @sales.interaction.operation
            def validate(self, dto: ValidatePurchase) -> Quote: ...

            def priced(self, seats: list[str]) -> int: ...      # no mark: a method of its own

    `start`, `read`, `list`, `heartbeat` and `presence` are the base's operations: answered
    for a class that does not write them, and still operations when it does.
    """

    def __init__(self, bounded_context: "BusInteractionsMixin") -> None:
        self._bounded_context = bounded_context

    def operation[F: Callable[..., Any]](self, method: F) -> F:
        """Mark `method` as an operation of its interaction — a use case of this bus, on every
        wire the class is published on. Written above any other decorator of the method."""
        return mark_operation(method, self._bounded_context.name)

    @overload
    def __call__(self, cls: InteractionT) -> InteractionT: ...

    @overload
    def __call__(self, cls: None = None) -> Callable[[InteractionT], InteractionT]: ...

    def __call__(self, cls: Any = None) -> Any:
        """Register the class as this bounded context's interaction: each of its operations is
        a use case of the bus. Registered after the bus was built, it answers from the next
        execution, as any use case does.

        An interaction belongs to one bounded context: registered on another, or with a method
        another bus marked, it is refused.
        """
        bounded_context = self._bounded_context

        def decorator(decorated: InteractionT) -> InteractionT:
            if not (issubclass(decorated, Interaction) and "declaration" in vars(decorated)):
                raise exceptions.ProgrammingError(
                    f"{decorated.__name__} declares no state: "
                    f"class {decorated.__name__}(Interaction[PurchaseState])"
                )
            registered_on = vars(decorated).get("bounded_context")
            if registered_on not in (None, bounded_context.name):
                raise exceptions.ProgrammingError(
                    f"{decorated.__name__} is registered on {registered_on}. An interaction "
                    "belongs to one bounded context; another one writes its own class."
                )
            for step in decorated.declaration.steps.values():
                marked = marked_by(step.method)
                if marked not in (None, bounded_context.name):
                    raise exceptions.ProgrammingError(
                        f"{decorated.__name__}.{step.member} is marked by {marked}"
                        f".interaction.operation and the class is registered on {bounded_context.name}: "
                        f"@{bounded_context.name}.interaction.operation"
                    )
            decorated.bounded_context = bounded_context.name
            return bounded_context.app_service(list(decorated.declaration.steps))(decorated)

        return decorator if cls is None else decorator(cls)


class BusInteractionsMixin:
    """What a `BoundedContext` adds to register interactions."""

    if TYPE_CHECKING:

        @property
        def name(self) -> str:
            """The bus's name — declared for the type checker; `BoundedContext` defines it."""
            ...

        def app_service(self, dto: Any, replaces: type | None = None) -> Callable[[Any], Any]:
            """Register an ApplicationService — `BoundedContext` defines it."""
            ...

    @property
    def interaction(self) -> InteractionRegistration:
        """`@billing.interaction` registers an interaction class; `@billing.interaction.operation`
        marks each method it exposes (`InteractionRegistration`)."""
        return InteractionRegistration(self)
