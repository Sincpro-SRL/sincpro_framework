"""What an event carries to be a message of its record.

A message is one more fact in the context's event table, under that record. It is not a chat
and not a second table: a context that holds millions of facts still holds them in its one
event table, and a conversation is a page of one record's messages.
"""

from dataclasses import dataclass, field
from typing import ClassVar

from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.exceptions import InvalidValue, ProgrammingError

BODY_MAX = 100_000
"""The most characters one text of a message keeps — plain, HTML or markdown, each. A project
lowers it with `body_max` on its event class."""

MESSAGE_FIELDS = frozenset({"internal"})
"""What a message filters by, stored as a column of the context's event table — never in
`payload`, which a criteria cannot read."""


@dataclass(kw_only=True)
class MessageEventMixin:
    """The texts of a message, and whether it is a note. An event of the context opts in.

        @dataclass(kw_only=True)
        class OrderMessage(MessageEventMixin, ShopEvent):
            name = "shop.order.v1.message"

    `body` is the plain text. `html` and `markdown` are optional and stored as they were sent:
    nothing here renders or sanitises them — a screen decides which one it shows. At least one
    of the three has to say something. `internal` is a note; it is a column, so a page can
    leave notes out without reading them.

    `body_max` on the event class lowers the cap, for that class alone.
    """

    body_max: ClassVar[int] = BODY_MAX

    body: str = field(default="", metadata={"label": {"default": "Message", "es": "Mensaje"}})
    html: str = field(default="", metadata={"label": {"default": "HTML", "es": "HTML"}})
    markdown: str = field(
        default="", metadata={"label": {"default": "Markdown", "es": "Markdown"}}
    )
    internal: bool = field(
        default=False,
        metadata={"label": {"default": "Internal note", "es": "Nota interna"}},
    )
    """A note. A conversation leaves it out unless the read asks for notes."""


def body_limit(event: type) -> int:
    """How long one text of `event` may be: its `body_max`, or the framework's cap."""
    limit = getattr(event, "body_max", BODY_MAX)
    if isinstance(limit, int) and limit > 0:
        return limit
    return BODY_MAX


def spoken(body: str, html: str, markdown: str, limit: int) -> tuple[str, str, str]:
    """The three texts as they are kept — trimmed —, refused when every one is empty or one
    is past `limit`.

        ("  I paid ", "", "")     ->  ("I paid", "", "")
        ("", "<p>I paid</p>", "") ->  ("", "<p>I paid</p>", "")
        ("", "", "")              ->  InvalidValue, at body
        ("x" * limit + "x", "", "") ->  InvalidValue, at body
    """
    kept = (body.strip(), html.strip(), markdown.strip())
    if not any(kept):
        raise InvalidValue("Write a message.", field="body")
    for text, name in zip(kept, ("body", "html", "markdown"), strict=True):
        if len(text) > limit:
            raise InvalidValue(
                f"A message is at most {limit} characters.",
                field=name,
            )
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
        and issubclass(event, MessageEventMixin)
    ):
        return event
    raise ProgrammingError(
        f"{entity.__name__} has no conversation: set {entity.__name__}.messages to its "
        "message event, a DomainEvent that also extends MessageEventMixin"
    )
