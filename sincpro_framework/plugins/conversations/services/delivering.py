"""What goes out through a channel, once the notification committed — and what the provider says of
it afterwards.

    send(repository, queued)                       each queued delivery claimed, then handed over
    record(repository, Delivery, "whatsapp", "wamid.1", "", Receipt(status=DeliveryStatus.READ))
    resend(repository, Delivery, ShopMessage, {"email": email}, older_than, 100, 5)

**Claimed before it is sent.** A delivery is read again and its attempt counted — a write that
loses to another replica's (`StaleAggregate`) means that replica sends it —, then handed to its
channel: an event handled twice at once, or a resend racing the send after a commit, sends once.
Each delivery is read again in a session of its own, never written through the unit of work that
already committed.

A delivery only moves forward on what a provider tells later (`Delivery.received`); what a send of
our own answers stands (`Delivery.sent`). A channel that raises is a `FAILED` delivery and never
stops the others.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Operator,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.exceptions import StaleAggregate
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.plugins.conversations.domain import exceptions
from sincpro_framework.plugins.conversations.domain.channels import Channel, Delivery, Receipt
from sincpro_framework.plugins.conversations.domain.message import DeliveryStatus, Message
from sincpro_framework.plugins.conversations.services.notifying import Queued, outbound_of
from sincpro_framework.sincpro_logger import logger

PENDING = (DeliveryStatus.QUEUED, DeliveryStatus.FAILED)
"""What a send, or a resend, hands over: never one a provider already took."""


def _claimed(repository: IRepository, delivery: Delivery) -> Delivery | None:
    """`delivery` read again and its attempt counted, saved — none when it went out already or
    another replica claimed it first."""
    fresh: Any = repository.get(type(delivery), delivery.id)
    if fresh is None or fresh.status not in PENDING:
        return None
    fresh.attempts += 1
    try:
        repository.save(fresh)
    except StaleAggregate:
        return None  # another replica claimed it: that one sends it
    return fresh


def send(repository: IRepository, queued: Sequence[Queued]) -> list[Delivery]:
    """Each delivery claimed, handed to its channel, and what the provider answered saved on it
    — a channel that raises is a `FAILED` delivery; a delivery that fails to be saved is logged
    and the others still go. Answers the deliveries handed over."""
    handed: list[Delivery] = []
    for channel, delivery, outbound in queued:
        try:
            claimed = _claimed(repository, delivery)
            if claimed is None:
                continue
            try:
                receipt = channel.send(outbound)
            except Exception as error:
                logger.warning(
                    f"channel {channel.name} failed for {claimed.recipient}: {error}"
                )
                receipt = Receipt(status=DeliveryStatus.FAILED, detail=str(error))
            claimed.sent(receipt)
            repository.save(claimed)
            handed.append(claimed)
        except Exception as error:  # noqa: BLE001 - one delivery never stops the others
            logger.error(
                f"delivery {delivery.id} through {channel.name} was not sent: {error!r}"
            )
    return handed


def record(
    repository: IRepository,
    delivery_class: type[Delivery],
    channel: str,
    external_id: str,
    key: str,
    receipt: Receipt,
) -> Delivery:
    """The delivery a provider's receipt names — by our `key` (the delivery's id, which the
    send handed over), else by the provider's id on `channel` —, moved by it. A receipt that
    moves nothing (a `delivered` after a `read`) writes nothing.

    One that names no delivery is `MessageNotFound` (404): a receipt can arrive before the send
    that it answers saved the provider's id, and a provider retries what was not taken.
    """
    if key:
        held: Any = repository.get(delivery_class, key)
        found = [held] if held is not None and held.channel == channel else []
    else:
        found = list(
            repository.search(
                delivery_class,
                Criteria(
                    selection=All(
                        all=[
                            Condition(field="channel", value=channel),
                            Condition(field="external_id", value=external_id),
                        ]
                    ),
                    pagination=Pagination(limit=1),
                    count=CountMode.NONE,
                ),
            ).items
        )
    if not found:
        raise exceptions.MessageNotFound(
            str(
                MultiLanguage(
                    f"No delivery through {channel} is {key or external_id}.",
                    es=f"Ninguna entrega por {channel} es {key or external_id}.",
                )
            )
        )
    delivery = found[0]
    if delivery.received(receipt):
        repository.save(delivery)
    return delivery


def _given_up(repository: IRepository, delivery: Delivery, why: str, attempts: int) -> None:
    """`delivery` failed for good: it is never sent again."""
    delivery.status, delivery.detail, delivery.attempts = DeliveryStatus.FAILED, why, attempts
    repository.save(delivery)


def resend(
    repository: IRepository,
    delivery_class: type[Delivery],
    message_class: type[Message],
    channels: Mapping[str, Channel],
    older_than: timedelta,
    limit: int,
    max_attempts: int,
) -> list[Delivery]:
    """Hand again what never went out: deliveries still `QUEUED` or `FAILED`, tried fewer than
    `max_attempts` times, created before `older_than` ago — younger ones may be on their way —,
    the oldest first, at most `limit` of them.

    1. One page of them, by the `(status, id)` index.
    2. Their messages read, once for all, for what each says. A message gone, deleted or erased,
       or a channel nobody names, fails it for good: it is never read again.
    3. Sent as a send after a commit is: claimed, then handed over.
    Final: the deliveries handed over.
    """
    pending: Any = repository.search(
        delivery_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="status", operator=Operator.IN, value=list(PENDING)),
                    Condition(field="attempts", operator=Operator.LT, value=max_attempts),
                    Condition(
                        field="created_at",
                        operator=Operator.LT,
                        value=datetime.now(UTC) - older_than,
                    ),
                ]
            ),
            order=Sort.parse("id"),
            pagination=Pagination(limit=limit),
            count=CountMode.NONE,
        ),
    ).items
    said = repository.browse(message_class, list({one.message_id for one in pending}))
    messages = {one.id: one for one in said}
    queued: list[Queued] = []
    for delivery in pending:
        channel = channels.get(delivery.channel)
        message = messages.get(delivery.message_id)
        if channel is None:
            _given_up(
                repository, delivery, f"no channel {delivery.channel} is named", max_attempts
            )
        elif (
            message is None
            or message.redacted_at is not None
            or message.deleted_at is not None
        ):
            _given_up(repository, delivery, "its message is gone", max_attempts)
        else:
            queued.append(
                (
                    channel,
                    delivery,
                    outbound_of(delivery, message.thread_id, message.content()),
                )
            )
    return send(repository, queued)
