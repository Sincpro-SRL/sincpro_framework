"""What an event carries to be a message of its record — the record's chat.

A message is one more fact in the context's event table, under that record. It is not a chat
across the process and not a second table: a context that holds millions of facts still holds
them in its one event table, and a conversation is a page of one record's messages.

What a message shows besides its text is a `MessageMedia`: a `StoredFile` and a kind. `image`,
`audio`, `video` and `file` are the kinds the framework names. Any other word is the project's,
so a screen can grow a kind without a new table and without a new field. The bytes stay in
object storage; the row keeps the reference, and a picture keeps the renditions `StoredFile`
already has.
"""

import re
from dataclasses import dataclass, field
from typing import ClassVar

from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.exceptions import InvalidValue, ProgrammingError
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.sincpro_abstractions import DataTransferObject

BODY_MAX = 100_000
"""The most characters one text of a message keeps — plain, HTML or markdown, each. A project
lowers it with `body_max` on its event class."""

MEDIA_MAX = 20
"""The most files one message carries. A project lowers it with `media_max` on its event class.
The bytes are not in the row: each file is a reference."""

LINK_MAX = 20
"""The most other records one message points at. A project lowers it with `link_max`. The record
the message is posted on is not one of them: that one is the event's subject."""

MESSAGE_FIELDS = frozenset({"internal"})
"""What a message filters by, stored as a column of the context's event table — never in
`payload`, which a criteria cannot read. A file is not filtered: it rides in the payload of the
page the record already asks for."""

_KIND = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
"""A kind a screen can switch on: a letter, then letters, digits, `_` or `-`, at most 32."""


class MessageMedia(DataTransferObject):
    """One file a message carries, and what a screen projects it as.

        MessageMedia(kind=MessageMedia.IMAGE, file=photo)
        MessageMedia(kind=MessageMedia.AUDIO, file=voice)
        MessageMedia(kind="plan", file=drawing)          the project's own kind

    `file` is a `StoredFile`: its key, its name, its type, its size, and — for a picture — its
    pixels and its renditions. `kind` is not the content type. A screen that does not know a
    kind shows the file.
    """

    IMAGE: ClassVar[str] = "image"
    AUDIO: ClassVar[str] = "audio"
    VIDEO: ClassVar[str] = "video"
    FILE: ClassVar[str] = "file"

    kind: str
    """What a screen projects this file as. One of the four above, or a word the project adds."""
    file: StoredFile


@dataclass(kw_only=True)
class Message:
    """The abstract message. A context's event inherits it; that event is the entity stored.

        @dataclass(kw_only=True)
        class OrderMessage(Message, ShopEvent):
            name = "shop.order.v1.message"

    `Message` is not a table and not a second aggregate. The event is: it already has an id,
    and the repository saves it in the context's event table, under the record. A project adds
    its own fields on the event — a name, a channel — and `Chatter.compose` sets them.

    `body` is the plain text. `html` and `markdown` are optional and stored as they were sent:
    nothing here renders or sanitises them. A file alone is a message too. `internal` is a note;
    it is a column, so a page can leave notes out without reading them.

    `body_max`, `media_max` and `link_max` on the event class lower the caps, for that class alone.
    `links` names other records, each as `EntityRef` writes one (`billing.Invoice:0192…`). A
    criteria does not filter them: they ride in the payload. The page is still one record's.
    """

    body_max: ClassVar[int] = BODY_MAX
    media_max: ClassVar[int] = MEDIA_MAX
    link_max: ClassVar[int] = LINK_MAX

    body: str = field(default="", metadata={"label": {"default": "Message", "es": "Mensaje"}})
    html: str = field(default="", metadata={"label": {"default": "HTML", "es": "HTML"}})
    markdown: str = field(
        default="", metadata={"label": {"default": "Markdown", "es": "Markdown"}}
    )
    media: list[MessageMedia] = field(
        default_factory=list,
        metadata={"label": {"default": "Files", "es": "Archivos"}},
    )
    """The files the message carries. Empty when it is only text."""
    links: list[str] = field(
        default_factory=list,
        metadata={"label": {"default": "Links", "es": "Enlaces"}},
    )
    """Other records this message points at, each `context.Entity:key`. Empty when it points
    at the record it is posted on and nothing else."""
    internal: bool = field(
        default=False,
        metadata={"label": {"default": "Internal note", "es": "Nota interna"}},
    )
    """A note. A conversation leaves it out unless the read asks for notes."""


def _cap(event: type, name: str, default: int) -> int:
    """`event`'s positive int `name`, or `default` when it names none."""
    limit = getattr(event, name, default)
    if isinstance(limit, int) and limit > 0:
        return limit
    return default


def body_limit(event: type) -> int:
    """How long one text of `event` may be: its `body_max`, or the framework's cap."""
    return _cap(event, "body_max", BODY_MAX)


def media_limit(event: type) -> int:
    """How many files `event` may carry: its `media_max`, or the framework's cap."""
    return _cap(event, "media_max", MEDIA_MAX)


def link_limit(event: type) -> int:
    """How many other records `event` may point at: its `link_max`, or the framework's cap."""
    return _cap(event, "link_max", LINK_MAX)


def spoken(
    body: str, html: str, markdown: str, limit: int, media: int = 0
) -> tuple[str, str, str]:
    """The three texts as they are kept — trimmed —, refused when every one is empty and the
    message carries no file, or when one text is past `limit`.

        ("  I paid ", "", "", 0)  ->  ("I paid", "", "")
        ("", "<p>I paid</p>", "", 0) ->  ("", "<p>I paid</p>", "")
        ("", "", "", 1)           ->  ("", "", "")          a file alone is a message
        ("", "", "", 0)           ->  InvalidValue, at body
        ("x" * limit + "x", "", "", 0) ->  InvalidValue, at body
    """
    kept = (body.strip(), html.strip(), markdown.strip())
    if not any(kept) and media == 0:
        raise InvalidValue("Write a message.", field="body")
    for text, name in zip(kept, ("body", "html", "markdown"), strict=True):
        if len(text) > limit:
            raise InvalidValue(f"A message is at most {limit} characters.", field=name)
    return kept


def carried(media: list[MessageMedia], limit: int) -> list[MessageMedia]:
    """The files a message keeps, each kind a word, refused when there are more than `limit`
    or a file does not say where its bytes are.

        [MessageMedia(kind=" image ", file=photo)], 20
            ->  [MessageMedia(kind="image", file=photo)]
        [twenty-one files], 20     ->  InvalidValue, at media
        [MessageMedia(kind="", file=photo)], 20
            ->  InvalidValue, at media/0/kind
    """
    if len(media) > limit:
        raise InvalidValue(f"A message carries at most {limit} files.", field="media")
    kept: list[MessageMedia] = []
    for index, one in enumerate(media):
        kind = one.kind.strip()
        if _KIND.fullmatch(kind) is None:
            raise InvalidValue(
                "A kind is a word — image, audio, video, file, or the project's own.",
                (index, "kind"),
                field="media",
            )
        if (
            not one.file.key.strip()
            or not one.file.name.strip()
            or not one.file.content_type.strip()
        ):
            raise InvalidValue(
                "A file needs its key, its name and its type.",
                (index, "file"),
                field="media",
            )
        if one.file.size < 0:
            raise InvalidValue(
                "A file's size cannot be negative.",
                (index, "file"),
                field="media",
            )
        kept.append(one if kind == one.kind else one.model_copy(update={"kind": kind}))
    return kept


def messages_of(entity: type) -> type:
    """The message event `entity` names with `messages`, refused when it names none.

    messages_of(Order)     ->  OrderMessage     # Order.messages = OrderMessage
    messages_of(Note)      ->  ProgrammingError("Note has no conversation: …")
    """
    event = getattr(entity, "messages", None)
    if (
        isinstance(event, type)
        and issubclass(event, DomainEvent)
        and issubclass(event, Message)
    ):
        return event
    raise ProgrammingError(
        f"{entity.__name__} has no conversation: set {entity.__name__}.messages to its "
        "message event, a DomainEvent that also extends Message"
    )
