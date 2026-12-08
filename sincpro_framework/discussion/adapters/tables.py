"""The columns a record's discussion adds to the context's event table — SQLAlchemy's, so this
module needs the `[sqlalchemy]` extra and is imported by its path:

    from sincpro_framework.data_layer.orm import map_events, template_table
    from sincpro_framework.discussion.adapters.tables import comment_columns

    events = template_table.event_table("sales_events", metadata, *comment_columns())
    map_events(mapper, SalesEvent, events)
"""

from sqlalchemy import Boolean, Column, Text


def comment_columns() -> list[Column]:
    """What a record's discussion filters in the database, beside the envelope.

        out     internal BOOLEAN — a note; empty on every other event
                target_id TEXT, indexed — the comment an amendment changes; empty on every
                other event

    A timeline leaves the notes out for a reader who does not read them, and never shows an
    amendment as an entry: both are conditions on these columns, so a page is one read of the
    record's index, and the amendments of the comments on it one read of `target_id`'s.
    `CommentPosted.internal` and `CommentAmended.target_id` declare themselves columns
    (`metadata={"column": True}`): mapping either to a table without them is refused, since a
    filter on a field in the payload is dropped and the read could not work.
    """
    return [
        Column("internal", Boolean),
        Column("target_id", Text, index=True),
    ]
