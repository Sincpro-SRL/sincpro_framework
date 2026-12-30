"""A record's conversation summed up as its messages' events arrive, and the caller's list of
conversations — the ones they follow, the newest activity first.

    summarize(repo, event, ConversationSummary, answers)       one event taken, once
    listing(repo, ConversationSummary, Subscription, ReadMarker, Notification, "ana", False,
            None, 50)
        ->  ([Listed(summary, unread, notified, level), …], cursor)
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Any_,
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
from sincpro_framework.ddd.exceptions import StaleAggregate
from sincpro_framework.ddd.repositories.capabilities import Analyzes
from sincpro_framework.plugins.conversations.domain.message import MessageChange, MessageEvent
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
    ReadMarker,
    Subscription,
)
from sincpro_framework.plugins.conversations.domain.summary import ConversationSummary

EXCERPT_MAX = 140
"""How much of the last message a summary shows."""

TAKEN_MAX = 32
"""How many of the last events a summary remembers it took — a redelivery within them changes
nothing."""

ATTEMPTS = 3
"""How many times a summary is read again when another event moved it at the same time."""


@dataclass(frozen=True)
class Listed:
    """One conversation of a person's list: its summary, whether something in it is unread for
    them, how many of their notifications in it are unread, and how much they are told."""

    summary: ConversationSummary
    unread: bool
    notified: int
    level: NotificationLevel


def exactly(subjects: list[tuple[str, str]]) -> Expression:
    """The rows of exactly these conversations — one `IN` per kind of record, never two lists
    that cross pairs nobody named."""
    by_type: dict[str, list[str]] = {}
    for subject_type, subject_id in subjects:
        by_type.setdefault(subject_type, []).append(subject_id)
    return Any_(
        any=[
            All(
                all=[
                    Condition(field="subject_type", value=subject_type),
                    Condition(field="subject_id", operator=Operator.IN, value=sorted(ids)),
                ]
            )
            for subject_type, ids in sorted(by_type.items())
        ]
    )


def _taken(
    repository: IRepository,
    event: MessageEvent,
    summary_class: type[ConversationSummary],
    answers: Callable[[MessageEvent], bool],
) -> ConversationSummary:
    """The record's summary with `event` taken, saved — or as it was when it took it already."""
    found: Any = repository.fetch_all(
        summary_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subject_type", value=event.subject_type),
                    Condition(field="subject_id", value=event.subject_id),
                ]
            )
        ),
    )
    summary = (
        found[0]
        if found
        else summary_class(subject_type=event.subject_type, subject_id=event.subject_id)
    )
    if event.id in summary.taken or event.id == summary.last_event_id:
        return summary
    summary.messages += 1
    summary.taken = [*summary.taken, event.id][-TAKEN_MAX:]
    if event.id > summary.last_event_id:
        text = " ".join(event.plain().split())
        summary.last_message_id = event.entity_id
        summary.last_author = event.actor or ""
        summary.last_excerpt = text if len(text) <= EXCERPT_MAX else f"{text[:EXCERPT_MAX]}…"
        summary.last_at = event.created_at
        summary.last_event_id = event.id
        if answers(event):
            summary.awaiting_reply, summary.awaiting_since = False, None
        else:
            summary.awaiting_since = summary.awaiting_since or event.created_at
            summary.awaiting_reply = True
    repository.save(summary)
    return summary


def summarize(
    repository: IRepository,
    event: MessageEvent,
    summary_class: type[ConversationSummary],
    answers: Callable[[MessageEvent], bool],
) -> ConversationSummary | None:
    """The record's summary moved by a post — none for anything else.

    1. Only a post in the main timeline that is not an internal note: a note is the staff's,
       and a reply in a thread is the thread's.
    2. An event it took already (among its last `TAKEN_MAX`) changes nothing: a broker
       delivers at least once.
    3. One more message. The newest event it took moves the last message; `answers` says
       whether it answered — then nothing waits —, else the conversation waits for a reply
       since its first unanswered post. A late event — older than one taken — is counted
       and moves nothing else: a broker does not always deliver in order.
    Final: saved — read again when another event moved it at the same time.
    """
    if event.change != MessageChange.POSTED or event.internal or event.thread_id:
        return None
    for attempt in range(ATTEMPTS):
        try:
            return _taken(repository, event, summary_class, answers)
        except StaleAggregate:
            if attempt == ATTEMPTS - 1:
                raise
    return None


def unread_notifications(
    repository: IRepository,
    notification_class: type[Notification],
    person: str,
    page: list[ConversationSummary],
) -> dict[tuple[str, str], int]:
    """How many of `person`'s notifications are unread in each conversation of `page` — one
    grouped count where the store folds numbers, else one count each."""
    if not page:
        return {}
    unread: list[Expression] = [
        Condition(field="recipient", value=person),
        Condition(field="read_at", operator=Operator.IS_NULL, value=True),
    ]
    subjects = [(one.subject_type, one.subject_id) for one in page]
    if isinstance(repository, Analyzes):
        rows = repository.group_by(
            notification_class,
            ["subject_type", "subject_id"],
            Criteria(selection=All(all=[*unread, exactly(subjects)])),
        )
        return {(row["subject_type"], row["subject_id"]): row["count"] for row in rows}
    counted: dict[tuple[str, str], int] = {}
    for subject_type, subject_id in subjects:
        found = repository.count(
            notification_class,
            Criteria(
                selection=All(
                    all=[
                        *unread,
                        Condition(field="subject_type", value=subject_type),
                        Condition(field="subject_id", value=subject_id),
                    ]
                )
            ),
        )
        counted[(subject_type, subject_id)] = found.value
    return counted


def listing(
    repository: IRepository,
    summary_class: type[ConversationSummary],
    subscription_class: type[Subscription],
    marker_class: type[ReadMarker],
    notification_class: type[Notification],
    person: str,
    awaiting_only: bool,
    cursor: str | None,
    limit: int,
    subject_type: str | None = None,
) -> tuple[list[Listed], str | None]:
    """A page of the conversations `person` follows, the newest activity first.

    1. What they follow — of one kind of record with `subject_type` (`chats.Chat`): one read of
       their subscriptions, by the `(subscriber)` index.
    2. Those conversations' summaries — only the ones waiting for a reply when
       `awaiting_only` —, exactly those pairs, as a keyset page on the last message's id
       (UUID v7: its time).
    3. Their read markers: unread when the last message is past theirs.
    4. Their unread notifications in each, counted.
    Final: the page, and the cursor of the next one when more are left.
    """
    mine: list[Expression] = [Condition(field="subscriber", value=person)]
    if subject_type is not None:
        mine.append(Condition(field="subject_type", value=subject_type))
    followed: Any = repository.fetch_all(
        subscription_class, Criteria(selection=All(all=mine))
    )
    following = {(one.subject_type, one.subject_id): one for one in followed}
    if not following:
        return [], None
    parts: list[Expression] = [exactly(list(following))]
    if awaiting_only:
        parts.append(Condition(field="awaiting_reply", value=True))
    newest = Sort.parse("-last_message_id")
    resumed = (
        None
        if cursor is None
        else CursorKeys(keys=(cursor,), ordering=CursorKeys.signature(tuple(newest))).token()
    )
    found = list(
        repository.search(
            summary_class,
            Criteria(
                selection=All(all=parts),
                order=newest,
                pagination=Pagination(limit=limit + 1, strategy=Cursor(token=resumed)),
                count=CountMode.NONE,
            ),
        ).items
    )
    page = found[:limit]
    markers: Any = (
        repository.fetch_all(
            marker_class,
            Criteria(
                selection=All(
                    all=[
                        Condition(field="reader", value=person),
                        exactly([(one.subject_type, one.subject_id) for one in page]),
                    ]
                )
            ),
        )
        if page
        else []
    )
    read = {(one.subject_type, one.subject_id): one.last_read for one in markers}
    notified = unread_notifications(repository, notification_class, person, page)
    listed = [
        Listed(
            summary,
            summary.last_message_id
            > read.get((summary.subject_type, summary.subject_id), ""),
            notified.get((summary.subject_type, summary.subject_id), 0),
            following[(summary.subject_type, summary.subject_id)].level,
        )
        for summary in page
    ]
    more = len(found) > limit
    return listed, (page[-1].last_message_id if more and page else None)
