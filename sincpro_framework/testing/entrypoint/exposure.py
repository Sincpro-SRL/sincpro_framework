"""`TestExposure`: what one bounded context of a service lets its tests see and simulate — declared in
the testing entrypoint, and nowhere else.

    exposure = TestExposure(billing)
    exposure.watch("payment_gateway", "notifier")    every call recorded on the step that made it,
                                                     and simulated when a test asks
    exposure.records([Account, Invoice])             readable by id through the bus's repository
    exposure.stores(StoreSection.CACHE)              a store's contents readable

    @exposure.probe
    def receipts_uploaded(prefix: str) -> list[str]:
        \"\"\"The receipts in the bucket under `prefix`.\"\"\"
        return billing.deps.storage.keys(prefix)

    environment = TestEnvironment(databases=[…], exposures=[exposure])

    flow.of(CommandOpenAccount)[0].calls    [FlowCall("notifier", "welcome", {…})]

Context: what a test may see of a service is not part of the service's API, and not a method of the
bus: it is a declaration of the testing components. Nothing is reachable that the service did not
name. A test in the service's process uses it through the environment; one outside it, through the
`TestingProxy` that publishes it.

A watched dependency is the same instance, put back under its name wrapped by a recorder of its
calls (`add_dependency(..., replaces=)`): the features keep using it as before.
"""

import dataclasses
import inspect
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from sincpro_framework.context import StoreSection
from sincpro_framework.ddd.entity.relations import relation_attribute
from sincpro_framework.testing.adapters.watched_dependency import WatchedDependency
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.simulation import Simulation
from sincpro_framework.testing.services.recording import FlowRecorder

if TYPE_CHECKING:
    from sincpro_framework.use_bus import UseFramework

type Failure = type[Exception] | Callable[[], Exception]
"""An error a dependency raises: its class, raised with a message, or a function that builds it."""


def _is_method(member: Any) -> bool:
    """Whether a class's member is a method: never a property, whose reading would run it."""
    return inspect.isroutine(member) or isinstance(member, (staticmethod, classmethod))


class TestExposure:
    """What one bounded context of a service exposes to its tests."""

    __test__ = False

    def __init__(self, bus: "UseFramework") -> None:
        self.bus = bus
        self.watched: list[str] = []
        self.hidden: dict[str, frozenset[str]] = {}
        self.readable: dict[str, tuple[type, str]] = {}
        self.sections: list[StoreSection] = []
        self.probes: dict[str, Callable[..., Any]] = {}
        self.failures: dict[str, dict[str, Failure]] = {}

    def watch(
        self,
        *dependencies: str,
        hide: Sequence[str] = (),
        failures: Sequence[Failure] = (),
    ) -> None:
        """Record every call made on these dependencies of the bus — by the name each was
        added under — on the step that made it, and let a test simulate them. `hide` names the
        arguments and the fields, at any depth, whose values the flow does not show. `failures`
        are the errors of its own the dependency raises, for a test outside the process to name:
        a class, or a function that builds one that needs more than a message.

            exposure.watch("identity_provider", hide=["password"])
                ->  FlowCall("identity_provider", "login", {"args": ["ana", "<hidden>"]})

            def insufficient_funds() -> Exception:
                return CardError("no funds", param="card", code="51")

            exposure.watch("payment_gateway", failures=[GatewayClosed, insufficient_funds])
        """
        self.watched.extend(dependencies)
        for name in dependencies:
            self.hidden[name] = self.hidden.get(name, frozenset()) | frozenset(hide)
            self.failures.setdefault(name, {}).update(
                {failure.__name__: failure for failure in failures}
            )

    def records(self, entities: Sequence[type], repository: str = "repository") -> None:
        """Make these entities readable, one by its id or all of them, through the bus's
        dependency `repository`."""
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
        — and on those of every other environment that watches it; refused, naming what the bus
        has, for a name it does not."""
        for name in self.watched:
            registered = self.bus.dynamic_dep_registry.get(name)
            if registered is None:
                raise exceptions.ProgrammingError(
                    f"{self.bus.name} has no dependency {name!r} to watch: it has "
                    f"{', '.join(sorted(self.bus.dynamic_dep_registry)) or 'none'}"
                )
            if not isinstance(registered, WatchedDependency):
                watched = WatchedDependency(registered, name, self.hidden[name])
                self.bus.add_dependency(name, watched, replaces=registered)
                registered = watched
            else:
                hidden = registered._hidden | self.hidden[name]
                object.__setattr__(registered, "_hidden", hidden)
            registered._recorders.add(recorder)

    def dependency(self, name: str) -> WatchedDependency:
        """The dependency watched as `name`; refused, naming those there are, when none is."""
        found = self.bus.dynamic_dep_registry.get(name)
        if name not in self.watched or not isinstance(found, WatchedDependency):
            raise exceptions.NotExposed(
                f"{self.bus.name} watches no dependency {name!r}: it watches "
                f"{', '.join(self.watched) or 'none'} (TestExposure.watch, then "
                "TestEnvironment.prepare)"
            )
        return found

    def methods(self, dependency: str) -> dict[str, Callable[..., Any]]:
        """The public methods of a watched dependency, by name — `call`, too, when it is called
        itself."""
        itself = self.dependency(dependency)._dependency
        if inspect.isroutine(itself):
            return {"call": itself}
        found = {
            name: getattr(itself, name)
            for name, _ in inspect.getmembers_static(type(itself), _is_method)
            if not name.startswith("_")
        }
        return {"call": itself, **found} if callable(itself) else found

    def simulate(self, dependency: str, method: str, simulation: Simulation) -> None:
        """What `method` of a watched dependency does from now until the test ends; refused for
        a method it does not have, or a private one, whose calls are not watched."""
        watched = self.dependency(dependency)
        found = getattr(watched._dependency, method, None)
        is_public = callable(found) and not method.startswith("_")
        if not is_public and method not in self.methods(dependency):
            raise exceptions.NotExposed(
                f"{dependency} of {self.bus.name} has no method {method!r}: it has "
                f"{', '.join(self.methods(dependency)) or 'none'}"
            )
        watched._simulations.add(method, simulation)

    def stop_simulating(self) -> None:
        """Every watched dependency does its own work again."""
        for name in self.watched:
            found = self.bus.dynamic_dep_registry.get(name)
            if isinstance(found, WatchedDependency):
                found._simulations.clear()

    def relations_of(self, entity: str) -> list[str]:
        """The relations a record of `entity` may be read with."""
        kind, _ = self.readable[entity]
        if not dataclasses.is_dataclass(kind):
            return []
        names = [one.name for one in dataclasses.fields(kind)]
        return [name for name in names if relation_attribute(kind, name) is not None]

    def every(self, entity: str) -> list[Any]:
        """Every record of `entity` as the bus's repository reads it — in its own order,
        without its relations."""
        kind, name = self.readable[entity]
        return list(getattr(self.bus.deps, name).fetch_all(kind))

    def record(self, entity: str, identity: str, relations: Sequence[str] = ()) -> Any:
        """One record of `entity` as the bus's repository reads it — `None` when there is none —,
        with the `relations` named read whole; one that was not named is not on it."""
        kind, name = self.readable[entity]
        repository = getattr(self.bus.deps, name)
        if not relations:
            return repository.get(kind, identity)
        with repository.context() as unit:
            record = unit.get(kind, identity)
            for relation in relations if record is not None else ():
                getattr(record, relation)
        return record
