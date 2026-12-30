"""The revisions of one message: what it said each time — its post, then every edit."""

import dataclasses
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import All, Condition, Criteria, Operator, Sort
from sincpro_framework.plugins.conversations.domain.message import Message, MessageChange


def revisions(repository: IRepository, message: Message, events_class: type) -> list[Any]:
    """Its `POSTED` and `EDITED` events, oldest first — one read of the events' entity index —,
    their contents empty once it was redacted: a redaction erases what it said, its history
    included."""
    events = repository.fetch_all(
        events_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="entity_id", value=message.id),
                    Condition(
                        field="change",
                        operator=Operator.IN,
                        value=[MessageChange.POSTED, MessageChange.EDITED],
                    ),
                ]
            ),
            order=Sort.parse("id"),
        ),
    )
    if message.redacted_at is None:
        return list(events)
    return [
        dataclasses.replace(one, body="", files=[], blocks=[], mentions=[]) for one in events
    ]
