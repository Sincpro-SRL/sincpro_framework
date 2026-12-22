"""`TestSystem`: the services of a system under test and the infrastructure they share, reached
from a test's own process — the services through their testing proxies, the databases and the
stores straight. Started by the test run, or already running and named by the environment; refused
against production.

    system = TestSystem.start({                         each a process, on free ports; `close` ends them
        "billing": ServiceProcess("tests.services.billing", {…}, database="sqlite:///{folder}/b.sqlite3"),
        "members": ServiceProcess("tests.services.members", {"BILLING_ADDRESS": "{billing}", …}),
    })
    system.http("members").post("/members", json={…})   the application itself, as its users do
    system.flow()                                       what that caused, across every service
    system.services["billing"].call("seeds.an_account", member_name="Ana")
    system.rows("billing", "account")                   what a table holds

    SINCPRO_TEST_TARGET=qa
    SINCPRO_TEST_SERVICE__PAYMENTS=http://payments.qa:9900         its testing proxy
    SINCPRO_TEST_SERVICE__MEMBERS=http://members.qa:9900
    SINCPRO_TEST_DATABASE__PAYMENTS=postgresql+psycopg://…/payments
    SINCPRO_TEST_STORE__VALKEY=redis://valkey.qa:6379/0
    SINCPRO_TEST_TOKEN=…                                            what those proxies ask for
    SINCPRO_TEST_RUN=…                                              the run, shared by its processes

    system = TestSystem.from_environment()              the same tests, on the system of QA
    system.hold("nightly regression")                   no other run on these services meanwhile
    system.reset()                                      every service, database and store empty
    payments = system.services["payments"].client(PaymentsTestingClient)       generated, typed
    payments.seeds.three_members_with_dues()
    …the test calls the services through their clients, sending x-correlation-id…
    system.services["payments"].wait_for("CommandConfirm", correlation_id)
    system.flow(correlation_id)                         every service's steps, one flow
    system.stored_events(correlation_id)                what every database stored under it
    system.stores["valkey"].contents()                  what Valkey holds
    system.databases["payments"].engine                 SQLAlchemy, for any query
    system.broken_invariants()                          {"payments": {…}} per service that broke one
    system.listeners["events"].wait_for("payments.PaymentApproved", correlation_id)

Context: nothing here is a connector of its own. A service is a `RemoteTestEnvironment`, a
database the framework's `Database`, a store a `TestStore` of a `KeyValueContexts` on the framework's
`RedisKeyValue` — what the services themselves run on, built from the same URLs —, so a test reads
exactly what the services wrote. A flow crosses services by its `correlation_id`, which the
framework hands on with every call and every message; each service records its own steps, and
the system orders them by when they started. A step called from another service names that
service's step as its `causation_id`, so who caused what holds across clocks that drift.
"""

import os
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sincpro_framework.context import ContextStore, KeyValueContexts
from sincpro_framework.data_layer.store import RedisKeyValue
from sincpro_framework.service_client import OperationFailed
from sincpro_framework.testing.adapters.broker_listener import BrokerListener
from sincpro_framework.testing.adapters.remote_environment import (
    ANSWERS_WITHIN,
    RemoteTestEnvironment,
)
from sincpro_framework.testing.adapters.service_process import (
    RunningProcesses,
    ServiceProcess,
)
from sincpro_framework.testing.adapters.stores import TestStore
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.flows import FlowRecord
from sincpro_framework.testing.domain.messages import StoredEvent
from sincpro_framework.testing.domain.targets import TestTarget
from sincpro_framework.testing.infrastructure.configuration import (
    TEST_RUN_VARIABLE,
    TEST_TARGET_VARIABLE,
    TEST_TOKEN_VARIABLE,
    declared_test_run,
    declared_test_target,
)

if TYPE_CHECKING:
    # Only its type: SQLAlchemy is an extra, imported when a database is named.
    from sincpro_framework.data_layer.orm import Database

type SystemInvariant = Callable[["TestSystem"], Any]
"""A rule that holds across services: answers what breaks it, empty or `None` when nothing does."""
CORRELATION_HEADER = "x-correlation-id"
"""What names a flow at the door of a service; from there on the framework carries it."""
ADDRESS_VARIABLES = "SINCPRO_TEST_ADDRESS__"
SERVICE_VARIABLES = "SINCPRO_TEST_SERVICE__"
DATABASE_VARIABLES = "SINCPRO_TEST_DATABASE__"
STORE_VARIABLES = "SINCPRO_TEST_STORE__"
OF_A_SYSTEM = (ADDRESS_VARIABLES, SERVICE_VARIABLES, DATABASE_VARIABLES, STORE_VARIABLES)
"""Every variable that names a part of a system."""
STORE_SCHEMES = ("redis://", "rediss://", "unix://")


def _named(environment: Mapping[str, str], prefix: str) -> dict[str, str]:
    """Every variable under `prefix`, by the name after it in lower case:
    `SINCPRO_TEST_STORE__VALKEY=redis://…` -> `{"valkey": "redis://…"}`."""
    return {
        name.removeprefix(prefix).lower(): value
        for name, value in environment.items()
        if name.startswith(prefix) and value
    }


def _store_at(name: str, url: str) -> RedisKeyValue:
    """The store at `url` as the services read it: Redis or Valkey."""
    if not url.startswith(STORE_SCHEMES):
        raise exceptions.ProgrammingError(
            f"{STORE_VARIABLES}{name.upper()}={url}: a store is reached as Redis or Valkey "
            f"({', '.join(STORE_SCHEMES)}); another engine is named in code, "
            "TestSystem(stores={…})"
        )
    return RedisKeyValue.from_url(url)


class TestSystem:
    """A system's services, databases and stores, for a test running outside every one of
    them."""

    __test__ = False

    def __init__(
        self,
        target: TestTarget,
        services: Mapping[str, RemoteTestEnvironment] | None = None,
        databases: "Mapping[str, Database] | None" = None,
        stores: Mapping[str, ContextStore] | None = None,
        listeners: Mapping[str, BrokerListener] | None = None,
        invariants: "Sequence[SystemInvariant]" = (),
    ) -> None:
        """Each by the name the tests read it under. `target` is where they run — what
        `declared_test_target()` answers; a `TestSystem` is never built for production.
        Each store is read as a `TestStore`. A listener needs channels, so it is added in code,
        never read from the environment. `invariants` are the rules that hold across services,
        each asked with this system: it answers what breaks it, empty when nothing does.
        """
        self.invariants = list(invariants)
        self.target = target
        self.services = dict(services or {})
        self.databases = dict(databases or {})
        self.stores = {name: TestStore(store) for name, store in (stores or {}).items()}
        self.listeners = dict(listeners or {})
        self.addresses: dict[str, str] = {}
        """Where each application answers its users — not its testing proxy."""
        self.correlation_id = uuid4().hex
        """What the calls of the test in play carry: a new one after each `reset`."""
        self.created: dict[str, Any] = {}
        """What the seeds of the test's `seed` marker created, by name."""
        self._callers: list[Any] = []
        self.declared: dict[str, str] = {}
        """The variables `from_environment` finds a system started here by, for another process:
        a Playwright run, a script."""
        self._processes: RunningProcesses | None = None
        self._closing: list[Callable[[], Any]] = []
        self._held: list[RemoteTestEnvironment] = []
        self._token = ""
        """What the services' testing doors ask for."""

    def release(self) -> None:
        """Let other runs in, on every service even when one does not answer: that one is still
        held, for another `release`, and its error is raised after the last."""
        errors: list[Exception] = []
        for service in list(self._held):
            try:
                service.release()
                self._held.remove(service)
            except Exception as error:
                errors.append(error)
        if errors:
            raise errors[0]

    def http(self, name: str) -> Any:
        """An `httpx.Client` at the application `name`, for the test in play: what it calls
        carries `correlation_id`, so `flow()` is everything the test did. A call that names its
        own `x-correlation-id` is a flow apart.

            answer = system.http("members").post("/members", json={"name": "Ana"})
        """
        import httpx  # pyright: ignore[reportMissingImports]

        if name not in self.addresses:
            raise exceptions.ProgrammingError(
                f"{name} has no address in this system: it knows "
                f"{', '.join(sorted(self.addresses)) or 'none'} ({ADDRESS_VARIABLES}<NAME>)"
            )
        caller = httpx.Client(
            base_url=self.addresses[name],
            headers={CORRELATION_HEADER: self.correlation_id},
            timeout=ANSWERS_WITHIN,
        )
        self._callers.append(caller)
        return caller

    def _begin_a_flow(self) -> None:
        """The next calls are of another flow; the clients of the last one closed."""
        for caller in self._callers:
            caller.close()
        self._callers = []
        self.created = {}
        self.correlation_id = uuid4().hex

    def close(self) -> None:
        """Let other runs in, and close the connections `from_environment` opened; what was
        handed to it is whoever's opened it."""
        closing, self._closing = self._closing, []
        with ExitStack() as every_one:  # each, even when another fails; the last one first
            for one in reversed(closing):
                every_one.callback(one)
            every_one.callback(self._begin_a_flow)
            every_one.callback(self.release)

    @classmethod
    def from_environment(
        cls,
        environment: Mapping[str, str] = os.environ,
        invariants: "Sequence[SystemInvariant]" = (),
    ) -> "TestSystem":
        """The system `environment` declares — its target, each service's testing proxy, each
        database and each store by URL; refused when it declares no test target.

            SINCPRO_TEST_SERVICE__<NAME>=<the base URL of its testing proxy>
            SINCPRO_TEST_ADDRESS__<NAME>=<where the application itself answers>
            SINCPRO_TEST_DATABASE__<NAME>=<a SQLAlchemy URL>
            SINCPRO_TEST_STORE__<NAME>=<redis://, rediss:// or unix://>
            SINCPRO_TEST_TOKEN=<what the services' testing proxies ask for>
            SINCPRO_TEST_RUN=<the run this process is part of; one of its own when not set>

        What it opens, `close()` closes, or the end of a `with`.
        """
        target = declared_test_target(environment)
        databases: "dict[str, Database]" = {}
        named_databases = _named(environment, DATABASE_VARIABLES)
        if named_databases:
            from sincpro_framework.data_layer.orm import Database

            databases = {name: Database(url) for name, url in named_databases.items()}
        reached = {
            name: _store_at(name, url)
            for name, url in _named(environment, STORE_VARIABLES).items()
        }
        token = environment.get(TEST_TOKEN_VARIABLE, "").strip()
        run = declared_test_run(environment) or uuid4().hex
        system = cls(
            target,
            services={
                name: RemoteTestEnvironment(url, token=token, run=run)
                for name, url in _named(environment, SERVICE_VARIABLES).items()
            },
            databases=databases,
            stores={name: KeyValueContexts(store) for name, store in reached.items()},
            invariants=invariants,
        )
        system.addresses = _named(environment, ADDRESS_VARIABLES)
        system._token = token
        system._closing = [
            *(service.close for service in system.services.values()),
            *(database.engine.dispose for database in databases.values()),
            *(store.client.close for store in reached.values()),
        ]
        return system

    @classmethod
    def start(
        cls,
        processes: Mapping[str, ServiceProcess],
        invariants: "Sequence[SystemInvariant]" = (),
        worker: int = 0,
        cancelled: Event | None = None,
        logs: Path | None = None,
    ) -> "TestSystem":
        """The system made of `processes`, started here — together, on free ports, each told where
        the others answer — and ended by `close()` or the end of a `with`. One that does not
        start is an error with the end of its log, and leaves none running.

        `worker` is its number among those of a suite in parallel: what `{worker}` says. Setting
        `cancelled`, from another thread, ends it while it starts. What each process writes stays in
        `logs`, a file each, when it is given.

        1. Refused without `SINCPRO_TEST_TARGET`; every process inherits it.
        2. Each process that has a testing proxy is one of `services`; each with a
           `database`, one of `databases`.
        Final: the system once every process listens. Its folder — the logs, the SQLite files —
        goes with it.
        """
        target = declared_test_target()
        folder = Path(tempfile.mkdtemp(prefix="sincpro-test-system-"))
        if logs is not None:
            logs.mkdir(parents=True, exist_ok=True)
        running = RunningProcesses(processes, folder, worker, logs)
        try:
            running.start(cancelled or Event())
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        started = running.processes.values()
        declared = {
            **{f"{ADDRESS_VARIABLES}{one.name.upper()}": one.address for one in started},
            TEST_TARGET_VARIABLE: target.value,
            TEST_RUN_VARIABLE: declared_test_run() or uuid4().hex,
            TEST_TOKEN_VARIABLE: os.environ.get(TEST_TOKEN_VARIABLE, ""),
            **{
                f"{SERVICE_VARIABLES}{one.name.upper()}": one.testing_address
                for one in started
                if one.has_testing_proxy
            },
            **{
                f"{DATABASE_VARIABLES}{one.name.upper()}": one.database
                for one in started
                if one.database
            },
        }
        try:
            system = cls.from_environment(declared, invariants)
        except BaseException:
            running.stop()
            shutil.rmtree(folder, ignore_errors=True)
            raise
        system.declared = declared
        system._processes = running
        system._closing += [running.stop, lambda: shutil.rmtree(folder, ignore_errors=True)]
        return system

    def log(self, name: str) -> str:
        """What the process `name`, started here, has written so far."""
        if self._processes is None or name not in self._processes.processes:
            raise exceptions.ProgrammingError(f"{name} is no process this system started")
        return self._processes.processes[name].log()

    def __enter__(self) -> "TestSystem":
        return self

    def __exit__(self, *raised: Any) -> None:
        self.close()

    def hold(self, holder: str, lasts: timedelta = timedelta(minutes=5)) -> None:
        """Keep every other run out of every service until `release`, `close`, or `lasts` without
        a call of this one; refused, naming who has it, while another run holds one of them — and
        then it holds none.

            system.hold("nightly regression")
                ->  OperationFailed: … held by checkout smoke tests for 0:04:12 more
        """
        try:
            for service in self.services.values():
                # Before it answers: one whose answer is lost may be held all the same.
                self._held.append(service)
                service.hold(holder, lasts)
        except Exception as error:
            if isinstance(error, OperationFailed):
                self._held.pop()
            try:
                self.release()
            except Exception as releasing:
                error.add_note(f"and a service was not released: {releasing!r}")
            raise

    def reset(self) -> None:
        """Where a run starts from: each service reset through its proxy — its databases, its
        stores, its flows, what was simulated —, then every database and store named here emptied, those no
        service owns included, and every listener's messages forgotten. Each table emptied
        keeps the migrations' bookkeeping. Refused where this process is declared something else
        than a test target."""
        declared_test_target({TEST_TARGET_VARIABLE: self.target.value, **os.environ})
        for service in self.services.values():
            service.reset()
        if self.databases:
            from sqlalchemy import MetaData

            from sincpro_framework.testing.adapters.database import TestDatabase

            for database in self.databases.values():
                TestDatabase(database, MetaData()).empty_tables()
        for store in self.stores.values():
            store.empty_keys()
        for listener in self.listeners.values():
            listener.forget()
        self._begin_a_flow()

    def seed(self, name: str, /, **arguments: Any) -> Any:
        """Run a seed of a service — `billing.an_account` — and answer what it created, merged
        into `created` too."""
        service, _, seed = name.partition(".")
        if not seed or service not in self.services:
            raise exceptions.ProgrammingError(
                f"{name!r} names no seed of a system: write <service>.<seed>, of "
                f"{', '.join(sorted(self.services)) or 'no service'}"
            )
        created = self.services[service].call(f"seeds.{seed}", **arguments)
        if isinstance(created, dict):
            self.created.update(created)
        return created

    def flow(self, correlation_id: str | None = None) -> FlowRecord:
        """What every service's use cases did, in the order they started: for the calls of the
        test in play (`http`), or under another `correlation_id`."""
        correlation_id = correlation_id or self.correlation_id
        steps = [
            step
            for service in self.services.values()
            for step in service.flow(correlation_id).steps
        ]
        return FlowRecord(sorted(steps, key=lambda step: step.started_at))

    def broken_invariants(self) -> dict[str, Any]:
        """Each service whose invariants do not all hold, with what breaks each; under `system`,
        those of the system itself."""
        broken = {
            name: service.broken_invariants() for name, service in self.services.items()
        }
        broken["system"] = {
            **broken.get("system", {}),  # a service may be called so
            **{
                invariant.__name__: found
                for invariant in self.invariants
                if (found := invariant(self))
            },
        }
        return {name: found for name, found in broken.items() if found}

    def rows(self, name: str, table: str) -> list[dict[str, Any]]:
        """Every row of `table` in the database of the service `name`, by its primary key.

        system.rows("billing", "account")  ->  [{"id": "0192…", "member_name": "Ana"}]
        """
        from sqlalchemy import MetaData, Table, inspect, select
        from sqlalchemy.exc import NoSuchTableError

        engine = self.databases[name].engine
        try:
            read = Table(table, MetaData(), autoload_with=engine)
        except NoSuchTableError:
            there_are = ", ".join(sorted(inspect(engine).get_table_names()))
            raise exceptions.ProgrammingError(
                f"{name} has no table {table!r}: it has {there_are or 'none'}"
            ) from None
        with engine.connect() as connection:
            found = connection.execute(select(read).order_by(*read.primary_key.columns))
            return [dict(row) for row in found.mappings()]

    def stored_events(self, correlation_id: str | None = None) -> list[StoredEvent]:
        """Every domain event a database stored for the calls of the test in play, or under
        another `correlation_id` — each event table of
        each database, found by its columns — in the order they were stored."""
        if not self.databases:
            return []
        from sincpro_framework.testing.adapters.stored_events import events_under

        correlation_id = correlation_id or self.correlation_id
        found: list[StoredEvent] = []
        for name, database in self.databases.items():
            with database.engine.connect() as connection:
                found += events_under(correlation_id, name, connection)
        return sorted(found, key=lambda event: event.id)
