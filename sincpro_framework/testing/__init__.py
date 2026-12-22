"""Testing real flows: data from zero, the project's real database, and what every component
did — in a test, in a server a browser drives, in a QA environment, for an AI agent.

**Start here: `python -m sincpro_framework.testing guide`** (`guide.md`, beside this file) — one
service, several services, a web with its services, each with the files to write.

    environment = TestEnvironment(
        databases=[TestDatabase(database, migrations)], seeds=seeds, invariants=[...]
    )

    # tests/conftest.py
    pytest_plugins = ("sincpro_framework.testing.plugin",)

    @pytest.mark.seed("three_members_with_dues")
    def test_a_member_pays(testing):
        payments(CommandPayMonthlyDues(member_id=testing.created["maria"], ...))
        assert testing.flow.denied == []

    # payments/entrypoints/testing.py — for a test in another process, in any language
    TestingProxy(environment, "payments").serve(app)

    domain/          flows.py         FlowRecord, FlowStep, StepOutcome — a flow as it ran
                     masking.py       what changes on every run, masked in a snapshot
                     json_values.py   any value, as JSON values
                     seeds.py         Seeds — data sets through the project's use cases
                     simulation.py    Simulation — what a dependency does in a test
                     holding.py       one run at a time on an environment
                     messages.py      StoredEvent, HeardMessage
                     targets.py       TestTarget — where tests run; never production
    adapters/        database.py      TestDatabase, Isolation — nothing left after a test
                     stores.py        TestStore — what a store holds, and emptied
                     stored_events.py the events a database stored under a correlation
                     watched_dependency.py   a dependency whose calls are recorded and simulated
                     broker_listener.py      BrokerListener — a test's own ear on a broker
                     service_process.py      ServiceProcess — a service a test run starts
                     remote_environment.py   RemoteTestEnvironment — a service's, over its proxy
    infrastructure/  configuration.py the variables that say where tests run
                     http_server.py   a server on a thread of its own
                     admission.py     who may call a proxy: its token, the run that holds it
    services/        recording.py     FlowRecorder — every use case of every bus, by correlation
                     clean_state.py   every database and store empty, before and after
                     publication.py   typed functions, published as a bounded context
                     simulating.py    the simulation of one method, typed by the method
    entrypoint/      environment.py   TestEnvironment — all of it, in this process
                     exposure.py      TestExposure — what a bounded context lets tests see
                     proxy.py         TestingProxy — the environment, on a thread and a port
                     published_operations.py   what a proxy publishes
                     system.py        TestSystem — N services, from outside them
                     plugin.py        the pytest plugin: the `testing` and `system` fixtures,
                                      the `seed` and `without_invariants` markers

Context: a package of its own at the root — it knows the buses, the context, the metrics and
the database, and none of them knows it. Doubles and adapter contracts stay in
`sincpro_framework.runtime.testing`. `TestDatabase` and `Isolation` load SQLAlchemy, an extra:
imported when first asked for.
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.testing.adapters.broker_listener import BrokerListener
from sincpro_framework.testing.adapters.remote_environment import RemoteTestEnvironment
from sincpro_framework.testing.adapters.service_process import ServiceProcess
from sincpro_framework.testing.adapters.stores import TestStore
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.flows import (
    FlowCall,
    FlowLog,
    FlowRecord,
    FlowStatement,
    FlowStep,
    StepOutcome,
)
from sincpro_framework.testing.domain.messages import HeardMessage, StoredEvent
from sincpro_framework.testing.domain.seeds import Seeds
from sincpro_framework.testing.domain.simulation import Simulation
from sincpro_framework.testing.domain.targets import TestTarget
from sincpro_framework.testing.entrypoint.environment import TestEnvironment
from sincpro_framework.testing.entrypoint.exposure import TestExposure
from sincpro_framework.testing.entrypoint.proxy import TestingProxy
from sincpro_framework.testing.entrypoint.system import TestSystem
from sincpro_framework.testing.infrastructure.configuration import declared_test_target
from sincpro_framework.testing.services.recording import FlowRecorder

if TYPE_CHECKING:
    from sincpro_framework.testing.adapters.database import Isolation, TestDatabase


def __getattr__(name: str) -> Any:
    """`TestDatabase` and `Isolation` load SQLAlchemy — only when a project asks for them."""
    if name in ("TestDatabase", "Isolation"):
        from sincpro_framework.testing.adapters import database

        return getattr(database, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BrokerListener",
    "FlowCall",
    "FlowLog",
    "FlowRecord",
    "FlowStatement",
    "FlowRecorder",
    "FlowStep",
    "HeardMessage",
    "Isolation",
    "RemoteTestEnvironment",
    "Seeds",
    "ServiceProcess",
    "Simulation",
    "StepOutcome",
    "StoredEvent",
    "TestDatabase",
    "TestEnvironment",
    "TestExposure",
    "TestStore",
    "TestSystem",
    "TestTarget",
    "TestingProxy",
    "declared_test_target",
    "exceptions",
]
