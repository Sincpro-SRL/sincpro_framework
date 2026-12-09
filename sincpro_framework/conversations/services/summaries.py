"""A record's conversation summed up as its messages' events arrive, and the caller's list of
conversations — the ones they follow, the newest activity first.

    summarize(repo, event, ConversationSummary, answers)       one event taken, once
    listing(repo, ConversationSummary, Subscription, ReadMarker, "ana", False, None, 50)
        ->  ([(summary, unread, muted), …], cursor)
"""

from collections.abc import Callable
from typing import Any

from sincpro_framework.conversations.domain.message import MessageChange, MessageEvent
from sincpro_framework.conversations.domain.subscription import ReadMarker, Subscription
from sincpro_framework.conversations.domain.summary import ConversationSummary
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

EXCERPT_MAX = 140
"""How much of the last message a summary shows."""


def summarize(
    repository: IRepository,
    event: MessageEvent,
    summary_class: type[ConversationSummary],
    answers: Callable[[MessageEvent], bool],
) -> ConversationSummary | None:
    """The record's summary moved by a post — none for anything else.

    1. Only a post that is not an internal note: a note is the staff's, and never answers.
    2. An event it already took (`last_event_id` at or past it) changes nothing: a broker
       delivers at least once, and not always in order.
    3. One more message, the last one this; `answers` says whether it answered — then nothing
       waits —, else the conversation waits for a reply since its first unanswered post.
    Final: saved.
    """
    if event.change != MessageChange.POSTED or event.internal:
        return None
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
    if summary.last_event_id and summary.last_event_id >= event.id:
        return summary
    text = " ".join(event.plain().split())
    summary.messages += 1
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


def listing(
    repository: IRepository,
    summary_class: type[ConversationSummary],
    subscription_class: type[Subscription],
    marker_class: type[ReadMarker],
    person: str,
    awaiting_only: bool,
    cursor: str | None,
    limit: int,
) -> tuple[list[tuple[ConversationSummary, bool, bool]], str | None]:
    """A page of the conversations `person` follows, the newest activity first: each summary,
    whether something in it is unread, and whether they muted it.

    1. What they follow: one read of their subscriptions.
    2. Those records' summaries — only the ones waiting for a reply when `awaiting_only` — as a
       keyset page on the last message's id (UUID v7: its time).
    3. Their read markers for those records: unread when the last message is past theirs.
    Final: the page, and the cursor of the next one when more are left.
    """
    followed: Any = repository.fetch_all(
        subscription_class, Criteria(selection=Condition(field="subscriber", value=person))
    )
    following = {(one.subject_type, one.subject_id): one for one in followed}
    if not following:
        return [], None
    parts: list[Expression] = [
        Condition(
            field="subject_type",
            operator=Operator.IN,
            value=sorted({subject_type for subject_type, _ in following}),
        ),
        Condition(
            field="subject_id",
            operator=Operator.IN,
            value=sorted({subject_id for _, subject_id in following}),
        ),
    ]
    if awaiting_only:
        parts.append(Condition(field="awaiting_reply", value=True))
    newest = Sort.parse("-last_message_id")
    resumed = (
        None
        if cursor is None
        else CursorKeys(keys=(cursor,), ordering=CursorKeys.signature(tuple(newest))).token()
    )
    found = repository.search(
        summary_class,
        Criteria(
            selection=All(all=parts),
            order=newest,
            pagination=Pagination(limit=limit + 1, strategy=Cursor(token=resumed)),
            count=CountMode.NONE,
        ),
    ).items
    summaries = [one for one in found if (one.subject_type, one.subject_id) in following][
        : limit + 1
    ]
    page = summaries[:limit]
    markers: Any = (
        repository.fetch_all(
            marker_class,
            Criteria(
                selection=All(
                    all=[
                        Condition(field="reader", value=person),
                        Condition(
                            field="subject_id",
                            operator=Operator.IN,
                            value=[one.subject_id for one in page],
                        ),
                    ]
                )
            ),
        )
        if page
        else []
    )
    read = {(one.subject_type, one.subject_id): one.last_read for one in markers}
    answered = [
        (
            summary,
            summary.last_message_id
            > read.get((summary.subject_type, summary.subject_id), ""),
            following[(summary.subject_type, summary.subject_id)].muted,
        )
        for summary in page
    ]
    more = len(summaries) > limit
    return answered, (page[-1].last_message_id if more and page else None)
