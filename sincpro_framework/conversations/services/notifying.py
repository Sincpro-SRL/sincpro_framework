"""Whoever follows a conversation told what a message event says — by a subscriber of the
messages' events, after the message was saved: posting is never slower nor refused because
somebody is to be told, and a notification that fails is retried by the event's delivery, not by
the person who wrote.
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
    Subscription,
    SubscriptionReason,
)
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import All, Condition, Criteria, Pagination
from sincpro_framework.messages import MessageContent
from sincpro_framework.sincpro_logger import logger

EXCERPT_MAX = 140
"""How much of a message's text its notification carries."""


def _followed(
    repository: IRepository,
    subscription_class: type[Subscription],
    event: MessageEvent,
    following: list[Subscription],
    who: list[tuple[str, SubscriptionReason]],
) -> None:
    """Each of `who` follows the record with its reason — unless they already follow it,
    muted included."""
    known = {one.subscriber for one in following}
    for subscriber, reason in who:
        if subscriber and subscriber not in known:
            repository.save(
                subscription_class(
                    subject_type=event.subject_type,
                    subject_id=event.subject_id,
                    subscriber=subscriber,
                    reason=reason,
                )
            )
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


def notify(
    repository: IRepository,
    event: MessageEvent,
    subscription_class: type[Subscription],
    notification_class: type[Notification],
    receives: Callable[[Subscription], bool],
    channels_for: Callable[[Subscription], list[tuple[Channel, str]]],
    mentioned: list[str] = [],  # noqa: B006 - read, never changed
    message_class: type[Message] = Message,
) -> list[Notification]:
    """The notifications `event` makes, saved, and sent through each recipient's channels.

    1. An event told before — a broker delivers at least once — tells nobody again.
    1.1 A post makes its author a follower (`AUTHOR`) and the people it names (`mentioned`)
       followers too (`MENTIONED`), unless they already follow it — muted included. A person
       named is told of this post as well.
    2. Each follower of the record, but the one who did it, not muted, whom `receives` lets in:
       one notification, with the reason they follow it.
    3. Through each `(channel, address)` of `channels_for(follower)`: sent, the delivery kept on
       the notification — a channel that raises is a `FAILED` delivery, the others still sent.
    Final: every notification saved.
    """
    told = repository.fetch_all(
        notification_class,
        Criteria(
            selection=Condition(field="event_id", value=event.id),
            pagination=Pagination(limit=1),
        ),
    )
    if told:
        return []
    actor = event.actor or ""
    about = All(
        all=[
            Condition(field="subject_type", value=event.subject_type),
            Condition(field="subject_id", value=event.subject_id),
        ]
    )
    following = list(repository.fetch_all(subscription_class, Criteria(selection=about)))
    if event.change == MessageChange.POSTED:
        _followed(
            repository,
            subscription_class,
            event,
            following,
            [(actor, SubscriptionReason.AUTHOR)]
            + [(one, SubscriptionReason.MENTIONED) for one in mentioned],
        )
        following = list(repository.fetch_all(subscription_class, Criteria(selection=about)))
    content = _content(repository, message_class, event)
    text = " ".join(content.plain().split())
    excerpt = text if len(text) <= EXCERPT_MAX else f"{text[:EXCERPT_MAX]}…"
    made: list[Notification] = []
    for subscription in following:
        if (
            subscription.muted
            or subscription.subscriber == actor
            or not receives(subscription)
        ):
            continue
        notification = notification_class(
            recipient=subscription.subscriber,
            subject_type=event.subject_type,
            subject_id=event.subject_id,
            message_id=event.entity_id,
            event_id=event.id,
            change=event.change,
            reason=subscription.reason,
            actor=actor,
            excerpt=excerpt,
        )
        deliveries: list[Delivery] = []
        for channel, address in channels_for(subscription):
            outbound = OutboundMessage(
                channel=channel.name,
                recipient=subscription.subscriber,
                address=address,
                subject_type=event.subject_type,
                subject_id=event.subject_id,
                message_id=event.entity_id,
                body=content.body,
                format=content.format,
                files=list(content.files),
                blocks=list(content.blocks),
            )
            try:
                deliveries.append(channel.send(outbound))
            except Exception as error:
                logger.warning(
                    f"channel {channel.name} failed for {subscription.subscriber}: {error}"
                )
                deliveries.append(
                    Delivery(
                        channel=channel.name, status=DeliveryStatus.FAILED, detail=str(error)
                    )
                )
        notification.deliveries = deliveries
        repository.save(notification)
        made.append(notification)
    return made


def follow(
    repository: IRepository,
    subscription_class: type[Subscription],
    subject: tuple[str, str],
    subscriber: str,
    muted: bool,
    following: bool = True,
) -> Subscription | None:
    """`subscriber` follows the record's conversation — or mutes it, which stays, so posting
    again does not follow it again —, or stops following it (`following=False`): none then,
    and posting there again follows it again."""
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
    subscription.muted = muted
    repository.save(subscription)
    return subscription
