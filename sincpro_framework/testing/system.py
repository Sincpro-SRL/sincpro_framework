"""`TestSystem`: the services of a system under test and the infrastructure they share, reached
from a test's own process — the services through their testing routes, the databases and the
stores straight — configured by the environment and refused against production.

    SINCPRO_TEST_TARGET=qa
    SINCPRO_TEST_SERVICE__PAYMENTS=https://payments.qa/testing      its testing routes
    SINCPRO_TEST_SERVICE__MEMBERS=https://members.qa/testing
    SINCPRO_TEST_DATABASE__PAYMENTS=postgresql+psycopg://…/payments
    SINCPRO_TEST_STORE__VALKEY=redis://valkey.qa:6379/0
    SINCPRO_TEST_TOKEN=…                                            what those routes ask for

    system = TestSystem.from_environment()
    system.reset()                                      every service, database and store empty
    system.services["payments"].seed("three_members_with_dues")
    …the test calls the services through their clients, sending x-correlation-id…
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
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from sincpro_framework.context import ContextStore, KeyValueContexts
from sincpro_framework.data_layer.store import RedisKeyValue
from sincpro_framework.testing import exceptions
from sincpro_framework.testing.domain import FlowRecord, StoredEvent, TestTarget
from sincpro_framework.testing.environment import RemoteTestEnvironment
from sincpro_framework.testing.listener import BrokerListener
from sincpro_framework.testing.stores import TestStore
from sincpro_framework.testing.target import TEST_TOKEN_VARIABLE, declared_test_target

if TYPE_CHECKING:
    # Only its type: SQLAlchemy is an extra, imported when a database is named.
    from sincpro_framework.data_layer.orm import Database

SERVICE_VARIABLES = "SINCPRO_TEST_SERVICE__"
DATABASE_VARIABLES = "SINCPRO_TEST_DATABASE__"
STORE_VARIABLES = "SINCPRO_TEST_STORE__"
EVENT_COLUMNS = frozenset(
    {
        "id",
        "name",
        "entity_type",
        "entity_id",
        "correlation_id",
        "causation_id",
        "payload",
        "created_at",
    }
)
"""What makes a table an event table (`template_table.event_table`) — every context's own name
for it, found by its columns."""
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
    ) -> None:
        """Each by the name the tests read it under. `target` is where they run — what
        `declared_test_target()` answers; a `TestSystem` is never built for production.
        Each store is read as a `TestStore`. A listener needs channels, so it is added in code,
        never read from the environment.
        """
        self.target = target
        self.services = dict(services or {})
        self.databases = dict(databases or {})
        self.stores = {name: TestStore(store) for name, store in (stores or {}).items()}
        self.listeners = dict(listeners or {})
        self._closing: list[Callable[[], Any]] = []

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] = os.environ) -> "TestSystem":
        """The system `environment` declares — its target, each service's testing routes, each
        database and each store by URL; refused when it declares no test target.

            SINCPRO_TEST_SERVICE__<NAME>=<the base URL of its testing routes>
            SINCPRO_TEST_DATABASE__<NAME>=<a SQLAlchemy URL>
            SINCPRO_TEST_STORE__<NAME>=<redis://, rediss:// or unix://>
            SINCPRO_TEST_TOKEN=<what the services' testing routes ask for>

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
        system = cls(
            target,
            services={
                name: RemoteTestEnvironment(url, prefix="", token=token)
                for name, url in _named(environment, SERVICE_VARIABLES).items()
            },
            databases=databases,
            stores={name: KeyValueContexts(store) for name, store in reached.items()},
        )
        system._closing = [
            *(service.close for service in system.services.values()),
            *(database.engine.dispose for database in databases.values()),
            *(store.client.close for store in reached.values()),
        ]
        return system

    def __enter__(self) -> "TestSystem":
        return self

    def __exit__(self, *raised: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the connections `from_environment` opened; what was handed to it is whoever's
        opened it."""
        for closing in self._closing:
            closing()

    def reset(self) -> None:
        """Where a run starts from: each service reset through its routes — its databases, its
        stores, its flows —, then every database and store named here emptied, those no
        service owns included, and every listener's messages forgotten. Each table emptied
        keeps the migrations' bookkeeping. Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        for service in self.services.values():
            service.reset()
        if self.databases:
            from sqlalchemy import MetaData

            from sincpro_framework.testing.database import TestDatabase

            for database in self.databases.values():
                TestDatabase(database, MetaData()).empty()
        for store in self.stores.values():
            store.empty()
        for listener in self.listeners.values():
            listener.forget()

    def flow(self, correlation_id: str) -> FlowRecord:
        """What every service's use cases did under `correlation_id`, in the order they
        started."""
        steps = [
            step
            for service in self.services.values()
            for step in service.flow(correlation_id).steps
        ]
        return FlowRecord(sorted(steps, key=lambda step: step.started_at))

    def broken_invariants(self) -> dict[str, Any]:
        """Each service whose invariants do not all hold, with what breaks each."""
        broken = {
            name: service.broken_invariants() for name, service in self.services.items()
        }
        return {name: found for name, found in broken.items() if found}

    def stored_events(self, correlation_id: str) -> list[StoredEvent]:
        """Every domain event a database stored under `correlation_id` — each event table of
        each database, found by its columns — in the order they were stored."""
        if not self.databases:
            return []
        from sqlalchemy import MetaData, inspect, select

        found: list[StoredEvent] = []
        for database_name, database in self.databases.items():
            inspector = inspect(database.engine)
            tables = [
                name
                for name in inspector.get_table_names()
                if EVENT_COLUMNS <= {column["name"] for column in inspector.get_columns(name)}
            ]
            if not tables:
                continue
            reflected = MetaData()
            reflected.reflect(database.engine, only=tables)
            with database.engine.connect() as connection:
                # By name: reflecting a table brings those its foreign keys point at.
                for table in (reflected.tables[name] for name in tables):
                    rows = connection.execute(
                        select(table)
                        .where(table.c.correlation_id == correlation_id)
                        .order_by(table.c.id)
                    ).mappings()
                    found.extend(
                        StoredEvent(
                            database=database_name,
                            table=table.name,
                            id=row["id"],
                            name=row["name"],
                            entity_type=row["entity_type"],
                            entity_id=row["entity_id"],
                            correlation_id=row["correlation_id"],
                            causation_id=row["causation_id"],
                            actor=row.get("actor"),
                            created_at=row["created_at"],
                            payload=row["payload"] or {},
                        )
                        for row in rows
                    )
        return sorted(found, key=lambda event: event.id)
