"""`TestEnvironment`: what a project's tests run against — its databases, its seeds, the rules
that must always hold, and the record of every flow — in the tests' process or in a server
running for a browser, a QA run or an AI agent.

    # tests/environment.py — the project's, once
    environment = TestEnvironment(
        databases=[TestDatabase(database, migrations)],
        seeds=seeds,
        invariants=[every_member_covers_their_dues],
    )

    environment.reset()                          every table and every store empty, no flow
                                                 recorded
    environment.seed("three_members_with_dues")  ->  {"maria": "0192…"}
    environment.flow("c-1")                      what each use case of a request did
    environment.broken_invariants()              ->  {} when every rule holds

`RemoteTestEnvironment(base_url)` is the same, for a server already running with the testing
routes mounted (`testing_routes`): a QA environment, the server a browser test drives.

Context: the stores are every bus's, per section (`bus.store(StoreSection.DRAFTS)`) — the cache,
the idempotency records, the drafts, the interactions, the sessions, the circuits —, each one
emptied once however many buses and sections share it; what any cache or in-memory store holds
in this process; and the shared stores the project names (`stores=`), since a Redis no bus
stands on cannot be known here. An invariant is a function of the project that answers what
breaks one of its rules — empty, or `None`, when it holds. It runs as the system, after every test and on demand, so a
use case that leaves data no other use case could have left is found by whichever test ran it.
"""

import gc
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

from sincpro_framework.auth import security
from sincpro_framework.context import ContextStore, StoreSection
from sincpro_framework.context.entrypoint.resolution import process_store
from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.registry import registry
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.testing import exceptions
from sincpro_framework.testing.domain import (
    FlowCall,
    FlowLog,
    FlowRecord,
    FlowStatement,
    FlowStep,
    StepOutcome,
)
from sincpro_framework.testing.exposure import TestExposure, json_values
from sincpro_framework.testing.recorder import FlowRecorder
from sincpro_framework.testing.seeds import Seeds
from sincpro_framework.testing.stores import TestStore, empty_process_memory
from sincpro_framework.testing.target import TEST_TOKEN_HEADER, declared_test_target

if TYPE_CHECKING:
    # Only its type: SQLAlchemy is an extra, imported by the project that builds one.
    from sincpro_framework import UseFramework
    from sincpro_framework.testing.database import TestDatabase

type Invariant = Callable[[], Any]
"""A rule that must always hold: answers what breaks it — empty or `None` when nothing does."""


def _every_one(cleanups: Iterable[Callable[[], Any]]) -> None:
    """Run every one, whichever fails: a database that is down leaves no other dirty. The error
    is raised after the last — all of them, as a group, when there are several."""
    errors: list[Exception] = []
    for cleanup in cleanups:
        try:
            cleanup()
        except Exception as error:
            errors.append(error)
    if len(errors) == 1:
        raise errors[0]
    if errors:
        raise ExceptionGroup("several databases or stores were not cleaned", errors)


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
    ) -> None:
        """`buses` are those whose stores a test empties, beside the ones exposed — every bus of
        the `registry` when none are named. `stores` are the shared ones no bus stands on: the
        Redis a `Cache` or an `Idempotency` of the project was built with. `exposures` are what
        each bounded context exposes to tests that drive the service from outside: its watched
        dependencies, its records, its stores, its probes."""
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
        self.own_stores = list(stores)
        self._cannot_be_listed: set[int] = set()
        self._collection_paused = False

    def bus(self, name: str) -> "UseFramework":
        """The bus named `name` — among those named here or exposed, else in the
        `registry`."""
        for bus in (*(self.buses or ()), *(one.bus for one in self.exposures.values())):
            if bus.name == name:
                return bus
        return registry.get(name)

    def stores(self) -> list[ContextStore]:
        """Every store of the process and of the buses, per section, each once however many
        buses and sections share it."""
        named = registry.all() if self.buses is None else self.buses
        buses = [*named, *(exposure.bus for exposure in self.exposures.values())]
        found: list[ContextStore] = []
        for section in (None, *StoreSection):
            for store in (*(bus.store(section) for bus in buses), process_store(section)):
                if not any(store is known for known in found):
                    found.append(store)
        return found

    def exposure(self, bus: str) -> TestExposure:
        """What the bus named `bus` exposes; refused, naming those that expose something, for
        one that exposes nothing."""
        if bus not in self.exposures:
            raise exceptions.NotExposed(
                f"{bus} exposes nothing to its tests; these do: "
                f"{', '.join(sorted(self.exposures)) or 'none'} (TestEnvironment(exposures=…))"
            )
        return self.exposures[bus]

    def exposed_store(self, bus: str, section: StoreSection) -> dict[str, Any]:
        """What the store `section` of `bus` holds, by key — when `bus` exposes it."""
        exposure = self.exposure(bus)
        if section not in exposure.sections:
            raise exceptions.NotExposed(
                f"{bus} does not expose its {section.value} store; it exposes "
                f"{', '.join(one.value for one in exposure.sections) or 'none'} "
                "(TestExposure.stores)"
            )
        return TestStore(exposure.bus.store(section)).contents()

    def probe(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """What the probe `name` of any exposure answers for `arguments`, as JSON values."""
        for exposure in self.exposures.values():
            if name in exposure.probes:
                return json_values(exposure.probes[name](**dict(arguments or {})))
        known = sorted(name for one in self.exposures.values() for name in one.probes)
        raise exceptions.NotExposed(
            f"no probe {name!r} is exposed; these are: {', '.join(known) or 'none'}"
        )

    def _empty_store(self, store: ContextStore | KeyValueStore) -> None:
        """One store empty. One whose engine cannot list its keys is left as it is, and named in
        the log once: a project on Memcached still has its tests."""
        try:
            TestStore(store).empty()
        except exceptions.ProgrammingError as error:
            if id(store) not in self._cannot_be_listed:
                self._cannot_be_listed.add(id(store))
                logger.warning(f"a store is not emptied between tests: {error}")

    def _emptying_stores(self) -> list[Callable[[], Any]]:
        """What empties the memory of this process, every store of the buses and the project's
        own shared ones, each on its own."""
        return [
            empty_process_memory,
            *(partial(self._empty_store, one) for one in (*self.stores(), *self.own_stores)),
        ]

    def prepare(self) -> None:
        """Every database's schema built — once, before anything runs — and the SQL run on
        each recorded on its step; refused unless `SINCPRO_TEST_TARGET` declares where the
        tests run, since from here on the databases are emptied."""
        declared_test_target()
        probes = [name for one in self.exposures.values() for name in one.probes]
        if repeated := sorted({name for name in probes if probes.count(name) > 1}):
            raise exceptions.ProgrammingError(
                f"two probes of one name: {', '.join(repeated)} — a test asks for a probe by "
                "its name alone"
            )
        for database in self.databases:
            database.prepare()
            self.recorder.watch(database.database.engine)
        for exposure in self.exposures.values():
            exposure.instrument(self.recorder)

    def reset(self) -> None:
        """Every database and every store empty and no flow recorded — where a run starts
        from. Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        self.recorder.clear()
        _every_one([*(one.empty for one in self.databases), *self._emptying_stores()])

    def seed(self, name: str) -> dict[str, Any]:
        """Run one seed; answers what it created."""
        return self.seeds.run(name)

    def flow(self, correlation_id: str | None = None) -> FlowRecord:
        """One correlation's flow, or everything recorded."""
        return self.recorder.flow(correlation_id)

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

    def _pause_collection(self) -> None:
        """Python's cyclic garbage collector off until the test ends. SQLAlchemy holds a record
        weakly and reads it again once it is collected; when that happens depends on how much
        the process allocated before, so the same test would run other SQL from one run to the
        next."""
        if gc.isenabled():
            gc.disable()
            self._collection_paused = True

    def _resume_collection(self) -> None:
        """The collector as the test found it: on, unless the project had it off."""
        if self._collection_paused:
            self._collection_paused = False
            gc.enable()

    def begin_test(self) -> None:
        """A test starts: each database isolated, every store empty — whatever ran before left
        there —, the flows recorded from zero. A start that fails leaves every database as it was.
        Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        begun: "list[TestDatabase]" = []
        try:
            for database in self.databases:
                database.begin_test()
                begun.append(database)
            _every_one(self._emptying_stores())
        except Exception as error:
            try:
                _every_one(one.end_test for one in begun)
            except Exception as unwinding:
                error.add_note(f"and a database was not left as it was: {unwinding!r}")
            raise
        self.recorder.clear()
        self._pause_collection()
        self.recorder.start()

    def end_test(self, leaving_out: Sequence[str] = ()) -> dict[str, Any]:
        """A test ended: the invariants checked on what it left, then nothing left behind —
        no row, no stored state, in every database and store even when one of them fails. Answers
        the invariants it broke."""
        self.recorder.stop()
        self._resume_collection()
        try:
            return self.broken_invariants(leaving_out)
        finally:
            _every_one([*(one.end_test for one in self.databases), *self._emptying_stores()])


def _moment(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def flow_from_json(written: Mapping[str, Any]) -> FlowRecord:
    """A flow as `FlowRecord.as_json` wrote it, read back — what a running server answered."""
    steps = []
    for one in written.get("steps", []):
        started_at = _moment(one["started_at"])
        milliseconds = one.get("milliseconds")
        step = FlowStep(
            use_case=one["use_case"],
            bus=one["bus"],
            level=one["level"],
            execution_id=one["execution_id"],
            causation_id=one.get("causation_id"),
            correlation_id=one["correlation_id"],
            command=one.get("command") or {},
            context=one.get("context") or {},
            started_at=started_at or datetime.min,
            outcome=StepOutcome(one["outcome"]),
            response=one.get("response"),
            failure_kind=one.get("failure_kind", ""),
            failure=one.get("failure", ""),
            cache=[tuple(pair) for pair in one.get("cache", [])],
            idempotency=[tuple(pair) for pair in one.get("idempotency", [])],
            measured=[
                (measure["instrument"], measure["labels"], measure["value"])
                for measure in one.get("measured", [])
            ],
            units={
                measure["instrument"]: measure.get("unit", "")
                for measure in one.get("measured", [])
            },
            statements=[
                FlowStatement(
                    sql=statement["sql"],
                    rows=statement["rows"],
                    milliseconds=statement["milliseconds"],
                    failure=statement.get("failure", ""),
                )
                for statement in one.get("statements", [])
            ],
            logs=[
                FlowLog(
                    level=line["level"], event=line["event"], fields=line.get("fields") or {}
                )
                for line in one.get("logs", [])
            ],
            calls=[
                FlowCall(
                    dependency=call["dependency"],
                    method=call["method"],
                    arguments=call.get("arguments") or {},
                    answer=call.get("answer"),
                    failure=call.get("failure", ""),
                )
                for call in one.get("calls", [])
            ],
        )
        if started_at is not None and milliseconds is not None:
            step.finished_at = started_at + timedelta(milliseconds=milliseconds)
        steps.append(step)
    return FlowRecord(steps)


class RemoteTestEnvironment:
    """A server already running with the testing routes mounted, reached over HTTP.

        qa = RemoteTestEnvironment("https://qa.cauor.bo")
        qa.reset()
        created = qa.seed("three_members_with_dues")
        response = httpx.post(f"{qa.base_url}/api/payments", json=..., headers={
            "x-correlation-id": "regression-pay-1"})
        assert qa.flow("regression-pay-1").denied == []
        assert qa.broken_invariants() == {}

    Context: a request that sends `x-correlation-id` runs under it — the framework's own
    propagation — so the caller names the flow it reads back.
    """

    __test__ = False

    def __init__(
        self,
        base_url: str,
        prefix: str = "/testing",
        headers: Mapping[str, str] | None = None,
        http: Any = None,
        token: str = "",
    ) -> None:
        """`token` is the server's `SINCPRO_TEST_TOKEN`, which one on `qa` or `staging` asks for.
        `http` is the client the routes are reached through — an `httpx.Client`, or a
        Starlette `TestClient` of the app in this process; none, and one is opened at
        `base_url`."""
        self.base_url = base_url.rstrip("/")
        self.prefix = prefix
        self._presented = {TEST_TOKEN_HEADER: token} if token else None
        self._opened_its_client = http is None
        if http is None:
            try:
                import httpx  # pyright: ignore[reportMissingImports]
            except ImportError as error:
                raise ImportError(
                    "a remote test environment needs httpx: pip install httpx"
                ) from error
            http = httpx.Client(
                base_url=self.base_url, headers=dict(headers or {}), timeout=60
            )
        self._http = http

    def _answered(self, method: str, path: str, body: Any = None) -> Any:
        """What the route answers; an error status raises `httpx.HTTPStatusError`, with what the
        server said of it as its note."""
        response = self._http.request(
            method, f"{self.prefix}{path}", json=body, headers=self._presented
        )
        try:
            response.raise_for_status()
        except Exception as error:
            error.add_note(response.text)
            raise
        return response.json() if response.content else None

    def close(self) -> None:
        """Close the client it opened — never one it was handed."""
        if self._opened_its_client:
            self._http.close()

    def reset(self) -> None:
        """Every database of the server empty, no flow recorded."""
        self._answered("POST", "/reset")

    def seed(self, name: str) -> dict[str, Any]:
        """Run one of the server's seeds; answers what it created."""
        return self._answered("POST", f"/seeds/{name}")

    def flow(self, correlation_id: str) -> FlowRecord:
        """What the server's use cases did under `correlation_id`."""
        return flow_from_json(self._answered("GET", f"/flows/{correlation_id}"))

    def store(self, bus: str, section: StoreSection) -> dict[str, Any]:
        """What the server's bus `bus` holds in its store for `section`, by key — a store it
        exposes."""
        return self._answered("GET", f"/stores/{bus}/{section}")

    def exposure(self) -> dict[str, Any]:
        """What each bounded context of the server exposes to its tests, by bus."""
        return self._answered("GET", "/exposure")

    def record(self, bus: str, entity: str, identity: str) -> Any:
        """The record as the server's repository reads it, as JSON values — `None` when there
        is none."""
        return self._answered("GET", f"/records/{bus}/{entity}/{identity}")

    def probe(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """What the server's probe `name` answers for `arguments`."""
        return self._answered("POST", f"/probes/{name}", dict(arguments or {}))

    def broken_invariants(self) -> dict[str, Any]:
        """The server's invariants that do not hold, and what breaks each."""
        return self._answered("GET", "/invariants")["broken"]
