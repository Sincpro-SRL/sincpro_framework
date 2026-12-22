"""The implementation under `sincpro_framework.test_environment`, which is the door a project uses:

    python -m sincpro_framework.test_environment guide

Every name this package published still works and warns with what it is now. New code imports none.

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

from importlib import import_module
from typing import TYPE_CHECKING, Any
from warnings import warn

if TYPE_CHECKING:
    from sincpro_framework.testing.adapters.broker_listener import BrokerListener
    from sincpro_framework.testing.adapters.database import Isolation, TestDatabase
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

_DOOR = "sincpro_framework.test_environment"
_EXECUTIONS = "environment.proxy.executions"
_NOW = {
    "BrokerListener": ("adapters.broker_listener", f"{_DOOR}.BrokerListener"),
    "FlowCall": ("domain.flows", f"{_DOOR}.DependencyCall"),
    "FlowLog": ("domain.flows", f"{_DOOR}.LogEntry"),
    "FlowRecord": ("domain.flows", _EXECUTIONS),
    "FlowRecorder": ("services.recording", _EXECUTIONS),
    "FlowStatement": ("domain.flows", f"{_DOOR}.SqlStatement"),
    "FlowStep": ("domain.flows", f"{_DOOR}.Execution"),
    "HeardMessage": ("domain.messages", f"{_DOOR}.HeardMessage"),
    "Isolation": ("adapters.database", f"{_DOOR}.Isolation"),
    "RemoteTestEnvironment": (
        "adapters.remote_environment",
        f"{_DOOR}.RemoteTestEnvironment",
    ),
    "Seeds": ("domain.seeds", f"{_DOOR}.Dataset"),
    "ServiceProcess": ("adapters.service_process", f"{_DOOR}.ServiceProcess"),
    "Simulation": ("domain.simulation", f"{_DOOR}.MonkeyPatch"),
    "StepOutcome": ("domain.flows", f"{_DOOR}.ExecutionStatus"),
    "StoredEvent": ("domain.messages", "environment.proxy.domain_events"),
    "TestDatabase": ("adapters.database", f"{_DOOR}.TestDatabase"),
    "TestEnvironment": ("entrypoint.environment", f"{_DOOR}.TestEnvironment"),
    "TestExposure": ("entrypoint.exposure", f"{_DOOR}.TestEnvironmentConfiguration"),
    "TestStore": ("adapters.stores", "environment.proxy.cache, .sessions and .drafts"),
    "TestSystem": ("entrypoint.system", f"{_DOOR}.TestSystem"),
    "TestTarget": ("domain.targets", f"{_DOOR}.EnvironmentTarget"),
    "TestingProxy": ("entrypoint.proxy", f"{_DOOR}.TestEnvironmentServer"),
    "declared_test_target": ("infrastructure.configuration", f"{_DOOR}.EnvironmentTarget"),
    "exceptions": ("domain.exceptions", f"the exceptions of {_DOOR}"),
}
"""Each name: the module it is in, and what a project uses now."""


def __getattr__(name: str) -> Any:
    """A name of this package, warning with what it is now."""
    if name not in _NOW:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module, now = _NOW[name]
    warn(
        f"sincpro_framework.testing.{name} is deprecated: use {now}",
        DeprecationWarning,
        stacklevel=2,
    )
    found = import_module(f"{__name__}.{module}")
    return found if name == "exceptions" else getattr(found, name)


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
