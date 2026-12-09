"""`BusInteractionsMixin`: what a `UseFramework` mixes in to register an `Interaction`.

    @sales.interaction
    class BuyTicket(Interaction[PurchaseState]): ...

The class is one ApplicationService answering every DTO its declaration lists: the methods it
wrote, and the `start`, `read`, `heartbeat` and `presence` the base answers for it.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar, overload

from sincpro_framework.interactions.domain import exceptions
from sincpro_framework.interactions.entrypoint.interaction import Interaction

InteractionT = TypeVar("InteractionT", bound=type)


class BusInteractionsMixin:
    """What a `UseFramework` adds to register interactions."""

    if TYPE_CHECKING:

        @property
        def name(self) -> str:
            """The bus's name — declared for the type checker; `UseFramework` defines it."""
            ...

        def app_service(self, dto: Any, replaces: type | None = None) -> Callable[[Any], Any]:
            """Register an ApplicationService — `UseFramework` defines it."""
            ...

    @overload
    def interaction(self, cls: InteractionT) -> InteractionT: ...

    @overload
    def interaction(self, cls: None = None) -> Callable[[InteractionT], InteractionT]: ...

    def interaction(self, cls: Any = None) -> Any:
        """Register the class as this bounded context's interaction: each of its operations is
        a use case of the bus. Registered after the bus was built, it answers from the next
        execution, as any use case does.

        An interaction belongs to one bounded context: registered on another, it is refused.
        """

        def decorator(decorated: InteractionT) -> InteractionT:
            if not (issubclass(decorated, Interaction) and "declaration" in vars(decorated)):
                raise exceptions.ProgrammingError(
                    f"{decorated.__name__} declares no state: "
                    f"class {decorated.__name__}(Interaction[PurchaseState])"
                )
            registered_on = vars(decorated).get("bounded_context")
            if registered_on not in (None, self.name):
                raise exceptions.ProgrammingError(
                    f"{decorated.__name__} is registered on {registered_on}. An interaction "
                    "belongs to one bounded context; another one writes its own class."
                )
            decorated.bounded_context = self.name
            return self.app_service(list(decorated.declaration.steps))(decorated)

        return decorator if cls is None else decorator(cls)
