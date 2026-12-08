"""A comment on a record is a fact of that record, and so is every change to it.

    @dataclass(kw_only=True)
    class ShopComment(CommentPosted, ShopEvent):
        name = "shop.v1.comment"

    @dataclass(kw_only=True)
    class ShopCommentAmended(CommentAmended, ShopEvent):
        name = "shop.v1.comment_amended"

A comment is stored in the context's event table, under its record, beside what the system did —
so the record's timeline is one read of one index. A fact never changes after it is written: an
edit, a deletion, a pin or a reaction is a `CommentAmended` that names the comment
(`target_id`), and a read folds them onto it (`amended`). The original stays: an audit reads
what was said first and every change after.

Two of their fields are columns of the event table, so a read filters them in the database:
`internal` — a note, which a read may leave out — and `target_id` — an amendment, which a
timeline never shows as an entry of its own. Each declares it (`metadata={"column": True}`), so
the repositories filter it as they filter the envelope; the context passes them when it builds
its table (`event_table(name, metadata, *comment_columns())`, `discussion.adapters.tables`).
"""

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import ClassVar, Self

from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.messages.content import MessageContent
from sincpro_framework.sincpro_abstractions import DataTransferObject


def wire_names(kind: type, base: type) -> list[str]:
    """The wire names of every class under `base` that is a `kind`, `base` included — what a
    read of the context's table filters a comment or an amendment by.

        wire_names(CommentPosted, ShopEvent)    ->  ["shop.v1.comment"]
        wire_names(CommentAmended, ShopEvent)   ->  ["shop.v1.comment_amended"]

    A class not imported is not here; a read of its rows skips them anyway (`unknown_event`).
    """
    found: set[str] = set()
    pending = [base]
    while pending:
        cls = pending.pop()
        if issubclass(cls, kind):
            found.add(cls.name)  # type: ignore[attr-defined]
        pending.extend(cls.__subclasses__())
    return sorted(found)


class Amendment(StrEnum):
    """What a `CommentAmended` does to its comment."""

    EDITED = "edited"
    """Its content replaced by the amendment's."""
    DELETED = "deleted"
    """Shown as deleted, its content left out of every answer — its rows stay in the table."""
    RESTORED = "restored"
    PINNED = "pinned"
    UNPINNED = "unpinned"
    REACTED = "reacted"
    """The amendment's actor reacted with its `emoji`."""
    UNREACTED = "unreacted"


class Quote(DataTransferObject):
    """The comment a reply answers, as it was when the reply was written."""

    id: str
    author: str = ""
    excerpt: str = ""


class Reaction(DataTransferObject):
    """One emoji on a comment: how many reacted with it, and who."""

    emoji: str
    count: int
    by: list[str]
    """The actors, so a screen tells whether the reader is one of them."""


@dataclass(kw_only=True)
class CommentPosted(MessageContent, DomainEvent):
    """A person said something on a record. Mixed into a context's event, which is what is
    stored; the record names it (`DiscussionMixin.comment_event`).

    `author_name` is how its author was called when they wrote it — `actor` is their id.
    `reply_to` quotes the comment it answers. `edited_at`, `deleted_at`, `pinned` and
    `reactions` are what its amendments made of it by the time it is read — empty as it is
    stored.
    """

    label: dict[str, str] = field(
        default_factory=lambda: {"default": "Comment", "es": "Comentario"},
        metadata={"label": {"default": "What happened", "es": "Qué pasó"}},
    )
    internal: bool = field(
        default=False,
        metadata={
            "label": {"default": "Internal note", "es": "Nota interna"},
            "column": True,
        },
    )
    """A note: stored either way, left out of a read that does not include notes."""
    author_name: str = field(
        default="", metadata={"label": {"default": "Author", "es": "Autor"}}
    )
    reply_to: Quote | None = field(
        default=None, metadata={"label": {"default": "In reply to", "es": "En respuesta a"}}
    )
    edited_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Edited", "es": "Editado"}}
    )
    deleted_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Deleted", "es": "Eliminado"}}
    )
    pinned: bool = field(
        default=False, metadata={"label": {"default": "Pinned", "es": "Fijado"}}
    )
    reactions: list[Reaction] = field(
        default_factory=list, metadata={"label": {"default": "Reactions", "es": "Reacciones"}}
    )

    excerpt_max: ClassVar[int] = 140
    """How much of its text a reply quotes."""

    def quoted(self) -> Quote:
        """This comment as a reply quotes it: its author and the start of its text."""
        text = " ".join(self.plain().split())
        excerpt = text if len(text) <= self.excerpt_max else f"{text[: self.excerpt_max]}…"
        return Quote(id=self.id, author=self.author_name or self.actor or "", excerpt=excerpt)

    def amended(self, amendments: Iterable["CommentAmended"]) -> Self:
        """This comment as its amendments left it, applied oldest first.

            comment "I paid", edited to "I paid twice", pinned, 👍 by ana and luis
                ->  body "I paid twice", edited_at set, pinned, reactions [👍 2 (ana, luis)]
            comment deleted, then restored     ->  as it was, deleted_at empty
            comment deleted                    ->  deleted_at set, its content left out

        1. Amendments of another comment are skipped; the rest are applied by their id — the
           order they happened in.
        2. An edit replaces the content and stamps `edited_at`; a deletion stamps `deleted_at`
           and a restoration clears it; a pin sets `pinned` and an unpin clears it.
        3. A reaction adds its actor to its emoji, an unreaction takes them off; an emoji nobody
           holds any more is gone. The emojis stay in the order they first appeared in.
        Final: a copy — the stored comment is never touched —, its content left out while it is
        deleted.
        """
        content = MessageContent(
            body=self.body,
            format=self.format,
            files=self.files,
            blocks=self.blocks,
            mentions=self.mentions,
        )
        edited_at, deleted_at, pinned = self.edited_at, self.deleted_at, self.pinned
        reacted: dict[str, list[str]] = {one.emoji: list(one.by) for one in self.reactions}
        for amendment in sorted(amendments, key=lambda one: one.id):
            if amendment.target_id != self.id:
                continue
            match amendment.amendment:
                case Amendment.EDITED:
                    content = MessageContent(
                        body=amendment.body,
                        format=amendment.format,
                        files=amendment.files,
                        blocks=amendment.blocks,
                        mentions=amendment.mentions,
                    )
                    edited_at = amendment.created_at
                case Amendment.DELETED:
                    deleted_at = amendment.created_at
                case Amendment.RESTORED:
                    deleted_at = None
                case Amendment.PINNED:
                    pinned = True
                case Amendment.UNPINNED:
                    pinned = False
                case Amendment.REACTED:
                    holders = reacted.setdefault(amendment.emoji, [])
                    if amendment.actor and amendment.actor not in holders:
                        holders.append(amendment.actor)
                case Amendment.UNREACTED:
                    holders = reacted.get(amendment.emoji, [])
                    if amendment.actor in holders:
                        holders.remove(amendment.actor)
        if deleted_at is not None:
            content = MessageContent()
        return dataclasses.replace(
            self,
            body=content.body,
            format=content.format,
            files=content.files,
            blocks=content.blocks,
            mentions=content.mentions,
            edited_at=edited_at,
            deleted_at=deleted_at,
            pinned=pinned,
            reactions=[
                Reaction(emoji=emoji, count=len(by), by=by)
                for emoji, by in reacted.items()
                if by
            ],
        )


@dataclass(kw_only=True)
class CommentAmended(MessageContent, DomainEvent):
    """A change to a comment, recorded on the same record: an edit — with its new content —, a
    deletion or a restoration, a pin or an unpin, a reaction or its withdrawal — with its
    `emoji`. Its `actor` is who did it."""

    label: dict[str, str] = field(
        default_factory=lambda: {"default": "Comment amended", "es": "Comentario modificado"},
        metadata={"label": {"default": "What happened", "es": "Qué pasó"}},
    )
    target_id: str = field(
        default="",
        metadata={"label": {"default": "Comment", "es": "Comentario"}, "column": True},
    )
    """The comment's id."""
    amendment: Amendment = field(
        default=Amendment.EDITED, metadata={"label": {"default": "Change", "es": "Cambio"}}
    )
    emoji: str = field(default="", metadata={"label": {"default": "Emoji", "es": "Emoji"}})

    emoji_max: ClassVar[int] = 32
    """The longest emoji a reaction takes — a sequence with its modifiers fits; a sentence does
    not."""
