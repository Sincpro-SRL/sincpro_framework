"""`PublishOnCommit`: what the aggregates of a write recorded, handed to a publisher once the write
committed — and the stored event stamped with how its delivery went.

    Repository(database, hooks, publish_on_commit=rabbit)            every deliverable event
    Repository(database, publish_on_commit=PublishOnCommit(rabbit, entities=[Invoice],
                                                           when=lambda event: ...))

    class InvoiceEvents(PublishOnCommit):                            to measure
        def publishes(self, event): ...                             what goes out
        def publisher_of(self, event): ...                          and where

**After the commit, never before.** Inside a unit of work the events wait for its `after_commit`,
and a rollback drops them; outside one every save commits on its own, so they go out as it
returns. Which events, in what order, and whether a failure matters is the project's to say in its
Feature; this is the default way, opted into per repository — where each bounded context already
wires its store.

**Taken, once.** What goes out is pulled from the aggregate and the rest recorded back, so a later
save — or the Feature's own `pull_events()` — never hands the same event on twice.

**Stamped where it is stored.** A `DeliverableEventMixin` event the repository stored is marked
delivered or failed in a unit of work of its own: at once for a publisher that answered in the
call, when its `Future` resolves for one that forwards later. A publisher that raises never undoes
the commit: its error is logged and stamped.

**Handed again when the process died.** A process that falls between the commit and the hand-off
leaves rows with no delivery: `redeliver(repository, InvoiceEvent)` — from a cron — hands on the
ones older than a moment, oldest first, and stamps them as they go.
"""

from collections.abc import Callable, Sequence
from concurrent.futures import Future
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    CountMode,
    Criteria,
    Cursor,
    Operator,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.entity import extensions, utc_now
from sincpro_framework.ddd.events import DeliverableEventMixin, DomainEvent
from sincpro_framework.ddd.repositories.capabilities import Transacts
from sincpro_framework.sincpro_logger import logger

if TYPE_CHECKING:
    from sincpro_framework.ddd.repositories.repository import IRepository


class Publishes(Protocol):
    """What the events are handed to — a `Publisher`, or anything with its `publish`."""

    def publish(self, message: Any, /) -> Any:
        """Send `message` on: an answer, nothing, or a `Future` of a delivery still to come."""
        ...


class PublishOnCommit:
    """Hands the events a write recorded to a publisher once it committed. See the module."""

    def __init__(
        self,
        publisher: Publishes,
        entities: Sequence[type] = (),
        when: Callable[[DomainEvent], bool] | None = None,
    ) -> None:
        """`entities` narrows to the events those aggregates recorded; `when` to the events it
        admits — both on top of the mark.

            PublishOnCommit(rabbit)                                  every deliverable event
            PublishOnCommit(rabbit, entities=[Invoice, Payment])     theirs only
            PublishOnCommit(rabbit, when=lambda event: event.entity_id != "")
        """
        self.publisher = publisher
        self.entities: tuple[type, ...] = tuple(entities)
        self.when = when

    def publishes(self, event: DomainEvent) -> bool:
        """Whether `event` goes out: marked `DeliverableEventMixin`, recorded by one of
        `entities` — or by a class that extends it — when they were given, and admitted by
        `when`. Override to say otherwise."""
        recording = {
            one.__name__ for entity in self.entities for one in extensions.classes_of(entity)
        }
        return (
            isinstance(event, DeliverableEventMixin)
            and (not recording or event.entity_type in recording)
            and (self.when is None or self.when(event))
        )

    def publisher_of(self, event: DomainEvent) -> Publishes:
        """Where `event` goes — the one publisher given. Override for one per event; a channel
        per event is the queue's `channel_of`, not another publisher."""
        return self.publisher

    def _taken(self, records: list[Any], newness: list[bool]) -> list[DomainEvent]:
        """The events of a write that go out, in the order they were recorded.

        1. An event saved as a record of its own goes out when it was never tried: a
           deliverable one with no attempt yet and never handed on — its stamp, saved later, has
           one, and `redeliver` notes `handed_at` before it hands it — any other when the write
           inserted it.
        2. An aggregate's events are pulled; what does not go out is recorded back on it.

        Context: an event's table has no version, so a stored event read back looks new; what
        it says about its own delivery is what tells a stamp from a first save.
        """
        taken: list[DomainEvent] = []
        for one, is_new in zip(records, newness):
            if isinstance(one, DomainEvent):
                untried = (
                    one.delivery_attempts == 0 and "handed_at" not in one.delivery
                    if isinstance(one, DeliverableEventMixin)
                    else is_new
                )
                if untried and self.publishes(one):
                    taken.append(one)
                continue
            pull = getattr(one, "pull_events", None)
            if pull is None:
                continue
            for event in pull():
                if self.publishes(event):
                    taken.append(event)
                else:
                    one.record(event)
        return taken

    def _stamped(
        self,
        repository: "IRepository",
        event: DomainEvent,
        delivered_at: datetime | None,
        attempts: int,
        error: str | None,
    ) -> None:
        """The stored copy of `event` marked delivered at `delivered_at`, or failed with
        `error` — in a unit of work of its own, where the store has them.

        Context: the stored row is read claimed (`for_update`), so a stamp waits for a
        `redeliver` holding it and builds on what it wrote (`handed_at`). An event that is not
        marked, or whose kind this store does not hold — an event class with no table — has
        nothing to stamp. A stamp that fails is logged and nothing
        more: the delivery already happened.
        """
        if not isinstance(event, DeliverableEventMixin) or not repository._keeps(type(event)):
            return
        opened = (
            repository.context()
            if isinstance(repository, Transacts)
            else nullcontext(repository)
        )
        try:
            with opened as store:
                stored = store.get(type(event), event.id, for_update=True)
                if stored is None:
                    return
                if delivered_at is not None:
                    stored.delivered(delivered_at, attempts)
                else:
                    stored.failed(error or "not delivered", attempts)
                store.save(stored)
        except Exception:  # noqa: BLE001 - a stamp never undoes a delivery
            logger.exception(f"the delivery of {event.name} {event.id} could not be stamped")

    def _handed(self, repository: "IRepository", event: DomainEvent) -> None:
        """`event` to its publisher, and stamped as it went: at once, or once the `Future` the
        publisher answered resolves to its `Forwarded` (`delivered_at`, `attempts`,
        `last_error`)."""
        try:
            answered = self.publisher_of(event).publish(event)
        except Exception as error:  # noqa: BLE001 - the commit stands, whatever it raised
            reason = f"{type(error).__name__}: {error}"
            logger.warning(
                f"{event.name} {event.id} was not published after the commit: {reason}"
            )
            self._stamped(repository, event, None, 1, reason)
            return
        if not isinstance(answered, Future):
            self._stamped(repository, event, utc_now(), 1, None)
            return

        def forwarded(done: Future[Any]) -> None:
            """The forwarding's report, stamped — read by its fields, whatever forwarded it."""
            report = done.result()
            self._stamped(
                repository, event, report.delivered_at, report.attempts, report.last_error
            )

        answered.add_done_callback(forwarded)

    def saved(
        self, repository: "IRepository", records: list[Any], newness: list[bool]
    ) -> None:
        """What a write of `repository` recorded, handed on once it committed — called by the
        repository after every write, `newness` saying which records it inserted.

        1. The events that go out, taken from the records (`_taken`); none, nothing to do.
        2. Inside a unit of work: handed on by its `after_commit`, dropped with its rollback.
        Final: outside one the write already committed, so they are handed on now — through the
           repository it is a view of, since the unit's session is over by the time they are.
        """
        events = self._taken(records, newness)
        if not events:
            return
        origin = repository._guard

        def handed() -> None:
            """Each event to its publisher, in the order it was recorded."""
            for event in events:
                self._handed(origin, event)

        if isinstance(repository, Transacts):
            try:
                repository.after_commit(handed)
                return
            except exceptions.ProgrammingError:
                pass  # outside a unit of work: the write committed on its own
        handed()

    def redeliver(
        self,
        repository: "IRepository",
        event_class: type,
        older_than: timedelta = timedelta(minutes=1),
        limit: int = 100,
        max_attempts: int | None = None,
    ) -> int:
        """Hand on again the stored events of `event_class` never delivered — the process fell
        between the commit and the hand-off, or the publisher failed — and answer how many.

            PublishOnCommit(rabbit).redeliver(repository, SalesEvent)                 from a cron
            PublishOnCommit(rabbit).redeliver(repository, SalesEvent, max_attempts=10)

        1. In a unit of work of its own, where the store has them: the rows with no
           `delivered_at`, created more than `older_than` ago, oldest first, page by page —
           claimed as they are read (`for_update`, `skip_locked`), so replicas running it at the
           same moment never hand on the same row.
        2. Passed over, without ending the walk:
           2.1 one this hand-off already sent less than `older_than` ago (`handed_at`) — its
               delivery may still be on its way, or it just failed and waits its turn;
           2.2 one tried `max_attempts` times or more — parked, counted and warned about.
        3. Each one admitted: noted as handed at that moment (`handed_at`), handed to its
           publisher and stamped, as on a commit — delivered, or one more failed attempt —
           until `limit` went out. Pages count nothing.
        Final: how many were handed on. A subscriber hears an event twice when the first
        hand-off went out and its stamp did not: one that must not repeat checks the event's id.
        """
        claims = isinstance(repository, Transacts)
        opened = repository.context() if claims else nullcontext(repository)
        now = utc_now()
        undelivered = All(
            all=[
                Condition(field="delivered_at", operator=Operator.IS_NULL, value=True),
                Condition(field="created_at", operator=Operator.LT, value=now - older_than),
            ]
        )
        handed = 0
        parked = 0
        with opened as store:
            page: Any = store.search(
                event_class,
                Criteria(
                    selection=undelivered,
                    order=Sort.parse("id"),
                    pagination=Pagination(limit=limit),
                    count=CountMode.NONE,
                ),
                for_update=claims,
                skip_locked=claims,
            )
            while True:
                for event in page.items:
                    if handed == limit:
                        break
                    if not self.publishes(event):
                        continue
                    if max_attempts is not None and event.delivery_attempts >= max_attempts:
                        parked += 1
                        continue
                    last_handed = event.delivery.get("handed_at")
                    if last_handed and datetime.fromisoformat(last_handed) > now - older_than:
                        continue
                    event.delivery = {**event.delivery, "handed_at": utc_now().isoformat()}
                    store.save(event)
                    self._handed(repository, event)
                    handed += 1
                if handed == limit or page.cursor is None:
                    break
                page = store.search(
                    event_class,
                    Criteria(
                        selection=undelivered,
                        order=Sort.parse("id"),
                        pagination=Pagination(
                            limit=limit, strategy=Cursor(token=page.cursor)
                        ),
                        count=CountMode.NONE,
                    ),
                    for_update=claims,
                    skip_locked=claims,
                )
        if parked:
            logger.warning(
                f"{parked} {event_class.__name__} never delivered after {max_attempts} attempts "
                "are passed over: fix what refuses them and lift max_attempts, or stamp them"
            )
        return handed
