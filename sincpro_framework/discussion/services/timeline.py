"""A record's timeline: its facts and its comments, newest first, a page at a time — each comment
as its amendments left it, never an amendment on its own.

Two reads a page, the first page or the thousandth: the page by the record's index, then the
amendments of the comments on it by `target_id`. A note a caller does not read is left out in
the first read, never after the page is cut — a page thinned afterwards is short, and its cursor
wrong.
"""

import dataclasses
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    Criteria,
    Expression,
    Not,
    Operator,
    Sort,
)
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.reads.reads import subject, told
from sincpro_framework.discussion.domain.comment import (
    CommentAmended,
    CommentPosted,
    wire_names,
)


def notes_left_out(events: type) -> Not | None:
    """The filter that leaves the notes out of a read of `events`; none when no comment class
    is under `events`.

        notes_left_out(ShopEvent)   ->  Not(All([name IN ("shop.v1.comment",), internal == True]))

    A fact holds no `internal`: `name IN` is false for it, so the `Not` lets it through on every
    engine — SQL's NULL included.
    """
    comment_names = wire_names(CommentPosted, events)
    if not comment_names:
        return None
    return Not(
        negate=All(
            all=[
                Condition(field="name", operator=Operator.IN, value=comment_names),
                Condition(field="internal", value=True),
            ]
        )
    )


def timeline_page(
    repository: IRepository,
    entity: type,
    identity: str,
    events: type,
    notes: Not | None,
    asked: Criteria,
    facts: bool = True,
) -> tuple[Any, Criteria]:
    """One page of the record's timeline, and the criteria it was read with.

        timeline_page(repository, Order, "0192…", ShopEvent, None, Criteria())
            ->  (EntityCollection([ShopComment(pinned=True, …), OrderOpened(…)], cursor=…), …)

    1. The record's events by its type and identity, without the amendments (by the wire names
       of the classes under `events`), without `notes` when given, and its comments alone
       without `facts`; newest first. `asked` is laid over it — its filter adds, its order and
       page replace.
    2. The amendments of the comments on the page, in one read, folded onto each.
    Final: each entry as the caller is told it (`told`) — a field of the record it may not read
       left out.
    """
    parts: list[Expression] = [subject(entity.__name__, identity)]
    amendment_names = wire_names(CommentAmended, events)
    if amendment_names:
        parts.append(
            Not(negate=Condition(field="name", operator=Operator.IN, value=amendment_names))
        )
    if notes is not None:
        parts.append(notes)
    if not facts:
        parts.append(
            Condition(
                field="name", operator=Operator.IN, value=wire_names(CommentPosted, events)
            )
        )
    criteria = Criteria(selection=All(all=parts), order=Sort.parse("-id")).replaced_by(asked)
    page = repository.search(events, criteria)
    shown = [one.id for one in page.items if isinstance(one, CommentPosted)]
    by_comment: dict[str, list[CommentAmended]] = {}
    if shown:
        amendments = repository.fetch_all(
            events,
            Criteria(
                selection=Condition(field="target_id", operator=Operator.IN, value=shown),
                order=Sort.parse("id"),
            ),
        )
        for one in amendments.items:
            by_comment.setdefault(one.target_id, []).append(one)
    unreadable = FieldAccess.current().unreadable(entity)
    display = model_of(entity).presented.display
    entries = tuple(
        told(
            (
                one.amended(by_comment.get(one.id, []))
                if isinstance(one, CommentPosted)
                else one
            ),
            unreadable,
            display,
        )
        for one in page.items
    )
    return dataclasses.replace(page, items=entries), criteria
