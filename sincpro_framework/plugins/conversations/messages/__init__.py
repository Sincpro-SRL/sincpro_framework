"""What a message says, wherever it is said: about a record or in a conversation of its own
(`sincpro_framework.plugins.conversations`), and through any channel. One shape, so a screen draws both with the same pieces.

    content.py      MessageContent — the text in a `BodyFormat`, the files, the cards, the mentions
    blocks.py       the cards a message shows, told apart by `kind`: a record, buttons, fields,
                    an approval, a voice note, a video, a meeting, a link, a template, the
                    project's own
"""

from sincpro_framework.plugins.conversations.messages.blocks import (
    ActionEmphasis,
    ActionsBlock,
    ApprovalBlock,
    ApprovalState,
    AudioBlock,
    Block,
    BlockAction,
    BlockField,
    BlockKind,
    BlockStatus,
    ButtonKind,
    CustomBlock,
    EventBlock,
    EventResponse,
    EventState,
    FieldsBlock,
    LinkBlock,
    MediaKind,
    RecordBlock,
    TemplateBlock,
    TemplateButton,
    TemplateList,
    TemplateMedia,
    TemplateRow,
    TemplateSection,
    TranscriptSource,
    VideoBlock,
)
from sincpro_framework.plugins.conversations.messages.content import (
    BodyFormat,
    MessageContent,
)

__all__ = [
    "ActionEmphasis",
    "ActionsBlock",
    "ApprovalBlock",
    "ApprovalState",
    "AudioBlock",
    "Block",
    "BlockAction",
    "BlockField",
    "BlockKind",
    "BlockStatus",
    "BodyFormat",
    "ButtonKind",
    "CustomBlock",
    "EventBlock",
    "EventResponse",
    "EventState",
    "FieldsBlock",
    "LinkBlock",
    "MediaKind",
    "MessageContent",
    "RecordBlock",
    "TemplateBlock",
    "TemplateButton",
    "TemplateList",
    "TemplateMedia",
    "TemplateRow",
    "TemplateSection",
    "TranscriptSource",
    "VideoBlock",
]
