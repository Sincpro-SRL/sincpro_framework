"""Whoever follows a conversation told what a message event says — by a subscriber of the
messages' events, after the message was saved: posting is never slower nor refused because
somebody is to be told, and a notification that fails is retried by the event's delivery, not by
the person who wrote.

    made, queued = notify(repository, event, Subscription, Notification, Delivery, …)
    once_committed(repository, partial(delivering.send, repository, queued))

A broker delivers an event at least once: every step here is safe to run again. A recipient
already told keeps its notification, a channel already queued keeps its delivery, and only what
never went out is handed back to be sent.
"""

from collections.abc import Callable
from typing import Any

from sincpro_framework.conversations.domain.channels import Channel, Delivery, OutboundMessage
from sincpro_framework.conversations.domain.message import (
    DeliveryStatus,
    Message,
    MessageChange,
    MessageEvent,
)
from sincpro_framework.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
    Subscription,
    SubscriptionReason,
)
from sincpro_framework.conversations.services.committed import apart
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Operator,
    Pagination,
)
from sincpro_framework.ddd.exceptions import DuplicateAggregate
from sincpro_framework.messages import MessageContent

EXCERPT_MAX = 140
"""How much of a message's text its notification carries."""

CHAT_REASONS = (SubscriptionReason.MEMBER, SubscriptionReason.LEFT)
"""What a chat's followers follow it for: a conversation that has any is a chat — even once
everybody left it."""

type Queued = tuple[Channel, Delivery, OutboundMessage]
"""A delivery still to send: the channel, the row, and what goes out."""


def _about(event: MessageEvent) -> All:
    """The conversation `event` was said in."""
    return All(
        all=[
            Condition(field="subject_type", value=event.subject_type),
            Condition(field="subject_id", value=event.subject_id),
        ]
    )


def _followed(
    repository: IRepository,
    subscription_class: type[Subscription],
    event: MessageEvent,
    following: list[Subscription],
    who: list[tuple[str, SubscriptionReason]],
) -> None:
    """Each of `who` follows the record with its reason — unless they already follow it,
    whatever their level."""
    known = {one.subscriber for one in following}
    for subscriber, reason in who:
        if subscriber and subscriber not in known:
            try:
                with apart(repository):
                    repository.save(
                        subscription_class(
                            subject_type=event.subject_type,
                            subject_id=event.subject_id,
                            subscriber=subscriber,
                            reason=reason,
                        )
                    )
            except DuplicateAggregate:
                pass  # another delivery of the event followed them first
            known.add(subscriber)


def _content(
    repository: IRepository, message_class: type[Message], event: MessageEvent
) -> MessageContent:
    """What the message says: the event's when it carries it, else the message's own — read
    once, for a class whose events carry a reference (`EventPayload.REFERENCE`)."""
    if event.says_something():
        return event
    message = repository.get(message_class, event.entity_id)
    return event if message is None else message.content()


def _lets_in(
    subscription: Subscription,
    actor: str,
    mentioned: list[str],
    participants: list[str] | None,
) -> bool:
    """Whether `subscription`'s level lets this event in: never the one who did it, nothing for
    `NOTHING`; `MENTIONS` only when it names them. A reply in a thread (`participants`) tells
    only the thread's participants and whoever it names — whatever their level, but
    `NOTHING`."""
    who = subscription.subscriber
    if who == actor or subscription.level is NotificationLevel.NOTHING:
        return False
    if participants is not None:
        return who in participants or who in mentioned
    return subscription.level is NotificationLevel.ALL or who in mentioned


def _taken_back(repository: IRepository, event: MessageEvent) -> bool:
    """Whether the message `event` is about was deleted or erased after it — one read of the
    message's later events, by the `(entity_id, id)` index."""
    later: Any = repository.search(
        type(event),
        Criteria(
            selection=All(
                all=[
                    Condition(field="entity_id", value=event.entity_id),
                    Condition(field="id", operator=Operator.GT, value=event.id),
                    Condition(
                        field="change",
                        operator=Operator.IN,
                        value=[MessageChange.DELETED, MessageChange.REDACTED],
                    ),
                ]
            ),
            pagination=Pagination(limit=1),
            count=CountMode.NONE,
        ),
    ).items
    return bool(later)


def _notification(
    repository: IRepository,
    notification_class: type[Notification],
    event: MessageEvent,
    subscription: Subscription,
    excerpt: str,
) -> Notification | None:
    """`subscription`'s notification of `event`, saved — none when another delivery of the
    event saved it first."""
    notification = notification_class(
        recipient=subscription.subscriber,
        subject_type=event.subject_type,
        subject_id=event.subject_id,
        message_id=event.entity_id,
        thread_id=event.thread_id,
        event_id=event.id,
        change=event.change,
        reason=subscription.reason,
        actor=event.actor or "",
        excerpt=excerpt,
    )
    try:
        with apart(repository):
            repository.save(notification)
    except DuplicateAggregate:
        return None
    return notification


def outbound_of(
    delivery: Delivery, thread_id: str, content: MessageContent
) -> OutboundMessage:
    """What `delivery` sends: `content`, said in `thread_id`, to its address, keyed by its id."""
    return OutboundMessage(
        channel=delivery.channel,
        recipient=delivery.recipient,
        address=delivery.address,
        key=delivery.id,
        subject_type=delivery.subject_type,
        subject_id=delivery.subject_id,
        message_id=delivery.message_id,
        thread_id=thread_id,
        body=content.body,
        format=content.format,
        files=list(content.files),
        blocks=list(content.blocks),
    )


def _queued(
    repository: IRepository,
    delivery_class: type[Delivery],
    event: MessageEvent,
    content: MessageContent,
    reached: list[tuple[Subscription, Notification]],
    channels_for: Callable[[Subscription], list[tuple[Channel, str]]],
) -> list[Queued]:
    """Each notification through each of its channels: the delivery there, or a new one queued
    — what is still queued, with what it sends. No channel, no read: a context that tells
    through none never touches the deliveries."""
    routes = [
        (notification, channel, address)
        for subscription, notification in reached
        for channel, address in channels_for(subscription)
    ]
    if not routes:
        return []
    held: dict[tuple[str, str], Any] = {
        (one.notification_id, one.channel): one
        for one in repository.fetch_all(
            delivery_class,
            Criteria(
                selection=Condition(
                    field="notification_id",
                    operator=Operator.IN,
                    value=sorted({notification.id for notification, _, _ in routes}),
                )
            ),
        )
    }
    queued: list[Queued] = []
    for notification, channel, address in routes:
        delivery = held.get((notification.id, channel.name))
        if delivery is None:
            delivery = delivery_class(
                notification_id=notification.id,
                recipient=notification.recipient,
                channel=channel.name,
                address=address,
                subject_type=event.subject_type,
                subject_id=event.subject_id,
                message_id=event.entity_id,
            )
            try:
                with apart(repository):
                    repository.save(delivery)
            except DuplicateAggregate:
                continue  # another delivery of the event queued it first
        if delivery.status is DeliveryStatus.QUEUED:
            queued.append(
                (channel, delivery, outbound_of(delivery, event.thread_id, content))
            )
    return queued


def notify(
    repository: IRepository,
    event: MessageEvent,
    subscription_class: type[Subscription],
    notification_class: type[Notification],
    delivery_class: type[Delivery],
    receives: Callable[[Subscription], bool],
    channels_for: Callable[[Subscription], list[tuple[Channel, str]]],
    mentioned: list[str] = [],  # noqa: B006 - read, never changed
    message_class: type[Message] = Message,
    participants: list[str] | None = None,
) -> tuple[list[Notification], list[Queued]]:
    """The notifications `event` makes, and the deliveries still to send once they committed.

    0. A message deleted or erased since — a redelivery after it — tells nobody: what it said
       never goes out.
    1. A post makes its author a follower (`AUTHOR`) and the people it names (`mentioned`)
       followers too (`MENTIONED`), unless they already follow it, whatever their level — in
       a record's conversation: a chat's followers are its members (and who left it), and
       naming somebody who is not one never lets them in.
    2. Who is told: each follower but the one who did it, whose level lets it in
       (`NotificationLevel`) — and, for a reply in a thread, only the thread's `participants`
       and whoever it names —, and whom `receives` lets in.
    3. One notification per recipient and event: a recipient a delivery of the event already
       told keeps the one it has; the others get theirs.
    4. One delivery per notification and channel (`channels_for`), queued; the ones already
       there are kept. Every delivery still queued goes back with what it sends.
    Final: the notifications made by this call, and the deliveries to send.
    """
    told = {
        one.recipient: one
        for one in repository.fetch_all(
            notification_class,
            Criteria(selection=Condition(field="event_id", value=event.id)),
        )
    }
    if _taken_back(repository, event):
        return [], []
    following = list(
        repository.fetch_all(subscription_class, Criteria(selection=_about(event)))
    )
    a_chat = any(one.reason in CHAT_REASONS for one in following)
    if event.change == MessageChange.POSTED and not a_chat:
        _followed(
            repository,
            subscription_class,
            event,
            following,
            [(event.actor or "", SubscriptionReason.AUTHOR)]
            + [(one, SubscriptionReason.MENTIONED) for one in mentioned],
        )
        following = list(
            repository.fetch_all(subscription_class, Criteria(selection=_about(event)))
        )
    content = _content(repository, message_class, event)
    text = " ".join(content.plain().split())
    excerpt = text if len(text) <= EXCERPT_MAX else f"{text[:EXCERPT_MAX]}…"
    made: list[Notification] = []
    reached: list[tuple[Subscription, Notification]] = []
    for subscription in following:
        if not _lets_in(
            subscription, event.actor or "", mentioned, participants
        ) or not receives(subscription):
            continue
        notification = told.get(subscription.subscriber)
        if notification is None:
            notification = _notification(
                repository, notification_class, event, subscription, excerpt
            )
            if notification is None:
                continue
            made.append(notification)
        reached.append((subscription, notification))
    return made, _queued(repository, delivery_class, event, content, reached, channels_for)


def follow(
    repository: IRepository,
    subscription_class: type[Subscription],
    subject: tuple[str, str],
    subscriber: str,
    level: NotificationLevel,
    following: bool = True,
) -> Subscription | None:
    """`subscriber` follows the conversation, told what `level` says — `NOTHING` stays, so
    posting again does not change their choice —, or stops following it (`following=False`):
    none then, and posting there again follows it again."""
    found: Any = repository.fetch_all(
        subscription_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subject_type", value=subject[0]),
                    Condition(field="subject_id", value=subject[1]),
                    Condition(field="subscriber", value=subscriber),
                ]
            )
        ),
    )
    subscription = (
        found[0]
        if found
        else subscription_class(
            subject_type=subject[0],
            subject_id=subject[1],
            subscriber=subscriber,
            reason=SubscriptionReason.MANUAL,
        )
    )
    if not following:
        if found:
            repository.remove(subscription)
        return None
    subscription.level = level
    repository.save(subscription)
    return subscription
