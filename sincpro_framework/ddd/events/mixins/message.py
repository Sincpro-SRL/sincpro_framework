"""The message lives in `sincpro_framework.conversations`. Imported here so an event package
keeps the name, and so a table that already filtered `internal` keeps finding it.
"""

from sincpro_framework.conversations.message import (
    ATTACHMENT_MAX,
    BODY_MAX,
    LINK_MAX,
    MESSAGE_FIELDS,
    Attachment,
    Author,
    Message,
    attachment_limit,
    body_limit,
    carried,
    link_limit,
    messages_of,
    spoken,
)

__all__ = [
    "ATTACHMENT_MAX",
    "BODY_MAX",
    "LINK_MAX",
    "MESSAGE_FIELDS",
    "Attachment",
    "Author",
    "Message",
    "attachment_limit",
    "body_limit",
    "carried",
    "link_limit",
    "messages_of",
    "spoken",
]
