"""The least a repository answers, and the two ways to put something around it.

    class IRepository(ReadsAggregates, WritesAggregates):    the baseline every store honours
        get · search · count · browse · fetch_all · stream · first · one · get_by
        exists · pluck · save · remove · archive
        capabilities                                what its engine honours (row locks…)

        after_read · before_save · after_save       the hooks, empty, for a subclass
        before_remove · after_remove

    MemoryRepository(Repository, Analyzes, WritesInBulk)
    orm.Repository(IRepository, Analyzes, WritesInBulk, Transacts)

**The baseline, and capabilities on top.** What every store answers with the same meaning is
here; what only some stores can — folding numbers, writing past the aggregate, a transaction —
is a capability a store adds (`capabilities.py`). A use case types the store it runs on; a
component shared across stores asks for exactly the capabilities it calls.

**An abstract class rather than a protocol.** It was a `Protocol` and nothing was written
against it structurally: the two implementations inherit it, and the double a test uses is
`MemoryRepository`, not a hand-rolled stand-in. What the protocol could not give is what an
implementation now gets: `@abstractmethod` refuses a store that forgot a method, and the type
checker compares signatures — `isinstance` against a `@runtime_checkable` protocol compares
*names only*, so five methods taking the wrong arguments passed it.

**Two ways to put something around a read or a write, for two different kinds of thing.**

A *mixin* overrides the store's own hooks when the behaviour belongs to the store itself and
ships with it — `ChangeTrackingRepositoryMixin` is the framework's own. A *`Hook`* class, in the
bounded context's `Hooks`, is given when the behaviour belongs to this deployment and to one
aggregate: an invariant, a derived field, a policy. The two never travel through each other, so a
mixin that forgets `super()` cannot switch a project's hooks off.

**A hook runs inside the write, inside the transaction.** It validates, computes or refuses, and
it has what a Feature of its bus has — other repositories, the bus, the request. One thing is
refused: a write back through the repository that fired it, directly or through a Command,
because the alternative is a loop nobody sees until production.
"""

from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any, NoReturn

from sincpro_framework.common.scoping import ScopedValue
from sincpro_framework.context import context_executions
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.editing.editing import recompute_whole
from sincpro_framework.ddd.editing.preview import is_read_only
from sincpro_framework.ddd.entity import ArchivableMixin
from sincpro_framework.ddd.entity.entity_collection import (
    identity_of,
    model_and_collection,
)
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.repositories.capabilities import (
    ReadsAggregates,
    StoreCapabilities,
    WritesAggregates,
)
from sincpro_framework.ddd.repositories.hooks import Hook, HookChain, Hooks
from sincpro_framework.ddd.repositories.publication import Publishes, PublishOnCommit


def records_of(given: Any) -> list[Any]:
    """What a write was handed, always as a list: one aggregate, or several.

        in  invoice                    →  out  [invoice]
        in  [a, b]  ·  a page  ·  ()   →  out  [a, b]  ·  [its records]  ·  []

    One `save` and one `remove` take either, so a caller never picks a method by how many it
    holds. An `Entity` is not iterable and a collection is, which is the whole test — nothing
    inspects types beyond that.
    """
    if isinstance(given, Iterable) and not isinstance(given, (str, bytes)):
        return list(given)
    return [given]


_running: ContextVar[frozenset[int]] = ContextVar("sincpro_hooks_running")
"""Which repositories are inside a hook **right now, on this thread or task**.

A plain attribute cannot say this. A repository is built once per bounded context and shared,
so two threads writing through it would each see the other's window and refuse a write neither
of them made — and a pair of windows closed out of order would leave the flag raised for good,
with every later write refused and no way back. A `ContextVar` is per thread and per async
task, and `reset(token)` restores exactly what this block found.
"""


def refuse_wiring_as_a_record(records: "tuple[Any, ...]") -> None:
    """Refuses wiring that was handed in where aggregates go.

    A store whose first arguments are the records it is seeded with will happily take a `Hooks`
    collection as one of them — and then it holds zero rules, fires nothing, and says nothing.
    A suite written that way passes without ever running the rules it was written to prove,
    which is worse than any error.

    Named for what to write instead, because the two stores do not agree on the position:
    `Repository(database, billing_hooks)` on the engine, `hooks=` here.
    """
    wrong = [
        one
        for one in records
        if isinstance(one, (Hooks, Hook))
        # a `Hook` class itself: the class passed, not the collection it is registered in
        or (isinstance(one, type) and issubclass(one, Hook))
    ]
    if wrong:
        named = wrong[0].__name__ if isinstance(wrong[0], type) else type(wrong[0]).__name__
        raise exceptions.ProgrammingError(
            f"{named} was passed where aggregates go, so it would be stored as a record and "
            "never run — write it as `hooks=` instead"
        )


def refuse_writing_in_preview(call: str) -> None:
    """Refuses a write inside `read_only()`, naming it.

    in      "save", inside a preview    →   ProgrammingError: save inside a preview
    in      "save", outside             →   nothing

    A preview answers what a record would become; a write there would store a record, take a
    number or hold a lock that nobody asked for — silently, behind a form. Refused loudly.
    """
    if is_read_only():
        raise exceptions.ProgrammingError(
            f"{call} inside a preview: a preview stores nothing — the Command that saves does"
        )


def refuse_locking(for_update: bool, skip_locked: bool, nowait: bool, in_unit: bool) -> None:
    """Refuses a row lock nobody could hold as it was asked — the same way on every store: a double
    that quietly allowed one would let a Feature pass every test and lose the race in production.

        skip_locked or nowait without for_update     they say how to take a lock, and none is asked
        inside a preview                             it would hold a row nobody asked for
        `in_unit` false: no unit of work in play     released before the caller can act on it
        skip_locked and nowait                       one passes over a held row, one fails on it
    """
    if not for_update:
        if skip_locked or nowait:
            raise exceptions.ProgrammingError(
                "skip_locked and nowait say how to take a row lock; ask for one with "
                "for_update=True"
            )
        return
    refuse_writing_in_preview("a read that locks rows")
    if not in_unit:
        raise exceptions.ProgrammingError(
            "for_update needs a unit of work: the lock is held until the block of context() "
            "commits, and outside one the row is released before the caller can act on it"
        )
    if skip_locked and nowait:
        raise exceptions.ProgrammingError(
            "skip_locked passes over a held row and nowait fails on it; ask for one"
        )


def refuse_unarchivable(records: list[Any]) -> None:
    """Refuses anything that cannot say it was archived, before a single one is touched.

    Checked for the whole batch first so a mixed list is refused whole rather than half
    archived — `archive` either applies to all of them or to none.
    """
    wrong = {type(one).__name__ for one in records if not isinstance(one, ArchivableMixin)}
    if wrong:
        raise exceptions.ProgrammingError(
            f"{', '.join(sorted(wrong))} cannot be archived: it does not inherit "
            "ArchivableMixin, so there is nowhere to stamp when it left — `remove` deletes it"
        )


def refuse_never_stored(record: Any) -> NoReturn:
    """The removal of a record this store never had is refused: there is no row to delete."""
    raise exceptions.ProgrammingError(
        f"{type(record).__name__} {identity_of(record)} was never stored here, so there is "
        "nothing to remove; a record is read, then removed"
    )


class IRepository(ReadsAggregates, WritesAggregates):
    """What every store answers, whatever is underneath: the baseline of reading and writing,
    and the hooks around both."""

    @property
    def capabilities(self) -> StoreCapabilities:
        """What this store's engine honours beyond the baseline — nothing, unless the store
        says so."""
        return StoreCapabilities()

    @property
    def hooks(self) -> Hooks | None:
        """The bounded context's hook collection this store runs — `None` when it runs none. A
        unit of work or a narrowing answers the one of the repository it came from."""
        return self._chain.hooks

    @property
    def publishes_on_commit(self) -> PublishOnCommit | None:
        """What this store hands to a publisher once a write commits — `None` when it hands
        nothing on."""
        return self._publication

    def __init__(
        self,
        hooks: Hooks | None = None,
        guard: "IRepository | None" = None,
        publish_on_commit: PublishOnCommit | Publishes | None = None,
    ) -> None:
        """`hooks` is the bounded context's collection; `guard` is the repository this one is a
        view of — a unit of work, a narrowing — which runs the chain of the one it came from
        and counts as it when a hook writes, and publishes on commit as it does.
        `publish_on_commit` hands what a write recorded to a publisher once it committed: a
        publisher for every deliverable event, a `PublishOnCommit` to narrow or route them."""
        self._guard: "IRepository" = guard if guard is not None else self
        self._chain: HookChain = guard._chain if guard is not None else HookChain(hooks)
        self._publication: PublishOnCommit | None = None
        if guard is not None:
            self._publication = guard._publication
        elif isinstance(publish_on_commit, PublishOnCommit):
            self._publication = publish_on_commit
        elif publish_on_commit is not None:
            self._publication = PublishOnCommit(publish_on_commit)

    def _keeps(self, kind: type) -> bool:
        """Whether this store holds records of `kind` — every kind here; an engine that stores an
        event only when its class has a table says otherwise."""
        return True

    def _running_hooks(self) -> ScopedValue[frozenset[int]]:
        """The window a hook runs in for this store, so a write from inside one is refused rather
        than quietly recursing. Re-entrant by design: a hook that reads is fine, and reading fires
        `after_read`, which is another window inside this one.

        Marked by the repository's guard, not by the repository — so a unit of work or a narrowing
        of it is the same store inside the window."""
        return ScopedValue(_running, _running.get(frozenset()) | {id(self._guard)})

    def after_read(self, record: Any) -> Any:
        """Every aggregate this store hands back, before the caller sees it. Answer a record
        to put in its place, or nothing to leave it alone. Empty here on purpose."""
        return record

    def _read(self, record: Any) -> Any:
        """The chain's `after_read`, then the store's own hook — which closes the moment, so
        what it records is the record as everything else left it."""
        if record is None:
            return None
        with self._running_hooks():
            record = self._chain.read(record)
            answered = self.after_read(record)
            record = record if answered is None else answered
        return record

    def _fire(self, moment: str, record: Any) -> None:
        """The chain's hooks for this aggregate, and then the store's own hook.

        **The store's hook is last on purpose.** It is where the framework's own bookkeeping
        lives — change tracking takes the diff and moves the baseline there — so it has to see
        the aggregate as the project's hooks left it. Run first, a field a hook computes lands
        on the far side of the baseline: missed this time, and reported next time with a value
        the aggregate no longer holds. An audit that records a fact that never happened is
        worse than one that records nothing.
        """
        with self._running_hooks():
            self._chain.fire(moment, record)
            getattr(self, moment)(record)

    def after_search(self, collection: Any) -> Any:
        """Each page a reading answered, once. Answer a collection to put in its place, or
        nothing to leave it alone. Empty here on purpose.

        **Once for the page, not once per row** — that is `after_read`, which still fires for
        every aggregate in it. A rule about the set rather than about an aggregate belongs here:
        counting what a reading cost, or refusing a page that came back too wide.
        """
        return collection

    def _searched(self, target: type, collection: Any) -> Any:
        """`after_search`, once for the page — the chain's hooks for this aggregate, then the
        store's own hook, the same order everything else runs in."""
        if collection is None:
            return None
        model, _holder = model_and_collection(target)
        with self._running_hooks():
            if isinstance(model, type):
                collection = self._chain.searched(model, collection)
            answered = self.after_search(collection)
            collection = collection if answered is None else answered
        return collection

    def _before_writes(self, records: list[Any]) -> list[bool]:
        """Every before-moment for a batch, and what it worked out about each record.

        **What it worked out has to be carried, not asked again.** In `before_save` an aggregate
        that was never stored says `version == 0`; by `after_save` the write has raised it, so
        asking there would call every create an update and `after_create` would never fire at
        all — which looks exactly like a framework bug and is not one.

        A new event saved inside an execution is caused by it and joins its flow, unless it already
        says otherwise — the same as one recorded or published.

        An aggregate that declares `derivations` computes them first — the records inside it
        before it (`recompute_whole`) — so the hooks see, and the store persists, what a
        preview of the same values showed. A derivation that reads a relation nobody loaded is
        skipped: a save that worked without derivations still works.
        """
        newness = [bool(getattr(one, "is_new", False)) for one in records]
        for one, is_new in zip(records, newness):
            if is_new and isinstance(one, DomainEvent):
                for key, value in context_executions.chain_for(one).items():
                    setattr(one, key, value)
            recompute_whole(one)
            self._fire("before_save", one)
            self._fire("before_create" if is_new else "before_update", one)
        return newness

    def _after_writes(self, records: list[Any], newness: list[bool]) -> None:
        """Every after-moment for a batch, told new from stored by what `_before_writes`
        worked out — never asked again, since the write has raised the version by now — and
        what the batch recorded handed to the publication, when the store publishes on commit.
        """
        for one, is_new in zip(records, newness):
            self._fire("after_save", one)
            self._fire("after_create" if is_new else "after_update", one)
        if self._publication is not None:
            self._publication.saved(self, records, newness)

    def _before_archive(self, record: Any) -> None:
        """`before_archive`, the chain's hooks then the store's own."""
        self._fire("before_archive", record)

    def _after_archive(self, record: Any) -> None:
        """`after_archive`, the chain's hooks then the store's own."""
        self._fire("after_archive", record)

    def _before_remove(self, record: Any) -> None:
        """`before_remove`, the chain's hooks then the store's own."""
        self._fire("before_remove", record)

    def _after_remove(self, record: Any) -> None:
        """`after_remove`, the chain's hooks then the store's own."""
        self._fire("after_remove", record)

    def _refuse_reentrant_write(self) -> None:
        """A write from inside a hook would fire the hooks again, and the loop is silent until
        it is a production incident. A rule validates, computes or refuses; it does not write.

        **Counted against the store, not the object.** `context()` and `narrowed()` hand back a
        different `Repository` over the same data, and writing through one of those from inside
        a hook is the same recursion by a longer route — so they share one guard.
        """
        if id(self._guard) in _running.get(frozenset()):
            raise exceptions.ProgrammingError(
                "a repository hook wrote through the same repository; a rule validates, "
                "computes or refuses, it does not write — what needs several aggregates is a "
                "Feature"
            )

    def before_save(self, record: Any) -> None:
        """Each aggregate about to be written. Raise to refuse the write."""

    def record_changes(self, record: Any) -> Any:
        """Writes down what changed about this aggregate **now**, and hands the event back.

            event = repository.record_changes(invoice)
            if event is not None:
                events.save(event)                 # an event store
                publisher.publish(event)           # or a queue

        The explicit mode. The automatic one is simply this happening on its own as part of the
        write, and **what comes back is the same event `pull_events()` would hand over, not a
        second one** — publish one or the other, never both.

        `None` when nothing differs, and when the aggregate has never been stored: a first save
        is a Created fact, written by hand, not this.

        **On the store and not on the aggregate**, because the diff is the store's answer. One
        that has an engine asks it; one that does not compares against what it handed out. An
        aggregate cannot tell which of those it came from.
        """
        return record.record_changes() if hasattr(record, "record_changes") else None

    def before_create(self, record: Any) -> None:
        """…and this one had never been stored. Fired after `before_save`, never instead."""

    def after_create(self, record: Any) -> None:
        """…and it had never been stored. What the write decided, carried — the aggregate's own
        version has already been raised by the time this runs."""

    def before_update(self, record: Any) -> None:
        """…and this one had been stored before."""

    def after_update(self, record: Any) -> None:
        """…and it had been stored before."""

    def before_archive(self, record: Any) -> None:
        """Each aggregate about to be put away. An archive is a save, so `before_save` fires
        for it too; this is the one that fires only for archiving."""

    def after_archive(self, record: Any) -> None:
        """Each aggregate put away."""

    def after_save(self, record: Any) -> None:
        """Each aggregate just written.

        **Not «after the commit».** Inside `context()` a save flushes and the block commits
        later, so what runs here can still be undone. Publishing from here announces a fact a
        rollback then takes back.
        """

    def before_remove(self, record: Any) -> None:
        """Each aggregate about to be removed. Raise to refuse it."""

    def after_remove(self, record: Any) -> None:
        """Each aggregate just removed. The same caveat `after_save` carries applies."""
