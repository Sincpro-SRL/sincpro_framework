"""The three doors of a record's conversation: append, page, and one message.

They name the record's entity in their type, as `Edit` and `Get` do. What answers them is
`Chatter`, not `EntityReads`: a form that never inherited it has no conversation.
"""

from pydantic import Field

from sincpro_framework.conversations.message import Attachment
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.query import ResponsePaginatedQuery
from sincpro_framework.ddd.reads.reads import DomainEvents
from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly


class PostMessage[T, R: DataTransferObject](DataTransferObject):
    """A message appended to one record. The record's version does not move.

        class ResponseOrderMessage(DataTransferObject):
            message: OrderMessage

        class CommandPostOrder(PostMessage[Order, ResponseOrderMessage]):
            pass

        CommandPostOrder(id="0192…", body="I paid")
        CommandPostOrder(id="0192…", html="<p>I paid</p>")
        CommandPostOrder(id="0192…", markdown="**I paid**", internal=True)
        CommandPostOrder(id="0192…", attachments=[Attachment(kind="image", file=photo)])
        CommandPostOrder(id="0192…", body="see the invoice", links=["billing.Invoice:0193…"])
        CommandPostOrder(id="0192…", body="the same", reply_to="0193…")

    At least one of `body`, `html`, `markdown` or a file, stored as sent — nothing here renders
    them or moves their bytes. `links` names other records; the record in `id` is the one the
    message is posted on. The entity names the event (`messages`).
    """

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""
    body: str = ""
    html: str = ""
    markdown: str = ""
    internal: bool = False
    """A note. Stored either way; a conversation leaves it out unless the read asks."""
    attachments: list[Attachment] = Field(default_factory=list)
    """The files it carries. A picture, a sound, a video, any file — or only text, when empty."""
    reply_to: str = ""
    """The id of the message it answers. Empty when it starts its own."""
    links: list[EntityRef] = Field(default_factory=list)
    """Other records it points at. Each is a ref (`billing.Invoice:0192…`)."""


class Conversation[T, R: ResponsePaginatedQuery](DomainEvents[T, R]):
    """One record's messages, oldest first, a page at a time.

        class QueryOrderConversation(Conversation[Order, ResponseOrderEvents]):
            pass

        QueryOrderConversation(id="0192…")
        QueryOrderConversation(id="0192…", notes=True)
        QueryOrderConversation(
            id="0192…",
            criteria=Criteria(selection=Condition(field="actor", value="ana")),
        )

    The record names its message event. This read asks that class, for this record only.
    A caller's criteria is added to that scope — it narrows, it never replaces the record —
    and its order and page replace the default (oldest first, fifty). The cursor of an answer,
    sent back on the next read, is the next page. `notes` defaults to false. What a criteria
    can name is a column: the subject, `actor`, `created_at`, `id`, `internal`,
    `has_attachments`, `reply_to`. `by_author`, `with_attachments`, `thread` and `since` build
    those. A file, a name and a link ride in the payload, so a criteria does not filter them.
    """

    notes: bool = False
    """Whether notes are part of the page. False leaves them out."""


class GetMessage[T, R: DataTransferObject](ReadOnly):
    """One message by its own id, within the caller's reach of its record.

        class QueryGetOrderMessage(GetMessage[Order, ResponseOrderMessage]):
            pass

        QueryGetOrderMessage(id="0192…")                 the message
        QueryGetOrderMessage(id="0192…", notes=True)     a note, when the read includes notes

    `id` is the message's, not the record's. A note the read does not include, a message of
    another entity, and one whose record the caller cannot reach are the same miss.
    """

    id: str
    """The message event's id."""
    notes: bool = False
    """Whether a note may be this answer. False refuses one, as if it were not there."""


def _install() -> None:
    """The roles of these doors. The core matches a module's DTO before its own, so a
    conversation is not read as the record's history."""
    from sincpro_framework.introspection.entity_tags import Role, register_role

    register_role(GetMessage, Role.GET_MESSAGE)
    register_role(Conversation, Role.CONVERSATION)
    register_role(PostMessage, Role.POST_MESSAGE)


_install()
