"""A session a client drives: one class, its state in the context store, its methods on the bus.

    from sincpro_framework.interactions import Interaction, InteractionCommand

    @sales.interaction
    class BuyTicket(Interaction[PurchaseState]):
        owned_by = ()                                  # everybody's; the default is one user
        transitions = {"new": {"validate", "release"}, "quoted": {"hold", "release"}}

        def validate(self, dto: ValidatePurchase) -> Quote:
            quote = self.feature_bus(CommandQuote(dto.seats), Quote)
            self.state.quote = quote
            self.state.status = "quoted"
            return quote

    sales(BuyTicket.Start())                            # generated when start is not written
    sales(ValidatePurchase(id=opened.id, version=opened.version, seats=["a"]))

Whose it is comes from the context of the call (`owned_by`), never from the DTO. The same user
on two devices shares one entry and loses a stale `version` with `EntryConflict`. Two users do
not, unless `owned_by` is `()` or the keys an API puts on the context (`("api_key",)`).

`Interaction` is loaded on first use. The bus imports this package to register sessions, and
`Interaction` reaches `ddd`: a service that never asked for that vocabulary must not load it.
"""

from typing import TYPE_CHECKING

from sincpro_framework.interactions.command import InteractionCommand

if TYPE_CHECKING:
    from sincpro_framework.interactions.interaction import Interaction, InteractionNotFound

__all__ = ["Interaction", "InteractionCommand", "InteractionNotFound"]


def __getattr__(name: str) -> object:
    """The session class, when a caller asks for it. Not at import: see the module note."""
    if name == "Interaction":
        from sincpro_framework.interactions.interaction import Interaction

        return Interaction
    if name == "InteractionNotFound":
        from sincpro_framework.interactions.interaction import InteractionNotFound

        return InteractionNotFound
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
