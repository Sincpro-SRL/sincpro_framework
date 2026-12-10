"""A conversation tells its own changes: once a write of its messages committed, the record's
topic stands at a new position — what a screen streaming it reads again on.

    told_after_commit(repository, use_context().notices(), "conversation:sales.Order:0192…")

Context: inside a unit of work the notice waits for its commit and a rollback drops it; outside
one every save committed on its own, so it is told at once — as `PublishOnCommit` hands on
events. Nothing else is wired: no publisher, no subscriber, no event the project must name.
"""

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.data_layer.store import ChangeNotices
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.repositories.capabilities import Transacts
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.sincpro_logger import logger


def told_after_commit(repository: IRepository, notices: ChangeNotices, topic: str) -> None:
    """`topic` at a new position once what `repository` wrote committed. What was saved stays
    saved when the notice cannot be told: a screen streaming it reads the position again."""
    position = new_entity_id()

    def tell() -> None:
        try:
            notices.notify(topic, position)
        except Exception as error:
            logger.warning(f"{topic}: its change was not told: {error}")

    if isinstance(repository, Transacts):
        try:
            repository.after_commit(tell)
            return
        except ProgrammingError:
            pass  # outside a unit of work: the write committed on its own
    tell()
