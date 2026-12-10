"""What a record's conversation is now, in one row: how many messages, the last one, and whether
it waits for an answer — what a «Por responder» list filters and counts, and what a list of
conversations shows without reading a message.

    ConversationSummary(subject_type="sales.Order", subject_id="0192…", messages=4,
                        last_message_id="0193…", last_author="luis", last_excerpt="Paid?",
                        awaiting_reply=True, awaiting_since=…)

Kept by the subscriber of the messages' events (`ConversationEvents` with a `summary_class`),
never by the write of the message: the record's version does not move when somebody talks about
it.
"""

from dataclasses import dataclass, field
from datetime import datetime

from sincpro_framework.ddd.entity.entity import Entity


@dataclass(kw_only=True)
class ConversationSummary(Entity):
    """One record's conversation as it is now. `awaiting_reply` is the project's rule
    (`ConversationEvents.answers`): the last post did not answer, and nothing answered
    since `awaiting_since`. `last_event_id` is the newest event it took, `taken` the last
    ones: an event delivered again changes nothing; a late one is counted, never the last."""

    subject_type: str = field(
        default="", metadata={"label": {"default": "About", "es": "Sobre"}}
    )
    subject_id: str = field(
        default="", metadata={"label": {"default": "Record", "es": "Registro"}}
    )
    messages: int = field(
        default=0, metadata={"label": {"default": "Messages", "es": "Mensajes"}}
    )
    last_message_id: str = field(
        default="", metadata={"label": {"default": "Last message", "es": "Último mensaje"}}
    )
    last_author: str = field(
        default="", metadata={"label": {"default": "Last author", "es": "Último autor"}}
    )
    last_excerpt: str = field(
        default="", metadata={"label": {"default": "Last said", "es": "Lo último"}}
    )
    last_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Last at", "es": "Último a las"}}
    )
    awaiting_reply: bool = field(
        default=False,
        metadata={"label": {"default": "Awaiting reply", "es": "Por responder"}},
    )
    awaiting_since: datetime | None = field(
        default=None,
        metadata={"label": {"default": "Waiting since", "es": "Esperando desde"}},
    )
    last_event_id: str = field(
        default="", metadata={"label": {"default": "Last event", "es": "Último evento"}}
    )
    taken: list[str] = field(
        default_factory=list,
        metadata={"label": {"default": "Events taken", "es": "Eventos tomados"}},
    )
    """The last events it took (`TAKEN_MAX`): one delivered again among them changes nothing,
    one that arrives late is counted without moving the last message."""
