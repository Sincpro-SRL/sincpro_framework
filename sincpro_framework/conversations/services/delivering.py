"""What goes out through a channel, once the notification committed — and what the provider says of
it afterwards.

    send(repository, queued)                       each queued delivery handed to its channel
    record(repository, Delivery, "whatsapp", "wamid.1", Receipt(status=DeliveryStatus.READ))
    resend(repository, Delivery, ShopMessage, {"email": email}, older_than, 100)

A delivery only moves forward (`Delivery.received`): a provider that tells `delivered` after
`read` changes nothing. A channel that raises is a `FAILED` delivery and never stops the others.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sincpro_framework.conversations.domain.channels import Channel, Delivery, Receipt
from sincpro_framework.conversations.domain.message import DeliveryStatus, Message
from sincpro_framework.conversations.services.notifying import Queued, outbound_of
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    Criteria,
    Operator,
    Pagination,
    Sort,
)
from sincpro_framework.sincpro_logger import logger


def send(repository: IRepository, queued: Sequence[Queued]) -> None:
    """Each delivery handed to its channel, and what the provider answered saved on it — a
    channel that raises is a `FAILED` delivery, the others still sent."""
    for channel, delivery, outbound in queued:
        delivery.attempts += 1
        try:
            receipt = channel.send(outbound)
        except Exception as error:
            logger.warning(f"channel {channel.name} failed for {delivery.recipient}: {error}")
            receipt = Receipt(status=DeliveryStatus.FAILED, detail=str(error))
        delivery.received(receipt)
        repository.save(delivery)


def record(
    repository: IRepository,
    delivery_class: type[Delivery],
    channel: str,
    external_id: str,
    receipt: Receipt,
) -> Delivery | None:
    """The delivery the provider's id names on `channel`, moved by `receipt` — none when no
    delivery has that id. A receipt that moves nothing (a `delivered` after a `read`) writes
    nothing."""
    found: Any = repository.fetch_all(
        delivery_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="channel", value=channel),
                    Condition(field="external_id", value=external_id),
                ]
            ),
            pagination=Pagination(limit=1),
        ),
    )
    if not found:
        return None
    delivery = found[0]
    if delivery.received(receipt):
        repository.save(delivery)
    return delivery


def resend(
    repository: IRepository,
    delivery_class: type[Delivery],
    message_class: type[Message],
    channels: Mapping[str, Channel],
    older_than: timedelta,
    limit: int,
) -> list[Delivery]:
    """Hand again what never went out: deliveries still `QUEUED` or `FAILED`, older than
    `older_than` — younger ones may be on their way —, the oldest first, at most `limit`.

    1. The deliveries, by the `(status, id)` index, created before `older_than` ago.
    2. Each one's message read for what it says; a message gone, or erased, sends nothing.
    3. Sent through the channel of its name — one the caller does not name is left as it is.
    Final: the deliveries handed over.
    """
    pending: Any = repository.fetch_all(
        delivery_class,
        Criteria(
            selection=All(
                all=[
                    Condition(
                        field="status",
                        operator=Operator.IN,
                        value=[DeliveryStatus.QUEUED, DeliveryStatus.FAILED],
                    ),
                    Condition(
                        field="created_at",
                        operator=Operator.LT,
                        value=datetime.now(UTC) - older_than,
                    ),
                ]
            ),
            order=Sort.parse("id"),
            pagination=Pagination(limit=limit),
        ),
    )
    handed: list[Delivery] = []
    for delivery in pending:
        channel = channels.get(delivery.channel)
        message = repository.get(message_class, delivery.message_id)
        if channel is None or message is None or message.redacted_at is not None:
            continue
        send(
            repository,
            [
                (
                    channel,
                    delivery,
                    outbound_of(delivery, message.thread_id, message.content()),
                )
            ],
        )
        handed.append(delivery)
    return handed
