"""What a conversation does around its writes' commit — tell a topic, hand a delivery to a provider
once it committed, never before nor after a rollback —, and a write that may collide undone alone.

    once_committed(repository, lambda: notices.notify(topic, position))
    with apart(repository):
        repository.save(chat)                  a DuplicateAggregate leaves the unit going
    saved_apart(repository, notifications)     the ones nobody else saved first

Context: inside a unit of work an action waits for its commit and a rollback drops it; outside
one every save committed on its own, so it runs at once — as `PublishOnCommit` hands on events.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.exceptions import DuplicateAggregate
from sincpro_framework.ddd.repositories.capabilities import Transacts
from sincpro_framework.exceptions import ProgrammingError


def once_committed(repository: IRepository, action: Callable[[], None]) -> None:
    """`action` run once what `repository` wrote committed: after the commit of the unit of
    work in play, or at once when none is open."""
    if isinstance(repository, Transacts):
        try:
            repository.after_commit(action)
            return
        except ProgrammingError:
            pass  # outside a unit of work: the write committed on its own
    action()


@contextmanager
def apart(repository: IRepository) -> Generator[None]:
    """A write that may collide with another's — a unique value two deliveries of one event race
    for —, undone alone: inside a unit of work, in a savepoint of its own, so the unit goes on
    once the collision was caught; outside one, as it is — each save commits on its own.

    Context: a failed flush leaves the unit's session waiting for a rollback; without the
    savepoint, catching `DuplicateAggregate` and going on would fail at the next statement.
    """
    savepoint: Any = getattr(repository, "savepoint", None)
    try:
        if savepoint is not None:
            getattr(repository, "session")
    except ProgrammingError:
        savepoint = None  # outside a unit of work: no session to protect
    if savepoint is None:
        yield
        return
    with savepoint():
        yield


def saved_apart[T](repository: IRepository, records: list[T]) -> list[T]:
    """The new `records` this call saved, in the order given: one whose unique value another
    call saved first is left out, and the unit of work goes on.

        saved_apart(repository, [<ana's notification>, <beatriz's>])    ->  both
        … another delivery of the event told beatriz meanwhile          ->  [<ana's>]

    Together, in one savepoint — a message told to three hundred people is one insert —, and
    each in its own only once one of them collided: nothing says which one did.
    """
    if not records:
        return []
    try:
        with apart(repository):
            repository.save(records)
        return records
    except DuplicateAggregate:
        pass
    saved: list[T] = []
    for record in records:
        try:
            with apart(repository):
                repository.save(record)
        except DuplicateAggregate:
            continue
        saved.append(record)
    return saved
