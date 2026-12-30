"""A message posted about a record: saved alone, with its first event — the record is not
written, so its version does not move and whoever edits it at the same time never conflicts.
"""

from collections.abc import Callable, Mapping
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.plugins.conversations.domain import exceptions
from sincpro_framework.plugins.conversations.domain.message import Message, MessageAction
from sincpro_framework.plugins.conversations.messages.content import MessageContent
from sincpro_framework.plugins.conversations.services.changing import stored_message


def post(
    repository: IRepository,
    message_class: type[Message],
    subject: tuple[str, str],
    content: MessageContent,
    internal: bool,
    reply_to: str,
    thread_id: str,
    author: tuple[str, str],
    fields: Mapping[str, Any],
    may: Callable[[MessageAction, Message | None], bool],
) -> Message:
    """`content` said about the record `subject` (`("sales.Order", "0192…")`) by `author`
    (`(user id, display)`), saved.

    1. The project's `may` lets the caller post — and post a note, for an internal one.
    2. A reply in a thread (`thread_id`) answers a message of this record the caller reads that
       is itself in the main timeline: a thread is one level deep.
    3. A reply answers a message of this record the caller reads, quoted as it is now.
    4. The content checked: it says something, within its class's limits.
    Final: the message, with the context's own `fields`, posted and saved.
    """
    if not may(MessageAction.POST, None):
        raise exceptions.MessageRefused(
            str(
                MultiLanguage(
                    "You may not post on this record.",
                    es="No puedes escribir en este registro.",
                )
            )
        )
    if internal and not may(MessageAction.POST_INTERNAL, None):
        raise exceptions.MessageRefused(
            str(
                MultiLanguage(
                    "You may not write internal notes here.",
                    es="No puedes escribir notas internas aquí.",
                )
            )
        )
    subject_type, subject_id = subject
    reads_internal = may(MessageAction.READ_INTERNAL, None)
    if thread_id.strip():
        root = stored_message(
            repository, message_class, subject_type, subject_id, thread_id, reads_internal
        )
        if root.thread_id:
            raise exceptions.ClientError(
                str(
                    MultiLanguage(
                        "A thread is one level deep: reply under the message it started from.",
                        es="Un hilo tiene un solo nivel: responde bajo el mensaje que lo inició.",
                    )
                )
            )
    quote = None
    if reply_to.strip():
        parent = stored_message(
            repository, message_class, subject_type, subject_id, reply_to, reads_internal
        )
        quote = parent.shown().quoted()
    checked = content.checked(message_class)
    message = message_class(
        subject_type=subject_type,
        subject_id=subject_id,
        author=author[0],
        author_display=author[1],
        internal=internal,
        reply_to=quote,
        thread_id=thread_id.strip(),
        body=checked.body,
        format=checked.format,
        files=checked.files,
        blocks=checked.blocks,
        mentions=checked.mentions,
        **fields,
    )
    message.post()
    repository.save(message)
    return message
