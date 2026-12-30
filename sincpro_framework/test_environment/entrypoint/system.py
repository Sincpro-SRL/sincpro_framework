"""`TestSystem`: several services, each in a process of its own, under one test — and the
databases, the stores and the broker they share, read straight. Started by the test run, or already
running and named by the environment; refused against production.

    with TestSystem.start({"shop": ServiceProcess("tests.shop"), "shipping": ServiceProcess(…)}) as system:
        shop = system.open_environment("shop", ShopTestEnvironment)
        shipping = system.open_environment("shipping", ShippingTestEnvironment)
        with system.test_run("a paid order is shipped"):
            system.http("shop").post("/orders", json={…}).raise_for_status()
            shipping.proxy.executions.shipping.wait_until_completed("CommandShip")
            system.rows("shop", "orders")          what a table holds
            system.stored_events()                 what every database stored for this test

    SINCPRO_TEST_TARGET=qa                                          the same tests, on the system of QA
    SINCPRO_TEST_ADDRESS__SHOP=https://shop.qa                      where the application answers
    SINCPRO_TEST_SERVICE__SHOP=http://shop.qa:9900                  its test environment
    SINCPRO_TEST_DATABASE__SHOP=postgresql+psycopg://…/shop
    SINCPRO_TEST_STORE__VALKEY=redis://valkey.qa:6379/0
    SINCPRO_TEST_TOKEN=…                                            what those environments ask for

    system = TestSystem.from_environment()

Context: nothing here is a connector of its own. A database is the framework's `Database`, a store a
`TestStore` on the framework's `RedisKeyValue` — what the services themselves run on, built from the
same URLs —, so a test reads exactly what the services wrote. A test run crosses services by its
`correlation_id`, which the framework hands on with every call and every message.
"""

import os
import shutil
import tempfile
from collections.abc import Callable, Generator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sincpro_framework.context import ContextStore
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.test_environment.adapters.broker_listener import BrokerListener
from sincpro_framework.test_environment.adapters.service_process import (
    RunningProcesses,
    ServiceProcess,
)
from sincpro_framework.test_environment.adapters.stores import TestStore
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.configuration import EnvironmentTarget
from sincpro_framework.test_environment.domain.messages import StoredEvent
from sincpro_framework.test_environment.domain.reports import TestRun
from sincpro_framework.test_environment.infrastructure.configuration import (
    TEST_TARGET_VARIABLE,
    TEST_TOKEN_VARIABLE,
    declared_test_target,
)

if TYPE_CHECKING:
    # Only its type: SQLAlchemy is an extra, imported when a database is named.
    from sincpro_framework.data_layer.orm import Database

ANSWERS_WITHIN = 60.0
CORRELATION_HEADER = "x-correlation-id"
"""What names a test run at the door of a service; from there on the framework carries it."""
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
        raise exceptions.InvalidConfiguration(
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
        target: EnvironmentTarget,
        environments: Mapping[str, str] | None = None,
        addresses: Mapping[str, str] | None = None,
        databases: "Mapping[str, Database] | None" = None,
        stores: Mapping[str, ContextStore] | None = None,
        listeners: Mapping[str, BrokerListener] | None = None,
        token: str = "",
    ) -> None:
        """Each by the name the tests read it under; `start` and `from_environment` build it.
        `environments` is where the test environment of each service answers, asking for `token`,
        and `addresses` where each application answers its users. A listener needs channels, so it
        is added in code, never read from the environment."""
        self.target = target
        self.environments: dict[str, str] = dict(environments or {})
        self.addresses: dict[str, str] = dict(addresses or {})
        self.databases: dict[str, Database] = dict(databases or {})
        self.stores: dict[str, TestStore] = {
            name: TestStore(store) for name, store in (stores or {}).items()
        }
        self.listeners: dict[str, BrokerListener] = dict(listeners or {})
        self.correlation_id = uuid4().hex
        """What the calls of the test in play carry: a new one for each test run."""
        self.declared: dict[str, str] = {}
        """The variables `from_environment` finds a system started here by, for another process:
        a Playwright run, a script."""
        self._token = token
        self._opened: dict[str, Any] = {}
        self._callers: list[Any] = []
        self._processes: RunningProcesses | None = None
        self._closing: list[Callable[[], Any]] = []

    def _close_callers(self) -> None:
        for caller in self._callers:
            caller.close()
        self._callers = []

    def close(self) -> None:
        """End what `start` started, and close what `from_environment` opened; what was handed to it
        is whoever's opened it."""
        closing, self._closing = self._closing, []
        with ExitStack() as every_one:  # each, even when another fails; the last one first
            for one in closing:
                every_one.callback(one)
            every_one.callback(self._close_callers)

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] = os.environ) -> "TestSystem":
        """The system `environment` declares; refused when it declares no test target.

            SINCPRO_TEST_ADDRESS__<NAME>=<where the application itself answers>
            SINCPRO_TEST_SERVICE__<NAME>=<where its test environment answers>
            SINCPRO_TEST_DATABASE__<NAME>=<a SQLAlchemy URL>
            SINCPRO_TEST_STORE__<NAME>=<redis://, rediss:// or unix://>
            SINCPRO_TEST_TOKEN=<what those test environments ask for>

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
        system = cls(
            target,
            environments=_named(environment, SERVICE_VARIABLES),
            addresses=_named(environment, ADDRESS_VARIABLES),
            databases=databases,
            stores={name: KeyValueContexts(store) for name, store in reached.items()},
            token=environment.get(TEST_TOKEN_VARIABLE, "").strip(),
        )
        system._closing = [
            *(database.engine.dispose for database in databases.values()),
            *(store.client.close for store in reached.values()),
        ]
        return system

    @classmethod
    def start(
        cls,
        processes: Mapping[str, ServiceProcess],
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
        2. Each process that has a test environment is one of `environments`; each with a
           `database`, one of `databases`.
        Final: the system once every process listens. Its folder — the logs, the SQLite files —
        goes with it.
        """
        target = declared_test_target()
        folder = Path(tempfile.mkdtemp(prefix="sincpro-test-system-"))
        if logs is not None:
            logs.mkdir(parents=True, exist_ok=True)
        try:
            running = RunningProcesses(processes, folder, worker, logs)
            running.start(cancelled or Event())
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        started = running.processes.values()
        declared = {
            **{f"{ADDRESS_VARIABLES}{one.name.upper()}": one.address for one in started},
            TEST_TARGET_VARIABLE: target.value,
            TEST_TOKEN_VARIABLE: os.environ.get(TEST_TOKEN_VARIABLE, ""),
            **{
                f"{SERVICE_VARIABLES}{one.name.upper()}": one.testing_address
                for one in started
                if one.has_test_environment
            },
            **{
                f"{DATABASE_VARIABLES}{one.name.upper()}": one.database
                for one in started
                if one.database
            },
        }
        try:
            system = cls.from_environment(declared)
        except BaseException:
            running.stop()
            shutil.rmtree(folder, ignore_errors=True)
            raise
        system.declared = declared
        system._processes = running
        # Closed the last one first: the connections, the processes, their folder.
        system._closing[:0] = [
            lambda: shutil.rmtree(folder, ignore_errors=True),
            running.stop,
        ]
        return system

    def log(self, name: str) -> str:
        """What the process `name`, started here, has written so far."""
        if self._processes is None or name not in self._processes.processes:
            raise exceptions.InvalidConfiguration(f"{name} is no process this system started")
        return self._processes.processes[name].log()

    def __enter__(self) -> "TestSystem":
        return self

    def __exit__(self, *raised: Any) -> None:
        self.close()

    def open_environment[Environment](
        self, name: str, environment_type: Callable[..., Environment]
    ) -> Environment:
        """The test environment of the service `name`, as its generated client types it; the same
        one each time, closed with the system.

            payments = system.open_environment("payments", PaymentsTestEnvironment)
        """
        if name not in self.environments:
            raise exceptions.InvalidConfiguration(
                f"{name} is no service of this system: it has "
                f"{', '.join(sorted(self.environments)) or 'none'} ({SERVICE_VARIABLES}<NAME>)"
            )
        if name not in self._opened:
            opened: Any = environment_type(self.environments[name], token=self._token)
            self._opened[name] = opened
            self._closing.append(opened.close)
        return self._opened[name]

    @contextmanager
    def test_run(self, holder: str = "") -> Generator[TestRun]:
        """One test over every environment opened: the same run in each, and in what `http` calls.
        Ended in all of them whatever happens; one that passed fails when any of them found
        something wrong.

            with system.test_run("a paid order is shipped") as test_run:
                system.http("shop").post("/orders", json={…})
        """
        if not self._opened:
            raise exceptions.InvalidConfiguration(
                "no environment is open: system.open_environment(name, <its generated client>)"
            )
        first, *others = self._opened.values()
        self._close_callers()
        self.correlation_id: str = uuid4().hex
        for listener in self.listeners.values():
            listener.forget()
        with ExitStack() as every_one:
            run = every_one.enter_context(
                first.test_run(holder, test_run_id=self.correlation_id)
            )
            for one in others:
                every_one.enter_context(one.test_run(holder, test_run_id=run.test_run_id))
            yield run

    def http(self, name: str) -> Any:
        """An `httpx.Client` at the application `name`, for the test in play: what it calls
        carries `correlation_id`, so all it causes is part of the test run.

            answer = system.http("members").post("/members", json={"name": "Ana"})
        """
        import httpx

        if name not in self.addresses:
            raise exceptions.InvalidConfiguration(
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
            raise exceptions.InvalidConfiguration(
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
        from sincpro_framework.test_environment.adapters.stored_events import events_under

        correlation_id = correlation_id or self.correlation_id
        found: list[StoredEvent] = []
        for name, database in self.databases.items():
            with database.engine.connect() as connection:
                found += events_under(correlation_id, name, connection)
        return sorted(found, key=lambda event: event.id)
