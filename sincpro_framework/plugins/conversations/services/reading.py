"""How far a person read: a conversation up to one message (`ReadMarker`) — its notifications
with it —, and the notifications they were told."""

from datetime import UTC, datetime
from typing import Any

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
from sincpro_framework.ddd.repositories.capabilities import WritesInBulk
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    ReadMarker,
)


def _read_now(
    repository: IRepository, notification_class: type[Notification], parts: list[Expression]
) -> int:
    """The unread notifications `parts` select, read now — in one statement where the store
    writes in bulk, one by one otherwise —, and how many."""
    selection = All(
        all=[*parts, Condition(field="read_at", operator=Operator.IS_NULL, value=True)]
    )
    now = datetime.now(UTC)
    if isinstance(repository, WritesInBulk):
        return repository.update_all(
            notification_class, Criteria(selection=selection), {"read_at": now}
        )
    changed = 0
    for notification in repository.fetch_all(
        notification_class, Criteria(selection=selection)
    ):
        notification.read_at = now
        repository.save(notification)
        changed += 1
    return changed


def mark_read(
    repository: IRepository,
    marker_class: type[ReadMarker],
    notification_class: type[Notification],
    subject: tuple[str, str],
    reader: str,
    last_read: str,
) -> ReadMarker:
    """`reader` read the conversation up to the message `last_read` — never back: a marker
    only moves forward, as two devices read at their own pace. Their unread notifications of
    the conversation up to that message — a handful, read and compared by their message's id,
    a UUID v7 — are read too: the badge clears with the conversation."""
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
    mine: list[Expression] = [
        Condition(field="recipient", value=reader),
        Condition(field="subject_type", value=subject[0]),
        Condition(field="subject_id", value=subject[1]),
        Condition(field="read_at", operator=Operator.IS_NULL, value=True),
    ]
    seen = [
        one.id
        for one in repository.fetch_all(notification_class, Criteria(selection=All(all=mine)))
        if one.message_id <= marker.last_read
    ]
    if seen:
        _read_now(
            repository,
            notification_class,
            [
                Condition(field="recipient", value=reader),
                Condition(field="id", operator=Operator.IN, value=seen),
            ],
        )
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
    parts: list[Expression] = [Condition(field="recipient", value=recipient)]
    if ids:
        parts.append(Condition(field="id", operator=Operator.IN, value=ids))
    return _read_now(repository, notification_class, parts)
