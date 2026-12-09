"""`BusActorsMixin`: what a `UseFramework` mixes in to register an `Actor`.

    @sales.actor
    class BuyTicket(Actor[PurchaseState]): ...

The class is one ApplicationService answering every DTO its declaration lists: the methods it
wrote, and the `start`, `read`, `heartbeat` and `presence` the base answers for it.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar, overload

from sincpro_framework.actors.domain import exceptions
from sincpro_framework.actors.entrypoint.actor import Actor

ActorT = TypeVar("ActorT", bound=type)


class BusActorsMixin:
    """What a `UseFramework` adds to register actors."""

    if TYPE_CHECKING:

        @property
        def name(self) -> str:
            """The bus's name — declared for the type checker; `UseFramework` defines it."""
            ...

        def app_service(self, dto: Any, replaces: type | None = None) -> Callable[[Any], Any]:
            """Register an ApplicationService — `UseFramework` defines it."""
            ...

    @overload
    def actor(self, cls: ActorT) -> ActorT: ...

    @overload
    def actor(self, cls: None = None) -> Callable[[ActorT], ActorT]: ...

    def actor(self, cls: Any = None) -> Any:
        """Register the class as this bounded context's actor: each of its operations is
        a use case of the bus. Registered after the bus was built, it answers from the next
        execution, as any use case does.

        An actor belongs to one bounded context: registered on another, it is refused.
        """

        def decorator(decorated: ActorT) -> ActorT:
            if not (issubclass(decorated, Actor) and "declaration" in vars(decorated)):
                raise exceptions.ProgrammingError(
                    f"{decorated.__name__} declares no state: "
                    f"class {decorated.__name__}(Actor[PurchaseState])"
                )
            registered_on = vars(decorated).get("bounded_context")
            if registered_on not in (None, self.name):
                raise exceptions.ProgrammingError(
                    f"{decorated.__name__} is registered on {registered_on}. An actor "
                    "belongs to one bounded context; another one writes its own class."
                )
            decorated.bounded_context = self.name
            return self.app_service(list(decorated.declaration.steps))(decorated)

        return decorator if cls is None else decorator(cls)
