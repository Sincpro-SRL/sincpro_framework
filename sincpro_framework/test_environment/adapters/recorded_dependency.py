"""A dependency of a bounded context as a test sees it: the dependency itself to the use cases, every
call on it recorded on the execution that made it, and a `MonkeyPatch` in its place when a test
applies one.

    recorded = RecordedDependency(gateway, "payment_gateway", patches, frozenset({"card"}))
    billing.add_dependency("payment_gateway", recorded, replaces=gateway)
    recorded.charge(100, card="4111…")
        ->  what the gateway answers
            RecordedCall("payment_gateway", "charge", {"args": [100], "card": "<hidden>"})

Context: a proxy in the sense of the pattern. The use cases are not written for tests and do not
know of it: the dependency they are given by its name is this one.
"""

import functools
import inspect
from collections.abc import Callable, Coroutine, Sequence
from typing import Any
from weakref import WeakSet

from sincpro_framework.test_environment.domain.json_values import json_values
from sincpro_framework.test_environment.domain.recorded_executions import RecordedCall

HIDDEN = "<hidden>"
"""What is written in place of a value the service hides from its executions."""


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

    def asked(self: "RecordedDependency", *args: Any, **kwargs: Any) -> Any:
        return self._itself(getattr(self._dependency, method)(*args, **kwargs))

    return asked


class RecordedDependency:
    """A dependency whose every call is recorded on the execution that made it — the dependency
    itself to every other use: its attributes are read and set on it, `isinstance` answers for
    it, and `with`, `[]`, `len`, a loop work when they work on it."""

    def __new__(
        cls, dependency: Any, name: str, patches: Any, hidden: frozenset[str] = frozenset()
    ) -> "RecordedDependency":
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
        self, dependency: Any, name: str, patches: Any, hidden: frozenset[str] = frozenset()
    ) -> None:
        for attribute, value in (
            ("_dependency", dependency),
            ("_name", name),
            ("_hidden", hidden),
            ("_recorders", WeakSet()),
            ("_patches", patches),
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

    def _answered(self, calls: Sequence[RecordedCall], answered: Any) -> Any:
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

    def _failed(self, calls: Sequence[RecordedCall], error: BaseException) -> None:
        """The error a call raised, written on each recorded call."""
        for call in calls:
            call.failure = f"{type(error).__name__}: {json_values(error)}"

    def _recorded(self, method: str, function: Callable[..., Any]) -> Callable[..., Any]:
        """`function`, recording each call as `method` before it runs, and what it answered or
        raised once it ends — an `async` one, once it is awaited. A patch of `method`
        runs in its place."""

        async def awaited(
            running: Coroutine[Any, Any, Any], calls: list[RecordedCall]
        ) -> Any:
            try:
                answered = await running
            except BaseException as error:
                self._failed(calls, error)
                raise
            return self._answered(calls, answered)

        async def settled(running: Coroutine[Any, Any, Any]) -> Any:
            return self._itself(await running)

        @functools.wraps(function, updated=())
        def called(*args: Any, **kwargs: Any) -> Any:
            recorders = [
                one for one in list(self._recorders) if one.is_recording_this_execution()
            ]
            patch = self._patches.next_of(method)
            if not recorders and patch is None:
                answered = function(*args, **kwargs)
                if inspect.iscoroutine(answered):
                    return settled(answered)
                return self._itself(answered)
            arguments = self._arguments(function, args, kwargs)
            calls = [
                call
                for recorder in recorders
                if (call := recorder.called(self._name, method, arguments)) is not None
            ]
            running = function
            if patch is not None:
                running = patch.standing_for(function)
                for call in calls:
                    call.was_monkey_patched = True
            try:
                answered = running(*args, **kwargs)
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
