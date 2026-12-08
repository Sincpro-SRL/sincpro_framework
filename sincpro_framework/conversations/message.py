"""The message itself: what a context's event inherits, and what a screen projects.

A message is one more fact in the context's event table, under its record. It is not a second
table. `Author` is who wrote it, as Slack and a mail thread keep the name they were given.
`Attachment` is a file plus the kind a screen projects — image, audio, video, file, or a word
the project adds. The bytes stay in object storage.
"""

import re
from dataclasses import dataclass, field
from typing import ClassVar

from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.exceptions import InvalidValue, ProgrammingError
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.sincpro_abstractions import DataTransferObject

BODY_MAX = 100_000
"""The most characters one text of a message keeps — plain, HTML or markdown, each."""

ATTACHMENT_MAX = 20
"""The most files one message carries. The bytes are not in the row."""

LINK_MAX = 20
"""The most other records one message points at. The record it is posted on is not one of
them: that one is the event's subject."""

MESSAGE_FIELDS = frozenset({"internal", "has_attachments", "reply_to"})
"""What a message filters by, as columns of the context's event table. A criteria cannot
read `payload`. The file itself, the author's name and the links ride in the payload; the
columns say whether it is a note, whether it has a file, and which message it replies to.
"""

_KIND = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
"""A kind a screen can switch on: a letter, then letters, digits, `_` or `-`, at most 32."""


@dataclass(frozen=True, kw_only=True)
class Author:
    """Who wrote a message, frozen when they wrote it.

    `id` is the actor — the same `user_id` the event's `actor` column keeps, so a page can
    filter by it. `name` is what a person was called then: a rename later does not rewrite
    the message. Both empty when the system wrote it.
    """

    id: str | None = None
    name: str = ""


class Attachment(DataTransferObject):
    """One file a message carries, and what a screen projects it as.

        Attachment(kind=Attachment.IMAGE, file=photo)
        Attachment(kind=Attachment.AUDIO, file=voice)
        Attachment(kind="plan", file=drawing)          the project's own kind

    `file` is a `StoredFile`. `kind` is not the content type. A screen that does not know a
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
    """The abstract message. A context's event inherits it; that event is what is stored.

        @dataclass(kw_only=True)
        class OrderMessage(Message, ShopEvent):
            name = "shop.order.v1.message"

    `body` is the plain text. `html` and `markdown` are stored as sent. An attachment alone
    is a message too. `internal` is a note. `reply_to` is the message it answers, empty when
    it starts a thread. `has_attachments` is derived. `author_name` is the name at the time.
    `links` names other records (`billing.Invoice:0192…`).

    `body_max`, `attachment_max` and `link_max` on the event class lower the caps.
    """

    body_max: ClassVar[int] = BODY_MAX
    attachment_max: ClassVar[int] = ATTACHMENT_MAX
    link_max: ClassVar[int] = LINK_MAX

    body: str = field(default="", metadata={"label": {"default": "Message", "es": "Mensaje"}})
    html: str = field(default="", metadata={"label": {"default": "HTML", "es": "HTML"}})
    markdown: str = field(
        default="", metadata={"label": {"default": "Markdown", "es": "Markdown"}}
    )
    author_name: str = field(
        default="", metadata={"label": {"default": "Author", "es": "Autor"}}
    )
    """The name of who wrote it, as they were called then."""
    attachments: list[Attachment] = field(
        default_factory=list,
        metadata={"label": {"default": "Attachments", "es": "Adjuntos"}},
    )
    """The files. Empty when the message is only text."""
    has_attachments: bool = field(
        default=False,
        metadata={"label": {"default": "Has attachments", "es": "Tiene adjuntos"}},
    )
    """Derived. A column, so a page can keep only the messages that carry a file."""
    links: list[str] = field(
        default_factory=list,
        metadata={"label": {"default": "Links", "es": "Enlaces"}},
    )
    """Other records this message points at. Not a column: a criteria does not filter them."""
    reply_to: str | None = field(
        default=None,
        metadata={"label": {"default": "In reply to", "es": "En respuesta a"}},
    )
    """The id of the message it answers. Empty when it does not. A column."""
    internal: bool = field(
        default=False,
        metadata={"label": {"default": "Internal note", "es": "Nota interna"}},
    )
    """A note. A conversation leaves it out unless the read asks for notes. A column."""


def _cap(event: type, name: str, default: int) -> int:
    """`event`'s positive int `name`, or `default` when it names none."""
    limit = getattr(event, name, default)
    if isinstance(limit, int) and limit > 0:
        return limit
    return default


def body_limit(event: type) -> int:
    """How long one text of `event` may be."""
    return _cap(event, "body_max", BODY_MAX)


def attachment_limit(event: type) -> int:
    """How many files `event` may carry."""
    return _cap(event, "attachment_max", ATTACHMENT_MAX)


def link_limit(event: type) -> int:
    """How many other records `event` may point at."""
    return _cap(event, "link_max", LINK_MAX)


def spoken(
    body: str, html: str, markdown: str, limit: int, attachments: int = 0
) -> tuple[str, str, str]:
    """The three texts trimmed, refused when every one is empty and there is no file, or when
    one text is past `limit`.

        ("  I paid ", "", "", 0)     ->  ("I paid", "", "")
        ("", "", "", 1)              ->  ("", "", "")          a file alone is a message
        ("", "", "", 0)              ->  InvalidValue, at body
    """
    kept = (body.strip(), html.strip(), markdown.strip())
    if not any(kept) and attachments == 0:
        raise InvalidValue("Write a message.", field="body")
    for text, name in zip(kept, ("body", "html", "markdown"), strict=True):
        if len(text) > limit:
            raise InvalidValue(f"A message is at most {limit} characters.", field=name)
    return kept


def carried(attachments: list[Attachment], limit: int) -> list[Attachment]:
    """The files a message keeps, each kind a word, refused past `limit` or when a file does
    not say where its bytes are."""
    if len(attachments) > limit:
        raise InvalidValue(f"A message carries at most {limit} files.", field="attachments")
    kept: list[Attachment] = []
    for index, one in enumerate(attachments):
        kind = one.kind.strip()
        if _KIND.fullmatch(kind) is None:
            raise InvalidValue(
                "A kind is a word — image, audio, video, file, or the project's own.",
                (index, "kind"),
                field="attachments",
            )
        if (
            not one.file.key.strip()
            or not one.file.name.strip()
            or not one.file.content_type.strip()
        ):
            raise InvalidValue(
                "A file needs its key, its name and its type.",
                (index, "file"),
                field="attachments",
            )
        if one.file.size < 0:
            raise InvalidValue(
                "A file's size cannot be negative.",
                (index, "file"),
                field="attachments",
            )
        kept.append(one if kind == one.kind else one.model_copy(update={"kind": kind}))
    return kept


def messages_of(entity: type) -> type:
    """The message event `entity` names with `messages`, refused when it names none.

    messages_of(Order)     ->  OrderMessage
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


def _install() -> None:
    """Tell the core the columns a conversation filters by, and the contract mark. Importing
    this module is what opts a process in; the core does not import it."""
    from sincpro_framework.ddd.events.columns import declare_event_columns
    from sincpro_framework.introspection.marks import mark_event

    declare_event_columns(*MESSAGE_FIELDS)
    mark_event(Message, "message")


_install()
