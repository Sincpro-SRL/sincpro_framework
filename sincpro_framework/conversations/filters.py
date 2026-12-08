"""Filters a conversation's page can ask, each one a column the event table holds.

A caller puts one in the criteria. The conversation adds it to the record's scope, so the
filter narrows that record's messages and cannot leave the record. What is not a column —
the file, the author's name, a link — is not here: a criteria cannot read it, and a page of
millions of rows must not.

        QueryOrderConversation(
            id=order.id,
            criteria=Criteria(selection=with_attachments()),
        )
        QueryOrderConversation(id=order.id, criteria=Criteria(selection=by_author("ana")))
        QueryOrderConversation(id=order.id, criteria=Criteria(selection=thread(parent.id)))
        QueryOrderConversation(id=order.id, criteria=Criteria(selection=since(monday)))
"""

from datetime import datetime

from sincpro_framework.ddd.criteria import Condition, Operator


def by_author(author_id: str) -> Condition:
    """Messages whose actor is `author_id`. The id, not the name."""
    return Condition(field="actor", value=author_id)


def with_attachments() -> Condition:
    """Messages that carry at least one file."""
    return Condition(field="has_attachments", value=True)


def thread(message_id: str) -> Condition:
    """The replies to `message_id`. The message itself is not one of them."""
    return Condition(field="reply_to", value=message_id)


def since(moment: datetime) -> Condition:
    """Messages written at `moment` or after."""
    return Condition(field="created_at", value=moment, operator=Operator.GTE)
