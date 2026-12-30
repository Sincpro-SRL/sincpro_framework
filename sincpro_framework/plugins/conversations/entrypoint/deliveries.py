"""What went out through each channel, as its provider tells it — a receipt a webhook brings, and
what never went out sent again.

    class ResponseShopDelivery(ResponseDelivery[Delivery]): pass
    class CommandRecordShopDelivery(RecordDelivery[ResponseShopDelivery]): pass
    class ResponseShopDeliveries(ResponseDeliveries[Delivery]): pass
    class CommandResendShopDeliveries(ResendDeliveries[ResponseShopDeliveries]): pass

    @shop.feature([CommandRecordShopDelivery, CommandResendShopDeliveries])
    class ShopDeliveries(ChannelDeliveries):
        message_class = ShopMessage

        def channels(self) -> list[Channel]:
            return [self.email, self.whatsapp]

A provider's webhook becomes one call — `CommandRecordShopDelivery(channel="whatsapp",
external_id="wamid.1", status=DeliveryStatus.READ)` —, a cron resends what stayed queued or
failed: `CommandResendShopDeliveries(older_than=timedelta(minutes=5))`.
"""

from datetime import timedelta
from typing import Any, ClassVar

from pydantic import Field

from sincpro_framework.ddd import IRepository
from sincpro_framework.plugins.conversations.domain import exceptions
from sincpro_framework.plugins.conversations.domain.channels import Channel, Delivery, Receipt
from sincpro_framework.plugins.conversations.domain.message import DeliveryStatus, Message
from sincpro_framework.plugins.conversations.services import delivering
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature


class ResponseDelivery[D](DataTransferObject):
    """The delivery a receipt named, as it is after it."""

    delivery: D


class ResponseDeliveries[D](DataTransferObject):
    """The deliveries a call handed to their channels again."""

    deliveries: list[D]


class RecordDelivery[R: DataTransferObject](DataTransferObject):
    """What a provider tells of something it sent: the delivery it names on that channel —
    by our `key` (the `OutboundMessage.key` the send handed over, when the provider echoes it),
    else by its own id —, moved forward, never back. One that names no delivery is not found
    (404): a receipt that outran the send it answers is told again by its provider.

    CommandRecordShopDelivery(channel="whatsapp", external_id="wamid.1", status=DeliveryStatus.READ)
    CommandRecordShopDelivery(channel="email", key="0193…", status=DeliveryStatus.DELIVERED)
    """

    channel: str
    external_id: str = ""
    key: str = ""
    status: DeliveryStatus
    detail: str = ""


class ResendDeliveries[R: DataTransferObject](DataTransferObject):
    """Send again what never went out — queued or failed, older than `older_than`, tried fewer
    than `max_attempts` times —, the oldest first, at most `limit`. One whose message is gone,
    or whose channel nobody names, fails for good."""

    older_than: timedelta = timedelta(minutes=5)
    limit: int = Field(default=100, ge=1, le=1000)
    max_attempts: int = Field(default=5, ge=1, le=100)


def _response(dto: Any) -> type:
    """The response the DTO named in its base."""
    for klass in type(dto).__mro__:
        generic = getattr(klass, "__pydantic_generic_metadata__", None) or {}
        if generic.get("origin") in (RecordDelivery, ResendDeliveries) and generic.get(
            "args"
        ):
            return generic["args"][0]
    raise exceptions.ProgrammingError(
        f"{type(dto).__name__} names no response: class {type(dto).__name__}"
        "(RecordDelivery[ResponseShopDelivery])"
    )


class ChannelDeliveries(Feature):
    """Answers `RecordDelivery` — a provider's receipt — and `ResendDeliveries` — what never
    went out, sent again through the channels the project names."""

    delivery_class: ClassVar[type[Delivery]] = Delivery
    message_class: ClassVar[type[Message]] = Message
    """Read for what a delivery sends again."""

    def channels(self) -> list[Channel]:
        """The channels a delivery is sent again through, by their name — none unless the
        project names them: a resend then hands nothing over."""
        return []

    def execute(self, dto: Any) -> Any:
        """A receipt recorded, or what never went out sent again."""
        repository = getattr(self, "repository", None)
        if not isinstance(repository, IRepository):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} writes through the dependency named 'repository', and "
                "the bus has none"
            )
        response = _response(dto)
        match dto:
            case RecordDelivery():
                moved = delivering.record(
                    repository,
                    type(self).delivery_class,
                    dto.channel,
                    dto.external_id,
                    dto.key,
                    Receipt(
                        status=dto.status, external_id=dto.external_id, detail=dto.detail
                    ),
                )
                return response(delivery=moved)
            case ResendDeliveries():
                handed = delivering.resend(
                    repository,
                    type(self).delivery_class,
                    type(self).message_class,
                    {channel.name: channel for channel in self.channels()},
                    dto.older_than,
                    dto.limit,
                    dto.max_attempts,
                )
                return response(deliveries=handed)
            case _:
                raise exceptions.ProgrammingError(
                    f"{type(self).__name__} answers RecordDelivery and ResendDeliveries, not "
                    f"{type(dto).__name__}"
                )
