"""What a message shows besides its text: a card a screen draws by its `kind`.

    RecordBlock(title="Pedido P-12", record=EntityRef.of(order), status=BlockStatus(label="Pagado"))
    AudioBlock(file=voice, duration=12.4, peaks=[0.1, 0.8, 0.3])            a voice note
    VideoBlock(url="https://…/clip.mp4", title="Cómo pagar")
    TemplateBlock(name="order_ready", body="Hola {{name}}, tu pedido está listo",
                  values={"name": "Ana"}, buttons=[TemplateButton(kind=ButtonKind.REPLY,
                                                                  id="ok", label="Gracias")])
    ApprovalBlock(title="Descuento del 20 %", state=ApprovalState.PENDING,
                  actions=[BlockAction(id="approve", label="Aprobar")])
    CustomBlock(type="plan", data={"floor": 3}, fallback="Plano del piso 3")

Each block is data, stored with the message as sent and answered as it was stored. A file is a
`StoredFile` — its link is the answer's, as every file's — and a media block may name an outside
`url` instead (a WhatsApp media link, a public video). A button a person presses is an action a
project answers; nothing here runs it.

`Block` is the union a message holds, told apart by `kind`. A project's own card is a
`CustomBlock` with its own `type`, drawn by the renderer the screen registered for that type and
by its `fallback` text anywhere else.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import Field, model_validator

from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.sincpro_abstractions import DataTransferObject


class BlockKind(StrEnum):
    """What a block is, so a screen picks how to draw it."""

    RECORD = "record"
    ACTIONS = "actions"
    FIELDS = "fields"
    APPROVAL = "approval"
    AUDIO = "audio"
    VIDEO = "video"
    EVENT = "event"
    LINK = "link"
    TEMPLATE = "template"
    CUSTOM = "custom"


class ActionEmphasis(StrEnum):
    """How loud a button is drawn."""

    STRONG = "strong"
    QUIET = "quiet"


class ApprovalState(StrEnum):
    """Whether a decision was taken, and which."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class TranscriptSource(StrEnum):
    """Who wrote a voice note's transcript."""

    ASSISTANT = "assistant"
    PERSON = "person"


class EventState(StrEnum):
    """Whether an event is to come, happening, over or called off."""

    UPCOMING = "upcoming"
    LIVE = "live"
    ENDED = "ended"
    CANCELLED = "cancelled"


class EventResponse(StrEnum):
    """What the reader answered to an invitation."""

    YES = "yes"
    NO = "no"


class ButtonKind(StrEnum):
    """What a template's button does: answer with its id, open a link, call, or copy a value."""

    REPLY = "reply"
    URL = "url"
    CALL = "call"
    COPY = "copy"


class MediaKind(StrEnum):
    """What a template opens with."""

    IMAGE = "image"
    VIDEO = "video"
    DOCUMENT = "document"


class BlockAction(DataTransferObject):
    """A button on a card. `id` is what the project's action receives when it is pressed."""

    id: str
    label: str
    emphasis: ActionEmphasis | None = None
    danger: bool = False
    href: str = ""
    """A link it opens instead of an action."""
    value: str = ""
    pressed: bool | None = None
    """A toggle's state; `None` when it is not one."""


class BlockField(DataTransferObject):
    """One line of a card: a label and its value."""

    label: str
    value: str


class BlockStatus(DataTransferObject):
    """The state a card shows, as a label."""

    label: str
    tone: str = ""
    """The screen's tone name — `success`, `warning`, `danger` … —, empty for the neutral one."""


class RecordBlock(DataTransferObject):
    """A record as a card: its title, its status, some fields, and what can be done with it.
    `record` names it, so a screen opens it by its own `Get`."""

    kind: Literal[BlockKind.RECORD] = BlockKind.RECORD
    id: str = ""
    record: EntityRef | None = None
    title: str
    subtitle: str = ""
    status: BlockStatus | None = None
    fields: list[BlockField] = []
    actions: list[BlockAction] = []


class ActionsBlock(DataTransferObject):
    """Buttons alone."""

    kind: Literal[BlockKind.ACTIONS] = BlockKind.ACTIONS
    id: str = ""
    actions: list[BlockAction]


class FieldsBlock(DataTransferObject):
    """Labelled values, as a summary."""

    kind: Literal[BlockKind.FIELDS] = BlockKind.FIELDS
    id: str = ""
    title: str = ""
    fields: list[BlockField]


class ApprovalBlock(DataTransferObject):
    """A decision asked for and, once taken, who took it and when."""

    kind: Literal[BlockKind.APPROVAL] = BlockKind.APPROVAL
    id: str = ""
    title: str
    detail: str = ""
    state: ApprovalState = ApprovalState.PENDING
    decided_by: str = ""
    decided_at: datetime | None = None
    actions: list[BlockAction] = []


class AudioBlock(DataTransferObject):
    """A sound — a voice note — played in place. `peaks` draw its wave, each between 0 and 1."""

    kind: Literal[BlockKind.AUDIO] = BlockKind.AUDIO
    id: str = ""
    file: StoredFile | None = None
    url: str = ""
    """Where it is played from when it is not a stored file."""
    duration: float | None = None
    """In seconds."""
    peaks: list[float] = []
    voice_note: bool = False
    """Recorded on the spot, as a chat's voice message — not a file someone attached."""
    transcript: str = ""
    transcript_by: TranscriptSource | None = None

    @model_validator(mode="after")
    def _played_from_somewhere(self) -> Self:
        """A sound needs its stored file or its `url`."""
        if self.file is None and not self.url.strip():
            raise ValueError("an audio block needs its file or its url")
        return self


class VideoBlock(DataTransferObject):
    """A video played in place, from its stored file or an outside `url`."""

    kind: Literal[BlockKind.VIDEO] = BlockKind.VIDEO
    id: str = ""
    file: StoredFile | None = None
    url: str = ""
    poster: StoredFile | None = None
    title: str = ""
    duration: float | None = None
    """In seconds."""

    @model_validator(mode="after")
    def _played_from_somewhere(self) -> Self:
        """A video needs its stored file or its `url`."""
        if self.file is None and not self.url.strip():
            raise ValueError("a video block needs its file or its url")
        return self


class EventBlock(DataTransferObject):
    """A meeting or an appointment: when, where, and the reader's answer."""

    kind: Literal[BlockKind.EVENT] = BlockKind.EVENT
    id: str = ""
    title: str
    start: datetime
    end: datetime | None = None
    all_day: bool = False
    place: str = ""
    link: str = ""
    attendees: list[str] = []
    state: EventState | None = None
    response: EventResponse | None = None
    actions: list[BlockAction] = []


class LinkBlock(DataTransferObject):
    """A link's preview: its title, a description, an image, its site."""

    kind: Literal[BlockKind.LINK] = BlockKind.LINK
    id: str = ""
    url: str
    title: str = ""
    description: str = ""
    image: str = ""
    site: str = ""


class TemplateButton(DataTransferObject):
    """A button of a template: a quick reply (`id`), a link (`href`), a call (`phone`), or a
    value to copy (`value`) — the field its `kind` needs is required."""

    kind: ButtonKind
    label: str
    id: str = ""
    href: str = ""
    phone: str = ""
    value: str = ""

    @model_validator(mode="after")
    def _says_what_it_does(self) -> Self:
        """The field its kind acts on is there: a reply's id, a link's href, a call's phone, a
        copy's value."""
        needed = {
            ButtonKind.REPLY: ("id", self.id),
            ButtonKind.URL: ("href", self.href),
            ButtonKind.CALL: ("phone", self.phone),
            ButtonKind.COPY: ("value", self.value),
        }[self.kind]
        if not needed[1].strip():
            raise ValueError(f"a {self.kind} button needs its {needed[0]}")
        return self


class TemplateMedia(DataTransferObject):
    """The picture, video or document a template opens with."""

    kind: MediaKind
    file: StoredFile | None = None
    url: str = ""
    name: str = ""
    poster: StoredFile | None = None


class TemplateRow(DataTransferObject):
    """One option of a list. `id` is what comes back when the reader picks it."""

    id: str
    title: str
    description: str = ""


class TemplateSection(DataTransferObject):
    """Some options of a list, under a title."""

    title: str = ""
    rows: list[TemplateRow]


class TemplateList(DataTransferObject):
    """A list of options the reader picks one of, in sections."""

    label: str = ""
    sections: list[TemplateSection]


class TemplateBlock(DataTransferObject):
    """A message written from a template, as WhatsApp's: a header, a body with `{{values}}`, a
    footer, and buttons or a list of options. `name` is the template's, as the channel approved it;
    `answer` is what the reader chose, once they did."""

    kind: Literal[BlockKind.TEMPLATE] = BlockKind.TEMPLATE
    id: str = ""
    name: str = ""
    header: str | TemplateMedia | None = None
    body: str
    values: dict[str, str] = {}
    footer: str = ""
    buttons: list[TemplateButton] = []
    options: TemplateList | None = None
    """A list the reader picks from, instead of buttons."""
    answer: str = ""


class CustomBlock(DataTransferObject):
    """A project's own card: `type` names its renderer, `data` is what it draws, and `fallback`
    is the text shown where no renderer knows the type."""

    kind: Literal[BlockKind.CUSTOM] = BlockKind.CUSTOM
    id: str = ""
    type: str
    data: dict[str, Any] = {}
    fallback: str = ""


Block = Annotated[
    RecordBlock
    | ActionsBlock
    | FieldsBlock
    | ApprovalBlock
    | AudioBlock
    | VideoBlock
    | EventBlock
    | LinkBlock
    | TemplateBlock
    | CustomBlock,
    Field(discriminator="kind"),
]
"""Any block, read by its `kind`."""
