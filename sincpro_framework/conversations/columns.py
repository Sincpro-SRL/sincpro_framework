"""The columns a context adds to its event table when it keeps conversations.

They are not part of the core envelope. A context that has no conversation does not pass
them, and its table does not grow them.

    events = event_table("shop_events", metadata, *message_columns())
    map_events(mapper, ShopEvent, events)
"""

from sqlalchemy import Boolean, Column, Text


def message_columns() -> list[Column]:
    """`internal`, `has_attachments` and `reply_to`, each nullable.

    Empty is not a note, not a file and not a reply, so a row written before the column
    existed stays out of those filters.
    """
    return [
        Column("internal", Boolean),
        Column("has_attachments", Boolean),
        Column("reply_to", Text),
    ]
