"""What a conversation does once its writes committed — tell a topic, hand a delivery to a
provider: never before the commit, never after a rollback.

    once_committed(repository, lambda: notices.notify(topic, position))

Context: inside a unit of work the action waits for its commit and a rollback drops it; outside
one every save committed on its own, so it runs at once — as `PublishOnCommit` hands on events.
"""

from collections.abc import Callable

from sincpro_framework.ddd import IRepository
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
