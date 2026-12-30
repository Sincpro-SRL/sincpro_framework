"""A message that arrived through a channel — a WhatsApp reply, an email answered — taken into the
conversation once, whatever times its provider calls the webhook again.

    receive(repo, SalesMessage, ("sales.Order", "0192…"), "whatsapp", "wamid.1",
            ("contact:7", "María"), MessageContent(body="¿Ya salió?"), {})
        ->  (the message, True)       received now
        ->  (the same message, False) the provider retried
"""

from collections.abc import Mapping
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import All, Condition, Criteria, Pagination
from sincpro_framework.ddd.exceptions import DuplicateAggregate
from sincpro_framework.plugins.conversations.domain.message import Message
from sincpro_framework.plugins.conversations.messages.content import MessageContent


def _held(
    repository: IRepository,
    message_class: type[Message],
    subject: tuple[str, str],
    channel: str,
    external_id: str,
) -> Message | None:
    """The message of the conversation a provider already gave this id — none the first time."""
    found: Any = repository.fetch_all(
        message_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="channel", value=channel),
                    Condition(field="external_id", value=external_id),
                    Condition(field="subject_type", value=subject[0]),
                    Condition(field="subject_id", value=subject[1]),
                ]
            ),
            pagination=Pagination(limit=1),
        ),
    )
    return found[0] if found else None


def receive(
    repository: IRepository,
    message_class: type[Message],
    subject: tuple[str, str],
    channel: str,
    external_id: str,
    author: tuple[str, str],
    content: MessageContent,
    fields: Mapping[str, Any],
) -> tuple[Message, bool]:
    """`content` received on `channel` from `author` (`(their id, how they are called)`), saved
    with its first event — and whether it was received now.

    1. A message of the conversation that already holds this provider id answers again: a
       provider retries its webhook.
    2. The content checked: it says something, within its class's limits.
    Final: the message, said on `channel` with the provider's id, posted by `author` — its
    event's actor, not the webhook that brought it: who said it is never told it, and a
    customer's message waits for an answer — and saved.
    """
    held = _held(repository, message_class, subject, channel, external_id)
    if held is not None:
        return held, False
    checked = content.checked(message_class)
    message = message_class(
        subject_type=subject[0],
        subject_id=subject[1],
        author=author[0],
        author_display=author[1],
        channel=channel,
        external_id=external_id,
        body=checked.body,
        format=checked.format,
        files=checked.files,
        blocks=checked.blocks,
        mentions=checked.mentions,
        **fields,
    )
    message.post().actor = author[0]
    try:
        repository.save(message)
    except DuplicateAggregate:
        again = _held(repository, message_class, subject, channel, external_id)
        if again is None:
            raise
        return again, False
    return message, True
