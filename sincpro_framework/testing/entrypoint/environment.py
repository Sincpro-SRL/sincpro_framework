"""`TestEnvironment`: what a project's tests run against — its databases, its seeds, the rules
that must always hold, what each bounded context lets its tests see, and the record of every flow.

    # tests/environment.py — the project's, once
    environment = TestEnvironment(
        databases=[TestDatabase(database, migrations)],
        seeds=seeds,
        invariants=[every_member_covers_their_dues],
        exposures=[exposure],
    )

    environment.reset()                          every table and every store empty, no flow
                                                 recorded, nothing simulated
    environment.seed("three_members_with_dues")  ->  {"maria": "0192…"}
    environment.flow("c-1")                      what each use case of a request did
    environment.simulate(payments, "payment_gateway", "charge", Simulation(failure=TimeoutError()))
    environment.broken_invariants()              ->  {} when every rule holds

Context: the environment is this process's. `TestingProxy` publishes it to a test in another one.
The stores are every bus's, per section (`bus.store(StoreSection.DRAFTS)`) — the cache, the
idempotency records, the drafts, the interactions, the sessions, the circuits —, each one emptied
once however many buses and sections share it; what any cache or in-memory store holds in this
process; and the shared stores the project names (`stores=`), since a Redis no bus stands on cannot
be known here. An invariant is a function of the project that answers what breaks one of its rules
— empty, or `None`, when it holds. It runs as the system, after every test and on demand, so a use
case that leaves data no other use case could have left is found by whichever test ran it.
"""

import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sincpro_framework.auth import security
from sincpro_framework.context import ContextStore
from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.registry import registry
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.flows import FlowRecord, FlowStep
from sincpro_framework.testing.domain.messages import StoredEvent
from sincpro_framework.testing.domain.seeds import Seeds
from sincpro_framework.testing.domain.simulation import Simulation
from sincpro_framework.testing.entrypoint.exposure import TestExposure
from sincpro_framework.testing.infrastructure.configuration import declared_test_target
from sincpro_framework.testing.services.clean_state import CleanState
from sincpro_framework.testing.services.recording import FlowRecorder

if TYPE_CHECKING:
    from sincpro_framework.data_layer.object_storage import ObjectStorage, ObjectStore
    from sincpro_framework.testing.adapters.database import TestDatabase
    from sincpro_framework.use_bus import UseFramework

type Invariant = Callable[[], Any]
"""A rule that must always hold: answers what breaks it — empty or `None` when nothing does."""


class TestEnvironment:
    """The project's databases, seeds and invariants, and the recorder of its flows."""

    __test__ = False

    def __init__(
        self,
        databases: "Sequence[TestDatabase]" = (),
        seeds: Seeds | None = None,
        invariants: Sequence[Invariant] = (),
        recorder: FlowRecorder | None = None,
        buses: "Sequence[UseFramework] | None" = None,
        exposures: Sequence[TestExposure] = (),
        stores: Sequence[ContextStore | KeyValueStore] = (),
        files: "Sequence[ObjectStorage | ObjectStore]" = (),
    ) -> None:
        """`buses` are those whose stores a test empties, beside the ones exposed — every bus of
        the `registry` when none are named. `stores` are the shared ones no bus stands on: the
        Redis a `Cache` or an `Idempotency` of the project was built with. `files` is the object
        storage a test empties too, in memory or on this machine's disk: a bucket is refused.
        `exposures` are what each bounded context exposes to tests that drive the service from
        outside: its watched dependencies, its records, its stores, its probes."""
        warnings.warn(
            "sincpro_framework.testing.TestEnvironment is deprecated: use "
            "sincpro_framework.test_environment.TestEnvironment (python -m "
            "sincpro_framework.test_environment guide)",
            DeprecationWarning,
            stacklevel=2,
        )
        self.databases = list(databases)
        self.seeds = seeds or Seeds()
        self.invariants = list(invariants)
        self.recorder = recorder or FlowRecorder()
        self.buses = None if buses is None else list(buses)
        self.exposures = {exposure.bus.name: exposure for exposure in exposures}
        if len(self.exposures) != len(exposures):
            raise exceptions.ProgrammingError(
                "two exposures of one bus: declare all a bounded context exposes on one "
                "TestExposure"
            )
        self.clean_state = CleanState(
            self.databases, self._cleaned_buses, list(stores), files
        )

    def _cleaned_buses(self) -> "Iterable[UseFramework]":
        """The buses whose stores a test empties: those named, or every one registered, and
        those exposed."""
        named = registry.all() if self.buses is None else self.buses
        return [*named, *(exposure.bus for exposure in self.exposures.values())]

    def stores(self) -> list[ContextStore]:
        """Every store a test empties, each once."""
        return self.clean_state.stores()

    def exposure(self, bus: str) -> TestExposure:
        """What the bus named `bus` exposes; refused, naming those that expose something, for
        one that exposes nothing."""
        if bus not in self.exposures:
            raise exceptions.NotExposed(
                f"{bus} exposes nothing to its tests; these do: "
                f"{', '.join(sorted(self.exposures)) or 'none'} (TestEnvironment(exposures=…))"
            )
        return self.exposures[bus]

    def instrument(self) -> None:
        """Every watched dependency watched, no database touched. Refused without
        `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        for exposure in self.exposures.values():
            exposure.instrument(self.recorder)

    def prepare(self) -> None:
        """Every database's schema built — once, before anything runs —, the SQL run on each
        recorded on its step, and every watched dependency watched; refused unless
        `SINCPRO_TEST_TARGET` declares where the tests run, since from here on the databases are
        emptied."""
        self.instrument()
        for database in self.databases:
            database.prepare()
            self.recorder.watch(database.database.engine)

    def _stop_simulating(self) -> None:
        for exposure in self.exposures.values():
            exposure.stop_simulating()

    def reset(self) -> None:
        """Every database and every store empty, no flow recorded, nothing simulated — where a
        run starts from. Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        self._stop_simulating()
        self.recorder.clear()
        self.clean_state.empty()

    def seed(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """Run one seed with `arguments`; answers what it created."""
        return self.seeds.run(name, arguments)

    def simulate(
        self, bus: "UseFramework", dependency: str, method: str, simulation: Simulation
    ) -> None:
        """What `method` of a dependency `bus` watches does from now until the test ends.

        environment.simulate(
            payments, "payment_gateway", "charge", Simulation(failure=GatewayClosed("…"), times=1)
        )
        """
        declared_test_target()
        self.exposure(bus.name).simulate(dependency, method, simulation)

    def flow(self, correlation_id: str | None = None) -> FlowRecord:
        """One correlation's flow, or everything recorded."""
        return self.recorder.flow(correlation_id)

    def database_with(self, table: str) -> "TestDatabase":
        """The database `table` is in; refused, naming every table, when none has it."""
        for database in self.databases:
            if database.has(table):
                return database
        there_are = sorted(name for one in self.databases for name in one.contents())
        raise exceptions.ProgrammingError(
            f"no database of this environment has a table {table!r}: they have "
            f"{', '.join(there_are) or 'none'}"
        )

    def stored_files(self) -> dict[str, bytes]:
        """What its object storages hold (`files=`), by key; the key one before it holds too is
        numbered, `proofs/one.txt (1)`."""
        held: dict[str, bytes] = {}
        for number, store in enumerate(self.clean_state.files):
            for key in store.keys(""):
                if (found := store.get(key)) is not None:
                    held[key if key not in held else f"{key} ({number})"] = found.data
        return held

    def contents(self) -> dict[str, Any]:
        """Everything its databases and its files hold: rows by table, bytes by key."""
        held: dict[str, Any] = {}
        for number, database in enumerate(self.databases):
            for table, rows in database.contents().items():
                held[table if table not in held else f"{table} ({number})"] = rows
        return {**held, **{f"file {key}": data for key, data in self.stored_files().items()}}

    def stored_events(self, correlation_id: str | None = None) -> list[StoredEvent]:
        """The domain events its databases hold, in the order they were stored — of one
        correlation, or all."""
        if not self.databases:
            return []
        from sincpro_framework.testing.adapters.stored_events import events_under

        found: list[StoredEvent] = []
        for one in self.databases:
            name = one.database.engine.url.database or ""
            with one.reading() as connection:
                found += events_under(correlation_id, name, connection)
        return sorted(found, key=lambda event: event.id)

    def wait_for(
        self, use_case: str, correlation_id: str, timeout: timedelta = timedelta(seconds=5)
    ) -> FlowStep:
        """The step of `use_case` under `correlation_id`, the moment it ends; a `TimeoutError`
        naming what ran instead, after `timeout`."""
        return self.recorder.wait_for(use_case, correlation_id, timeout)

    def broken_invariants(self, leaving_out: Sequence[str] = ()) -> dict[str, Any]:
        """Each invariant that does not hold — by its name — and what breaks it.

        environment.broken_invariants()
            ->  {"every_member_covers_their_dues": {"M-1": ("2026-09", "2026-10")}}
        """
        broken: dict[str, Any] = {}
        with security.as_system("checking the invariants"):
            for invariant in self.invariants:
                if invariant.__name__ in leaving_out:
                    continue
                found = invariant()
                if found:
                    broken[invariant.__name__] = found
        return broken

    def begin_test(self) -> None:
        """A test starts: each database isolated, every store empty — whatever ran before left
        there —, nothing simulated, the flows recorded from zero. A start that fails leaves every
        database as it was. Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        self._stop_simulating()
        self.clean_state.begin()
        self.recorder.clear()
        self.recorder.start()

    def end_test(self, leaving_out: Sequence[str] = ()) -> dict[str, Any]:
        """A test ended: the invariants checked on what it left, then nothing left behind —
        no row, no stored state, nothing simulated, in every database and store even when one of
        them fails. Answers the invariants it broke."""
        self.recorder.stop()
        self.clean_state.resume_collection()
        self._stop_simulating()
        try:
            return self.broken_invariants(leaving_out)
        finally:
            self.clean_state.end()
