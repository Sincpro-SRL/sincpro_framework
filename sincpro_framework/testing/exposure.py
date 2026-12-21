"""`TestExposure`: what one service exposes to the tests that drive it from outside — named, in
its testing entrypoint, and nowhere else.

    # billing/entrypoints/testing.py — the app QA and CI run; production never imports it
    exposure = TestExposure(billing)
    exposure.watch("payment_gateway", "notifier")    every call recorded on the step that made it
    exposure.records([Account, Invoice])             readable by id through the bus's repository
    exposure.stores(StoreSection.CACHE)              a store's contents readable

    @exposure.probe
    def receipts_uploaded(prefix: str) -> list[str]:
        \"\"\"The receipts in the bucket under `prefix`.\"\"\"
        return billing.deps.storage.keys(prefix)

    environment = TestEnvironment(databases=[…], exposures=[exposure])
    app = production_app()
    app.include_router(testing_routes(environment))

A test outside the service reads them through the routes:

    billing = system.services["billing"]
    billing.exposure()                                   what billing exposes, by name
    flow.of(CommandOpenAccount)[0].calls                 [FlowCall("notifier", "welcome", {…})]
    billing.record("billing", "Account", account_id)     the account as billing's repository reads it
    billing.probe("receipts_uploaded", {"prefix": "2026/"})

Context: a test driving a service through its entrypoint has no bus — the service runs in
another process. What it may see of the service is not part of the service's API, and not a
method of the bus: it is a declaration of the testing layer, made where the testing routes are
mounted. Nothing is reachable that the service did not name, so a test, a person or an AI agent
knows exactly what each service offers (`GET /testing/exposure`), and the production app, which
never imports the testing entrypoint, has none of it.

A watched dependency is the same instance, put back under its name wrapped by a recorder of its
calls (`add_dependency(..., replaces=)`): the features keep calling it as before. A feature that
checks it with `isinstance` sees the wrapper.
"""

import dataclasses
import functools
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sincpro_framework.context import StoreSection
from sincpro_framework.testing import exceptions

if TYPE_CHECKING:
    from sincpro_framework.testing.recorder import FlowRecorder
    from sincpro_framework.use_bus import UseFramework


def json_values(value: Any) -> Any:
    """`value` as JSON values: a model by its dump, a dataclass field by field, a collection
    element by element; anything else as its text."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            one.name: json_values(getattr(value, one.name))
            for one in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return {str(key): json_values(one) for key, one in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_values(one) for one in value]
    return str(value)


class WatchedDependency:
    """A dependency whose every call is recorded on the step that made it — itself to every
    other use."""

    def __init__(self, dependency: Any, name: str, recorder: "FlowRecorder") -> None:
        self._dependency = dependency
        self._name = name
        self._recorder = recorder

    def _recorded(self, method: str, function: Callable[..., Any]) -> Callable[..., Any]:
        """`function`, recording each call as `method` before it runs."""

        @functools.wraps(function)
        def called(*args: Any, **kwargs: Any) -> Any:
            arguments = {
                **({"args": json_values(args)} if args else {}),
                **json_values(kwargs),
            }
            self._recorder.called(self._name, method, arguments)
            return function(*args, **kwargs)

        return called

    def __getattr__(self, attribute: str) -> Any:
        found = getattr(self._dependency, attribute)
        if callable(found) and not attribute.startswith("_"):
            return self._recorded(attribute, found)
        return found

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._recorded("call", self._dependency)(*args, **kwargs)


class TestExposure:
    """What one bounded context of a service exposes to its tests."""

    __test__ = False

    def __init__(self, bus: "UseFramework") -> None:
        self.bus = bus
        self.watched: list[str] = []
        self.readable: dict[str, tuple[type, str]] = {}
        self.sections: list[StoreSection] = []
        self.probes: dict[str, Callable[..., Any]] = {}

    def watch(self, *dependencies: str) -> None:
        """Record every call made on these dependencies of the bus — by the name each was
        added under — on the step that made it."""
        self.watched.extend(dependencies)

    def records(self, entities: Sequence[type], repository: str = "repository") -> None:
        """Make these entities readable by id through the bus's dependency `repository`."""
        for entity in entities:
            self.readable[entity.__name__] = (entity, repository)

    def stores(self, *sections: StoreSection) -> None:
        """Make the contents of these stores of the bus readable."""
        self.sections.extend(sections)

    def probe[Probe: Callable[..., Any]](self, function: Probe) -> Probe:
        """A question of the project's own, by its function's name: what it answers, as JSON
        values, for the arguments a test sends."""
        self.probes[function.__name__] = function
        return function

    def instrument(self, recorder: "FlowRecorder") -> None:
        """Each watched dependency put back under its name, recording its calls on `recorder`
        — once; refused, naming what the bus has, for a name it does not."""
        for name in self.watched:
            registered = self.bus.dynamic_dep_registry.get(name)
            if registered is None:
                raise exceptions.ProgrammingError(
                    f"{self.bus.name} has no dependency {name!r} to watch: it has "
                    f"{', '.join(sorted(self.bus.dynamic_dep_registry)) or 'none'}"
                )
            if isinstance(registered, WatchedDependency):
                continue
            self.bus.add_dependency(
                name, WatchedDependency(registered, name, recorder), replaces=registered
            )

    def record(self, entity: str, identity: str) -> Any:
        """The record `entity` `identity` as the bus's repository reads it — `None` when there
        is none; refused, naming what is readable, for an entity not exposed."""
        if entity not in self.readable:
            raise exceptions.ProgrammingError(
                f"{self.bus.name} does not expose {entity} to its tests: it exposes "
                f"{', '.join(sorted(self.readable)) or 'no record'} "
                "(TestExposure.records)"
            )
        kind, repository = self.readable[entity]
        return getattr(self.bus.deps, repository).get(kind, identity)

    def described(self) -> dict[str, Any]:
        """What this bus exposes, by name: what a test, a person or an agent may ask for."""
        return {
            "watched": list(self.watched),
            "records": sorted(self.readable),
            "stores": [section.value for section in self.sections],
            "probes": {
                name: (function.__doc__ or "").strip()
                for name, function in self.probes.items()
            },
        }
