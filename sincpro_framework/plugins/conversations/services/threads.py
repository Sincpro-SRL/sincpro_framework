"""Threads: replies under one message of a conversation — counted on it, read apart from the main
timeline, and told to whoever takes part in them.

    replies(repo, SalesMessage, ("sales.Order", "0192…"), ["0193…", "0194…"])
        ->  {"0193…": 4}                       one grouped count for a page of roots
    participants(repo, SalesMessage, event)   ->  ["ana", "luis"]   the root's author and repliers

A thread is one level deep, as Slack's and Discord's are: its root is a message of the main
timeline, never itself a reply.
"""

from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import All, Condition, Criteria, Expression, Operator
from sincpro_framework.ddd.repositories.capabilities import Analyzes
from sincpro_framework.plugins.conversations.domain.message import Message, MessageEvent


def _in(subject: tuple[str, str], extra: list[Expression]) -> Criteria:
    """The messages of the conversation `subject` the `extra` conditions select."""
    return Criteria(
        selection=All(
            all=[
                Condition(field="subject_type", value=subject[0]),
                Condition(field="subject_id", value=subject[1]),
                *extra,
            ]
        )
    )


def replies(
    repository: IRepository,
    message_class: type[Message],
    subject: tuple[str, str],
    roots: list[str],
    reads_internal: bool,
) -> dict[str, int]:
    """How many replies each of `roots` has in the conversation — notes only for who reads
    them; one grouped count where the store folds numbers, else one count each."""
    if not roots:
        return {}
    hidden: list[Expression] = (
        [] if reads_internal else [Condition(field="internal", value=False)]
    )
    if isinstance(repository, Analyzes):
        rows = repository.group_by(
            message_class,
            ["thread_id"],
            _in(
                subject,
                [Condition(field="thread_id", operator=Operator.IN, value=roots), *hidden],
            ),
        )
        return {row["thread_id"]: row["count"] for row in rows if row["count"]}
    counted: dict[str, int] = {}
    for root in roots:
        found = repository.count(
            message_class, _in(subject, [Condition(field="thread_id", value=root), *hidden])
        )
        if found.value:
            counted[root] = found.value
    return counted


def participants(
    repository: IRepository, message_class: type[Message], event: MessageEvent
) -> list[str]:
    """Who takes part in the thread `event` was said in: the root's author and everyone who
    replied in it — one grouped read of the thread's authors."""
    subject = (event.subject_type, event.subject_id)
    root: Any = repository.get(message_class, event.thread_id)
    authors = {root.author} if root is not None else set()
    if isinstance(repository, Analyzes):
        rows = repository.group_by(
            message_class,
            ["author"],
            _in(subject, [Condition(field="thread_id", value=event.thread_id)]),
        )
        authors.update(row["author"] for row in rows)
    else:
        authors.update(
            one.author
            for one in repository.fetch_all(
                message_class,
                _in(subject, [Condition(field="thread_id", value=event.thread_id)]),
            )
        )
    return sorted(author for author in authors if author)
