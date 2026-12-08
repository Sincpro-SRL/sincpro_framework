"""`Chatter`: the conversation of one entity, built in. A context inherits it and overrides
what is its own.

    @shop.feature([CommandPostOrder, QueryOrderConversation, QueryGetOrderMessage])
    class OrderChatter(Chatter[Order]):
        def include_notes(self, dto):
            return self.staff()

        def compose(self, message, dto):
            message.author_name = self.who()

        def store(self):
            return EventLog(self.reads_from())    # or CachedStore, or the project's adapter

`Message` is the abstract message. It is not a table: the context's event inherits it
(`class OrderMessage(Message, ShopEvent)`) and that event is the entity the repository
stores. `ChatterMixin` on the record names the event.
"""

import dataclasses
from typing import Any

from sincpro_framework.context import use_context
from sincpro_framework.context.domain.keys import ContextKey
from sincpro_framework.conversations.commands import Conversation, GetMessage, PostMessage
from sincpro_framework.conversations.message import (
    Author,
    attachment_limit,
    body_limit,
    carried,
    link_limit,
    messages_of,
    spoken,
)
from sincpro_framework.conversations.store import EventLog
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import All, Condition, Criteria, Sort
from sincpro_framework.ddd.editing.edits import EntityEdits
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.reads.reads import declared_by, subject


def _links(refs: list[Any], limit: int) -> list[str]:
    """The refs as the event keeps them — `context.Entity:key` —, refused past `limit` or when
    one names nothing."""
    if len(refs) > limit:
        raise exceptions.InvalidValue(
            f"A message links at most {limit} records.", field="links"
        )
    kept: list[str] = []
    for index, ref in enumerate(refs):
        if not (ref.bounded_context.strip() and ref.entity.strip() and ref.key.strip()):
            raise exceptions.InvalidValue(
                "A link names a context, an entity and a key.",
                (index,),
                field="links",
            )
        kept.append(str(ref))
    return kept


def _answers(response: object, dto: Any, event: type) -> None:
    """Refuses a response that has no `message` for the event to come back on."""
    if not isinstance(response, type) or "message" not in getattr(
        response, "model_fields", {}
    ):
        raise exceptions.ProgrammingError(
            f"{type(dto).__name__} does not name its message: "
            f"class ResponseOrderMessage(DataTransferObject): message: {event.__name__}"
        )


class Chatter[T](EntityEdits[T]):
    """A record's conversation. Inherit it; `PostMessage`, `Conversation` and `GetMessage`
    are answered, and so is every edit and read `EntityEdits` answers.

    Override `include_notes` for who may read a note, `author` for who wrote it, `compose`
    for what the project writes on the message before it is stored, `present` for the shape
    a reader gets back, and `store` for where it is kept.
    """

    def include_notes(self, dto: Any) -> bool:
        """Whether this read shows internal notes: the caller's `notes` flag.

        A project that decides by its own permission overrides this and ignores the flag.
        """
        return bool(getattr(dto, "notes", False))

    def compose(self, message: Any, dto: Any) -> None:
        """What the project writes on the message before it is saved. The texts, the files,
        the links, the record and the actor are already on it. The default writes nothing."""
        return None

    def present(self, message: Any, dto: Any) -> Any:
        """The message as its reader gets it. The default is the event. A project that
        answers another shape returns that instead — the same one from the page, the post
        and the single read."""
        return message

    def author(self, dto: Any) -> Author:
        """Who is writing. The default is the context's `user_id`, with no name. A project
        that knows the name returns it; the id is what a page filters by."""
        user = use_context().get(ContextKey.USER_ID)
        return Author(id=user if isinstance(user, str) and user else None)

    def store(self) -> Any:
        """Where messages are kept. The default is the context's event table. Wrap it with
        `CachedStore`, or return the project's own adapter."""
        return EventLog(self.reads_from())

    def post_message(self, dto: Any) -> Any:
        """The message stored on the record, the record itself left as it was.

        1. The texts, the files and the links checked.
        2. The response names `message`; one that does not is refused.
        3. The record read within the caller's reach. Its version is not part of the write.
        4. A reply names a message of this record. `author` stamps who wrote it.
        5. The record posts it (`post`). `compose` may still write on that event.
        6. The message is pulled off the record — it is stored as its own row, and left
           recorded it would go out again the next time the record is saved — then
           `store().append`. A deliverable message goes out with that save, when the
           repository publishes on commit. A Feature of the event is the handler.
        Final: `present` of that message, answered as `message`.
        """
        entity, response = declared_by(type(dto))
        event_cls = messages_of(entity)
        attachments = carried(dto.attachments, attachment_limit(event_cls))
        body, html, markdown = spoken(
            dto.body, dto.html, dto.markdown, body_limit(event_cls), len(attachments)
        )
        links = _links(dto.links, link_limit(event_cls))
        _answers(response, dto, event_cls)
        key = dto.id.strip()
        if not key:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} needs the {entity.__name__}'s key: a blank one names "
                "no record"
            )
        record = self.previewed(entity, key)
        identity = str(getattr(record, identity_name(entity)))
        reply = dto.reply_to.strip()
        if reply:
            parent = self.store().fetch(event_cls, reply)
            if (
                parent is None
                or parent.entity_type != type(record).__name__
                or parent.entity_id != identity
            ):
                raise exceptions.InvalidValue(
                    "Reply to a message of this record.", field="reply_to"
                )
        who = self.author(dto)
        event = event_cls(
            body=body,
            html=html,
            markdown=markdown,
            author_name=who.name,
            attachments=attachments,
            has_attachments=bool(attachments),
            links=links,
            reply_to=reply or None,
            internal=bool(dto.internal),
        )
        if who.id:
            event.actor = who.id
        stamped = record.post(event)
        self.compose(stamped, dto)
        for other in record.pull_events():
            if other is not stamped:
                record.record(other)
        self.store().append(stamped)
        return response(message=self.present(stamped, dto))

    def conversation(self, dto: Any) -> Any:
        """The record's messages, oldest first. Notes stay out unless `include_notes`.

        The caller's criteria is laid over the record's scope: its filter adds, its order
        and its page replace. A filter cannot drop the record.
        """
        entity, response = declared_by(type(dto))
        event_cls = messages_of(entity)
        key = dto.id.strip()
        if not key:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} needs the {entity.__name__}'s key: a blank one names "
                "no record"
            )
        record = self.previewed(entity, key)
        identity = str(getattr(record, identity_name(entity)))
        where = subject(type(record).__name__, identity)
        if not self.include_notes(dto):
            where = All(all=[where, Condition(field="internal", value=False)])
        criteria = Criteria(selection=where, order=Sort.parse("id")).replaced_by(dto.criteria)
        page = self.store().query(event_cls, criteria)
        page = dataclasses.replace(
            page, items=tuple(self.present(one, dto) for one in page.items)
        )
        return response.of(page, criteria)

    def message(self, dto: Any) -> Any:
        """One message of this entity, or the same miss as a record that is not there.

        A note is that miss unless `include_notes`. The record is read within reach before
        the message is shown, so a message of a record the caller cannot read is not shown.
        """
        entity, response = declared_by(type(dto))
        event_cls = messages_of(entity)
        _answers(response, dto, event_cls)
        key = dto.id.strip()
        if not key:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} needs the message's id: a blank one names none"
            )
        found = self.store().fetch(event_cls, key)
        if found is None or found.entity_type != entity.__name__:
            raise exceptions.AggregateNotFound(f"{event_cls.__name__} {key} does not exist")
        self.previewed(entity, found.entity_id)
        if found.internal and not self.include_notes(dto):
            raise exceptions.AggregateNotFound(f"{event_cls.__name__} {key} does not exist")
        return response(message=self.present(found, dto))

    def execute(self, dto: Any) -> Any:
        """A `PostMessage` is appended, a `Conversation` paged, a `GetMessage` read; every
        other DTO is an edit or a read of the entity."""
        match dto:
            case PostMessage():
                return self.post_message(dto)
            case GetMessage():
                return self.message(dto)
            case Conversation():
                return self.conversation(dto)
        return super().execute(dto)
