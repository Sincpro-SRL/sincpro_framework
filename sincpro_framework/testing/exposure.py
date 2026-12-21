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
calls (`add_dependency(..., replaces=)`): the features keep using it as before.
"""

import dataclasses
import functools
import inspect
import math
import re
from collections.abc import Callable, Coroutine, Mapping, Sequence
from datetime import date, time
from enum import Enum
from typing import TYPE_CHECKING, Any
from weakref import WeakSet

from sincpro_framework.context import StoreSection
from sincpro_framework.ddd import RelationNotResolved
from sincpro_framework.testing import exceptions
from sincpro_framework.testing.domain import FlowCall

if TYPE_CHECKING:
    from sincpro_framework.testing.recorder import FlowRecorder
    from sincpro_framework.use_bus import UseFramework


HIDDEN = "<hidden>"
"""What is written in place of a value the service hides from its flows."""
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
"""Where an object without a text of its own lives in memory: another on every run."""


def json_values(value: Any, inside: tuple[int, ...] = ()) -> Any:
    """`value` as JSON values: a model by its dump, a dataclass field by field, a collection
    element by element; a moment in ISO 8601, bytes as text; anything else as its text. It
    never fails and never reads the database: a value that cannot be written answers its type,
    one that contains itself says so, and a relation nobody asked for is left out of its record.
    `inside` are the values this one is written within."""
    if isinstance(value, Enum):
        return json_values(value.value, inside)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "backslashreplace")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if id(value) in inside:
        return f"<{type(value).__name__} that contains itself>"
    within = (*inside, id(value))
    try:
        if hasattr(value, "model_dump"):
            return json_values(value.model_dump(mode="json"), within)
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            state = getattr(value, "_sa_instance_state", None)
            unloaded = state.unloaded if state is not None else ()
            fields: dict[str, Any] = {}
            for one in dataclasses.fields(value):
                if one.name in unloaded:
                    continue
                try:
                    fields[one.name] = json_values(getattr(value, one.name), within)
                except RelationNotResolved:
                    continue
                except Exception as error:
                    fields[one.name] = f"<{type(error).__name__}>"
            return fields
        if isinstance(value, Mapping):
            return {str(key): json_values(one, within) for key, one in value.items()}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [json_values(one, within) for one in value]
        return _ADDRESS.sub("", str(value))
    except Exception:
        return f"<{type(value).__name__}>"


def _hiding(written: Any, hidden: frozenset[str]) -> Any:
    """JSON values with every value under a name of `hidden` replaced, at any depth."""
    if isinstance(written, dict):
        return {
            key: HIDDEN if key in hidden else _hiding(one, hidden)
            for key, one in written.items()
        }
    if isinstance(written, list):
        return [_hiding(one, hidden) for one in written]
    return written


def _names_by_position(function: Callable[..., Any]) -> list[str]:
    """The name of each argument `function` takes by position — none when it does not say."""
    try:
        return list(inspect.signature(function).parameters)
    except (TypeError, ValueError):
        return []


_NOT_FORWARDED = frozenset(
    {
        "__new__",
        "__init__",
        "__del__",
        "__call__",
        "__class__",
        "__init_subclass__",
        "__getattribute__",
        "__getattr__",
        "__setattr__",
        "__delattr__",
        "__reduce__",
        "__reduce_ex__",
        "__getstate__",
        "__setstate__",
        "__subclasshook__",
        "__class_getitem__",
        "__annotate__",
        "__annotate_func__",
    }
)
"""What Python asks of a class to build, copy or read its objects — the recorder's own."""


def _forwarded(method: str) -> Callable[..., Any]:
    """The special method `method`, asked of the dependency."""

    def asked(self: "WatchedDependency", *args: Any, **kwargs: Any) -> Any:
        return self._itself(getattr(self._dependency, method)(*args, **kwargs))

    return asked


class WatchedDependency:
    """A dependency whose every call is recorded on the step that made it — the dependency
    itself to every other use: its attributes are read and set on it, `isinstance` answers for
    it, and `with`, `[]`, `len`, a loop work when they work on it."""

    def __new__(
        cls, dependency: Any, name: str, hidden: frozenset[str] = frozenset()
    ) -> "WatchedDependency":
        """A subclass with the special methods of `dependency`'s type: Python looks those up on
        the type, never through `__getattr__`."""
        kind = type(dependency)
        special = {
            method: _forwarded(method)
            for method in dir(kind)
            if method.startswith("__")
            and method not in _NOT_FORWARDED
            and callable(getattr(kind, method))
            and getattr(kind, method) is not getattr(object, method, None)
        }
        return object.__new__(type(cls.__name__, (cls,), special))

    def __init__(
        self, dependency: Any, name: str, hidden: frozenset[str] = frozenset()
    ) -> None:
        for attribute, value in (
            ("_dependency", dependency),
            ("_name", name),
            ("_hidden", hidden),
            ("_recorders", WeakSet()),
        ):
            object.__setattr__(self, attribute, value)

    @property
    def __class__(self) -> type:  # type: ignore[override]
        return type(self._dependency)

    def _itself(self, answered: Any) -> Any:
        """`answered`, or this recorder when the dependency answered itself — `with gateway as
        opened`, a method that is chained — so what follows is recorded too."""
        return self if answered is self._dependency else answered

    def _arguments(
        self, function: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> dict[str, Any]:
        """What `function` is called with, as JSON values, without what the service hides."""
        written = _hiding(json_values(kwargs), self._hidden)
        if not args:
            return written
        by_position = _hiding(json_values(args), self._hidden)
        if self._hidden:
            for position, name in enumerate(_names_by_position(function)[: len(args)]):
                if name in self._hidden:
                    by_position[position] = HIDDEN
        return {"args": by_position, **written}

    def _answered(self, calls: Sequence[FlowCall], answered: Any) -> Any:
        """`answered` written on each recorded call, and handed on."""
        if calls:
            written = (
                f"<{type(answered).__name__}>"
                if answered is self._dependency
                else _hiding(json_values(answered), self._hidden)
            )
            for call in calls:
                call.answer = written
        return self._itself(answered)

    def _failed(self, calls: Sequence[FlowCall], error: BaseException) -> None:
        """The error a call raised, written on each recorded call."""
        for call in calls:
            call.failure = f"{type(error).__name__}: {json_values(error)}"

    def _recorded(self, method: str, function: Callable[..., Any]) -> Callable[..., Any]:
        """`function`, recording each call as `method` before it runs, and what it answered or
        raised once it ends — an `async` one, once it is awaited."""

        async def awaited(running: Coroutine[Any, Any, Any], calls: list[FlowCall]) -> Any:
            try:
                answered = await running
            except BaseException as error:
                self._failed(calls, error)
                raise
            return self._answered(calls, answered)

        @functools.wraps(function, updated=())
        def called(*args: Any, **kwargs: Any) -> Any:
            arguments = self._arguments(function, args, kwargs)
            calls = [
                call
                for recorder in list(self._recorders)
                if (call := recorder.called(self._name, method, arguments)) is not None
            ]
            try:
                answered = function(*args, **kwargs)
            except BaseException as error:
                self._failed(calls, error)
                raise
            if inspect.iscoroutine(answered):
                return awaited(answered, calls)
            return self._answered(calls, answered)

        return called

    def __getattr__(self, attribute: str) -> Any:
        found = getattr(self._dependency, attribute)
        # A class it carries — `except gateway.Declined` — is used as the class it is.
        if callable(found) and not isinstance(found, type) and not attribute.startswith("_"):
            return self._recorded(attribute, found)
        return found

    def __setattr__(self, attribute: str, value: Any) -> None:
        setattr(self._dependency, attribute, value)

    def __delattr__(self, attribute: str) -> None:
        delattr(self._dependency, attribute)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._recorded("call", self._dependency)(*args, **kwargs)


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

    def watch(self, *dependencies: str, hide: Sequence[str] = ()) -> None:
        """Record every call made on these dependencies of the bus — by the name each was
        added under — on the step that made it. `hide` names the arguments and the fields, at
        any depth, whose values the flow does not show.

            exposure.watch("identity_provider", hide=["password"])
                ->  FlowCall("identity_provider", "login", {"args": ["ana", "<hidden>"]})
        """
        self.watched.extend(dependencies)
        for name in dependencies:
            self.hidden[name] = self.hidden.get(name, frozenset()) | frozenset(hide)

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

    def record(self, entity: str, identity: str) -> Any:
        """The record `entity` `identity` as the bus's repository reads it — `None` when there
        is none; refused, naming what is readable, for an entity not exposed."""
        if entity not in self.readable:
            raise exceptions.NotExposed(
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
