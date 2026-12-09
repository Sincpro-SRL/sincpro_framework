"""A change to one message of a record — an edit, a deletion or a restoration, a redaction, a
pin or an unpin, a reaction or its withdrawal — saved with its event. The record itself is not
written.
"""

from collections.abc import Callable

from sincpro_framework.conversations.domain import exceptions
from sincpro_framework.conversations.domain.message import Message, MessageAction
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Expression,
    Pagination,
)
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.messages.content import MessageContent


def stored_message(
    repository: IRepository,
    message_class: type[Message],
    subject_type: str,
    subject_id: str,
    message_id: str,
    reads_internal: bool,
) -> Message:
    """The message `message_id` names among the record's — `MessageNotFound` for one of another
    record, or a note the caller does not read."""
    parts: list[Expression] = [
        Condition(field="id", value=message_id),
        Condition(field="subject_type", value=subject_type),
        Condition(field="subject_id", value=subject_id),
    ]
    if not reads_internal:
        parts.append(Condition(field="internal", value=False))
    found = repository.search(
        message_class,
        Criteria(
            selection=All(all=parts), pagination=Pagination(limit=1), count=CountMode.NONE
        ),
    )
    if not found.items:
        raise exceptions.MessageNotFound(f"Message {message_id} is not on this record")
    return found.items[0]


def edit(
    repository: IRepository,
    message: Message,
    content: MessageContent,
    may: Callable[[MessageAction, Message], bool],
) -> list[StoredFile]:
    """`message` says `content` from now on, and answers the files it no longer carries — the
    facade discards them once it is saved. A deleted or redacted message is not edited."""
    if not may(MessageAction.EDIT, message):
        raise exceptions.MessageRefused("You may not edit this message.")
    if message.deleted_at is not None or message.redacted_at is not None:
        raise exceptions.MessageRefused("A deleted message is restored before it is edited.")
    kept = {file.key for file in content.files}
    dropped = [file for file in message.files if file.key not in kept]
    message.edit(content.checked())
    repository.save(message)
    return dropped


def change(
    repository: IRepository,
    message: Message,
    action: MessageAction,
    may: Callable[[MessageAction, Message], bool],
) -> list[StoredFile]:
    """`action` — delete, restore, redact, pin or unpin — on `message`, saved; a redaction
    answers the files it erased.

    1. The project's `may` says yes, or `MessageRefused`.
    2. What the message already is changes nothing: a second deletion records no event.
    Final: saved with its event.
    """
    if not may(action, message):
        raise exceptions.MessageRefused(f"You may not {action} this message.")
    erased: list[StoredFile] = []
    match action:
        case MessageAction.DELETE if message.deleted_at is None:
            message.delete()
        case MessageAction.RESTORE if message.deleted_at is not None:
            message.restore()
        case MessageAction.REDACT if message.redacted_at is None:
            erased = list(message.files)
            message.redact()
        case MessageAction.PIN if not message.pinned:
            message.pin()
        case MessageAction.UNPIN if message.pinned:
            message.unpin()
        case MessageAction.DELETE | MessageAction.RESTORE | MessageAction.REDACT:
            return erased
        case MessageAction.PIN | MessageAction.UNPIN:
            return erased
        case _:
            raise exceptions.ProgrammingError(
                f"{action} is not a change of a message: delete, restore, redact, pin, unpin"
            )
    repository.save(message)
    return erased


def react(
    repository: IRepository,
    message: Message,
    emoji: str,
    actor: str,
    remove: bool,
    may: Callable[[MessageAction, Message], bool],
) -> None:
    """`actor` reacts to `message` with `emoji`, or takes it back with `remove` — saved only when
    it changed something."""
    if not may(MessageAction.REACT, message):
        raise exceptions.MessageRefused("You may not react to this message.")
    if not emoji.strip():
        raise exceptions.InvalidValue("A reaction needs its emoji.", field="emoji")
    changed = message.unreact(emoji, actor) if remove else message.react(emoji, actor)
    if changed is not None:
        repository.save(message)
