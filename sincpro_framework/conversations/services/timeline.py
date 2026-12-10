"""A record's timeline: its messages and, when asked, its own events, newest first, a page at a
time — or one thread's replies.

Two reads a page, the first page or the thousandth: the messages by the record's index, and the
record's events by theirs — each resumed past the cursor and one past the page, then merged by
id. Ids are UUID v7 in both tables, so ordering by id is ordering by time, and the cursor — the
last id answered — is one point in both: each read resumes from it as the repository's own keyset
does (`CursorKeys`). A note the caller does not read is left out by the first read,
never after the page is cut: a page thinned afterwards is short, and its cursor wrong.

`after` turns it around: what is newer than an id the screen already shows, oldest first — the
same two reads, resumed forward — so a screen that refreshes asks only for what it lacks.
"""

from typing import Any

from sincpro_framework.conversations.domain.message import Message
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Cursor,
    Expression,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.criteria.domain.pagination import CursorKeys
from sincpro_framework.ddd.reads.reads import subject, told


def page(
    repository: IRepository,
    message_class: type[Message],
    events_class: type | None,
    about: tuple[str, str],
    record: tuple[str, str],
    reads_internal: bool,
    cursor: str | None,
    limit: int,
    unreadable: frozenset[str],
    display: str,
    after: str | None = None,
    thread_id: str = "",
) -> tuple[list[Any], str | None]:
    """One page of the timeline — messages and events newest first — and the cursor of the
    next, none when this one is the last.

        page(repo, SalesMessage, SalesEvent, ("sales.Order", "0192…"), ("Order", "0192…"),
             True, None, 50, frozenset(), "number")
            ->  ([SalesMessage(…), OrderPaid(…), SalesMessage(…)], "0193…")

    1. The record's messages (`about`) of the main timeline — or of the thread `thread_id`
       names —, without notes unless `reads_internal`, older than `cursor`, `limit + 1` of
       them.
    2. With `events_class`, in the main timeline only, the record's own events (`record`: its
       entity and identity) the same way, each as the caller is told it (`told`).
    3. With `after`, the same reads forward: newer than `after`, oldest first.
    Final: both merged by id, cut at `limit`; the cursor is the last id when more are left.
    """
    forward = after is not None
    newest = Sort.parse("id" if forward else "-id")
    point = after if forward else cursor
    resumed = (
        None
        if point is None
        else CursorKeys(keys=(point,), ordering=CursorKeys.signature(tuple(newest))).token()
    )
    wanted = Pagination(limit=limit + 1, strategy=Cursor(token=resumed))
    parts: list[Expression] = [
        Condition(field="subject_type", value=about[0]),
        Condition(field="subject_id", value=about[1]),
        Condition(field="thread_id", value=thread_id),
    ]
    if not reads_internal:
        parts.append(Condition(field="internal", value=False))
    found: list[Any] = list(
        repository.search(
            message_class,
            Criteria(
                selection=All(all=parts),
                order=newest,
                pagination=wanted,
                count=CountMode.NONE,
            ),
        ).items
    )
    if events_class is not None and not thread_id:
        events = repository.search(
            events_class,
            Criteria(
                selection=subject(*record),
                order=newest,
                pagination=wanted,
                count=CountMode.NONE,
            ),
        ).items
        found.extend(told(one, unreadable, display) for one in events)
    found.sort(key=lambda one: one.id, reverse=not forward)
    answered = found[:limit]
    more = len(found) > limit
    return [one.shown() if isinstance(one, Message) else one for one in answered], (
        answered[-1].id if more and answered else None
    )
