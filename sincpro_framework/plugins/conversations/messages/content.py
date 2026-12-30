"""What a message says — the same about a record, in a chat or through a channel: its text in a format,
the files it carries, the cards it shows and the records it names.

    MessageContent(body="I paid")                                     plain text
    MessageContent(body="**I paid**", format=BodyFormat.MARKDOWN)
    MessageContent(body="<p>I paid</p>", format=BodyFormat.HTML)
    MessageContent(files=[proof])                                     a file alone says something
    MessageContent(blocks=[AudioBlock(file=voice, voice_note=True)])  a voice note

The text is stored as sent; nothing here renders markdown or cleans HTML — what a screen does
with HTML from outside is the screen's to decide. `plain()` is the text without its markup, for a
search, a preview or a notification. `checked()` is what a write calls before storing: a stored
message is never checked again, so a limit lowered later does not make old ones unreadable.

The limits are the class's: a context's message lowers or raises them as `ClassVar`s.
"""

import dataclasses
from dataclasses import dataclass, field
from enum import StrEnum
from html.parser import HTMLParser
from typing import ClassVar, Self

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.plugins.conversations.messages.blocks import Block


class BodyFormat(StrEnum):
    """How a message's text is written."""

    TEXT = "text"
    MARKDOWN = "markdown"
    HTML = "html"


class _TextOfHtml(HTMLParser):
    """Gathers the text of an HTML fragment, a block element ending its line."""

    BREAKS = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


SPANISH = {"files": "archivos", "blocks": "tarjetas", "mentions": "menciones"}
"""What each list a message holds is called in Spanish, for the refusal past its limit."""


@dataclass(kw_only=True)
class MessageContent:
    """The text, the files, the cards and the mentions of one message.

    A message says something when it has a text, a file or a card. `mentions` name other records
    (`billing.Invoice:0192…`); the record a comment is posted on is not one of them.
    """

    body_max: ClassVar[int] = 100_000
    """The most characters of text one message holds."""
    files_max: ClassVar[int] = 20
    """The most files one message carries. The bytes are in object storage, not in the row."""
    blocks_max: ClassVar[int] = 20
    mentions_max: ClassVar[int] = 50

    body: str = field(default="", metadata={"label": {"default": "Message", "es": "Mensaje"}})
    format: BodyFormat = field(
        default=BodyFormat.TEXT, metadata={"label": {"default": "Format", "es": "Formato"}}
    )
    files: list[StoredFile] = field(
        default_factory=list, metadata={"label": {"default": "Files", "es": "Archivos"}}
    )
    blocks: list[Block] = field(
        default_factory=list, metadata={"label": {"default": "Cards", "es": "Tarjetas"}}
    )
    mentions: list[EntityRef] = field(
        default_factory=list, metadata={"label": {"default": "Mentions", "es": "Menciones"}}
    )

    def _set_content(self, content: "MessageContent") -> None:
        """Says what `content` says from now on."""
        self.body, self.format = content.body, content.format
        self.files, self.blocks, self.mentions = (
            content.files,
            content.blocks,
            content.mentions,
        )

    def says_something(self) -> bool:
        """Whether there is a text, a file or a card."""
        return bool(self.body.strip() or self.files or self.blocks)

    def checked(self, limits: "type[MessageContent] | None" = None) -> Self:
        """A copy with its text trimmed, refused when it says nothing or holds more than
        `limits` allows — the message class it becomes; its own class by default.

            MessageContent(body="  I paid ").checked()       ->  body "I paid"
            MessageContent(files=[proof]).checked()          ->  as it is: a file says something
            MessageContent().checked()                       ->  InvalidValue at body
            MessageContent(body="x" * 100_001).checked()     ->  InvalidValue at body
            MessageContent(body="x" * 5001).checked(SalesMessage)   ->  InvalidValue at body,
                                                                    when it says body_max = 5000
        """
        cls = limits or type(self)
        body = self.body.strip()
        if not (body or self.files or self.blocks):
            raise exceptions.InvalidValue(
                str(
                    MultiLanguage(
                        "Write a message, attach a file or add a card.",
                        es="Escribe un mensaje, adjunta un archivo o agrega una tarjeta.",
                    )
                ),
                field="body",
            )
        if len(body) > cls.body_max:
            raise exceptions.InvalidValue(
                str(
                    MultiLanguage(
                        f"A message is at most {cls.body_max} characters.",
                        es=f"Un mensaje tiene como máximo {cls.body_max} caracteres.",
                    )
                ),
                field="body",
            )
        bounds = (
            ("files", self.files, cls.files_max),
            ("blocks", self.blocks, cls.blocks_max),
            ("mentions", self.mentions, cls.mentions_max),
        )
        for name, held, most in bounds:
            if len(held) > most:
                raise exceptions.InvalidValue(
                    str(
                        MultiLanguage(
                            f"A message holds at most {most} {name}.",
                            es=f"Un mensaje lleva como máximo {most} {SPANISH[name]}.",
                        )
                    ),
                    field=name,
                )
        return dataclasses.replace(self, body=body)

    def plain(self) -> str:
        """The text without its markup: HTML's tags dropped, markdown and plain text as they
        are — markdown reads as text.

            body "<p>I <b>paid</b></p>", HTML    ->  "I paid"
            body "**I paid**", MARKDOWN          ->  "**I paid**"
        """
        if self.format != BodyFormat.HTML:
            return self.body
        parser = _TextOfHtml()
        parser.feed(self.body)
        parser.close()
        lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
        return "\n".join(line for line in lines if line)
