"""How far a person read: a record's conversation up to one message (`ReadMarker`), and the
notifications they were told."""

from datetime import UTC, datetime
from typing import Any

from sincpro_framework.conversations.domain.subscription import Notification, ReadMarker
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Cursor,
    Expression,
    Operator,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.criteria.domain.pagination import CursorKeys


def mark_read(
    repository: IRepository,
    marker_class: type[ReadMarker],
    subject: tuple[str, str],
    reader: str,
    last_read: str,
) -> ReadMarker:
    """`reader` read the record's conversation up to the message `last_read` — never back: a
    marker only moves forward, as two devices read at their own pace."""
    found: Any = repository.fetch_all(
        marker_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subject_type", value=subject[0]),
                    Condition(field="subject_id", value=subject[1]),
                    Condition(field="reader", value=reader),
                ]
            )
        ),
    )
    marker = (
        found[0]
        if found
        else marker_class(subject_type=subject[0], subject_id=subject[1], reader=reader)
    )
    if last_read > marker.last_read:
        marker.last_read = last_read
        repository.save(marker)
    return marker


def inbox(
    repository: IRepository,
    notification_class: type[Notification],
    recipient: str,
    unread_only: bool,
    cursor: str | None,
    limit: int,
) -> tuple[list[Notification], str | None, int]:
    """A page of `recipient`'s notifications newest first, the cursor of the next, and how many
    are unread — a keyset read and a count, the first page or the thousandth."""
    mine: list[Expression] = [Condition(field="recipient", value=recipient)]
    unread = [*mine, Condition(field="read_at", operator=Operator.IS_NULL, value=True)]
    newest = Sort.parse("-id")
    resumed = (
        None
        if cursor is None
        else CursorKeys(keys=(cursor,), ordering=CursorKeys.signature(tuple(newest))).token()
    )
    found = repository.search(
        notification_class,
        Criteria(
            selection=All(all=unread if unread_only else mine),
            order=newest,
            pagination=Pagination(limit=limit + 1, strategy=Cursor(token=resumed)),
            count=CountMode.NONE,
        ),
    ).items
    counted = repository.search(
        notification_class,
        Criteria(
            selection=All(all=unread), pagination=Pagination(limit=0), count=CountMode.EXACT
        ),
    )
    page = list(found[:limit])
    more = len(found) > limit
    return (
        page,
        page[-1].id if more and page else None,
        0 if counted.count is None else counted.count.value,
    )


def mark_notifications_read(
    repository: IRepository,
    notification_class: type[Notification],
    recipient: str,
    ids: list[str],
) -> int:
    """`recipient`'s notifications `ids` read — every unread one when `ids` is empty —, and how
    many changed. Another person's id is not theirs to mark: it is skipped."""
    parts: list[Expression] = [
        Condition(field="recipient", value=recipient),
        Condition(field="read_at", operator=Operator.IS_NULL, value=True),
    ]
    if ids:
        parts.append(Condition(field="id", operator=Operator.IN, value=ids))
    now = datetime.now(UTC)
    changed = 0
    for notification in repository.fetch_all(
        notification_class, Criteria(selection=All(all=parts))
    ):
        notification.read_at = now
        repository.save(notification)
        changed += 1
    return changed
