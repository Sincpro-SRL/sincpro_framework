"""`MonkeyPatching`: what a patched method does, decided on each call and for one test run alone.

    patching = MonkeyPatching(storage, introspection, configuration, current_test_run)
    patching.apply(test_run_id, reference, RaiseError(ErrorKind.TIMEOUT), …)
    patching.of_dependency(description).next_of("charge_payment")
        ->  what runs in its place, or None: the method itself

Context: which test run a call is of is read from the correlation of the execution that makes it —
the identity the framework already carries over HTTP, to a queue and to another service. So a patch
applied by one test never reaches another, nor anyone else who uses the same staging.
"""

import asyncio
import inspect
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from sincpro_framework.sincpro_logger import logger
from sincpro_framework.test_environment.adapters.introspection import (
    DependencyDescription,
    DependencyIntrospection,
    MethodDescription,
)
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.configuration import (
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.domain.json_values import json_values
from sincpro_framework.test_environment.domain.monkey_patches import (
    Behavior,
    DelayResponse,
    LogCall,
    MethodReference,
    PauseCall,
    PlacedMonkeyPatch,
    PythonExpression,
    PythonFunction,
    RaiseError,
    ReturnResponse,
    SequentialBehaviors,
)
from sincpro_framework.test_environment.domain.python_expression import ParsedExpression
from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage

RESPONSE = TypeAdapter(Any)
LOOKS_EVERY = 0.02
"""Seconds between two looks at whether a paused call was resumed."""


def _first_error(error: ValidationError) -> str:
    """The first field that does not fit, by its path."""
    first = error.errors()[0]
    path = ".".join(str(one) for one in first["loc"])
    return f"{path or 'the response'}: {first['msg']}"


def _compiled(source: str) -> Any:
    try:
        return compile(source, "<monkey patch>", "exec")
    except (SyntaxError, ValueError) as error:
        raise exceptions.InvalidMonkeyPatch(f"the function is not Python: {error}") from error


def _function_of(source: str, given: Mapping[str, Callable[..., Any]]) -> Callable[..., Any]:
    """The function `replacement` that `source` defines, with `given` within its reach."""
    names: dict[str, Any] = {"__name__": "monkey_patch", **given}
    exec(_compiled(source), names)
    found = names.get("replacement")
    if not inspect.isfunction(found):
        raise exceptions.InvalidMonkeyPatch(
            "name the function replacement: def replacement(…)"
        )
    return found


def _given_as(
    parameters: Mapping[str, inspect.Parameter], arguments: Mapping[str, Any]
) -> tuple[list[Any], dict[str, Any]]:
    """The arguments of a call as a patch takes them, whichever way the caller wrote them: by
    position, so a patch may name them as it likes, and by name what the method takes only so.
    """
    by_position: list[Any] = []
    by_name: dict[str, Any] = {}
    for name, one in parameters.items():
        if one.kind is one.VAR_POSITIONAL:
            by_position += arguments.get(name, ())
        elif one.kind is one.VAR_KEYWORD:
            by_name |= arguments.get(name, {})
        elif one.kind is one.KEYWORD_ONLY:
            by_name[name] = arguments[name]
        else:
            by_position.append(arguments[name])
    return by_position, by_name


def _single(behavior: Behavior, number: int) -> Any:
    """What the call `number`, from one, does."""
    if isinstance(behavior, SequentialBehaviors):
        return behavior.behaviors[min(number, len(behavior.behaviors)) - 1]
    return behavior


@dataclass
class PatchedCall:
    """What one call of a patched method does."""

    patching: "MonkeyPatching"
    test_run_id: str
    method: MethodDescription
    behavior: Any
    replacement: Callable[..., Any] | None

    def _waits(self) -> Any:
        """The seconds to wait before it answers, one wait after the other."""
        if isinstance(self.behavior, DelayResponse):
            yield self.behavior.seconds
        if isinstance(self.behavior, PauseCall):
            yield from self.patching.waits_until_resumed(self.test_run_id, self.behavior)

    def _raise(self, name: str, message: str = "") -> None:
        raise self.patching.error(self.method.reference, name, message)

    def _write_log(self, message: str, level: str = "info") -> None:
        getattr(logger, level)(str(message), dependency_method=str(self.method.reference))

    def _logged(
        self,
        level: str,
        function: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> Any:
        """The method run, and one line with what it took and answered, or raised."""
        hidden = self.patching.configuration.sensitive_fields
        taken = inspect.signature(function).bind(*args, **kwargs).arguments
        started = time.perf_counter()

        def write(outcome: dict[str, Any]) -> None:
            milliseconds = round((time.perf_counter() - started) * 1000, 2)
            fields = _hiding({"arguments": json_values(taken), **outcome}, hidden)
            getattr(logger, level)(
                f"called {self.method.reference}",
                duration_milliseconds=milliseconds,
                **fields,
            )

        async def awaited(running: Any) -> Any:
            try:
                answered = await running
            except Exception as error:
                write({"error": f"{type(error).__name__}: {error}"})
                raise
            write({"response": json_values(answered)})
            return answered

        try:
            answered = function(*args, **kwargs)
        except Exception as error:
            write({"error": f"{type(error).__name__}: {error}"})
            raise
        if inspect.isawaitable(answered):
            return awaited(answered)
        write({"response": json_values(answered)})
        return answered

    def _answered(
        self, function: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> Any:
        """What the behavior answers, before it is read as what the method declares."""
        if self.replacement is not None:
            return self.replacement(*args, **kwargs)
        given = {
            "raise_error": self._raise,
            "write_log": self._write_log,
            "call_original": lambda: function(*args, **kwargs),
        }
        match self.behavior:
            case ReturnResponse(response=response):
                return response
            case RaiseError(error=error, message=message):
                return self._raise(str(error), message)
            case LogCall(level=level):
                return self._logged(level.value, function, args, kwargs)
            case PythonExpression(source=source):
                parsed = ParsedExpression.parse(source)
                taken = inspect.signature(function).bind(*args, **kwargs)
                taken.apply_defaults()
                by_position = zip(parsed.parameters, taken.arguments.values(), strict=False)
                return parsed.evaluate(dict(by_position), given)
            case PythonFunction(source=source):
                self.patching.refuse_whole_functions()
                taken = inspect.signature(function).bind(*args, **kwargs)
                taken.apply_defaults()
                by_place, by_name = _given_as(self.method.parameters, taken.arguments)
                return _function_of(source, given)(*by_place, **by_name)
            case _:
                return function(*args, **kwargs)

    def _as_declared(self, answered: Any) -> Any:
        """`answered` as the object the method says it answers; refused, naming the field, when it
        is another thing — and said in the report too, for the application may hide the error.
        """
        if self.behavior is not None and not isinstance(
            self.behavior, (ReturnResponse, PythonExpression, PythonFunction)
        ):
            return answered
        try:
            return self.patching.read_response(self.method, answered)
        except exceptions.InvalidMonkeyPatch as error:
            self.patching.storage.add_problem(self.test_run_id, str(error))
            raise exceptions.MonkeyPatchResponseMismatch(str(error)) from error

    def standing_for(self, function: Callable[..., Any]) -> Callable[..., Any]:
        """What runs in place of `function` — awaited when `function` is."""

        async def awaited(*args: Any, **kwargs: Any) -> Any:
            for seconds in self._waits():
                await asyncio.sleep(seconds)
            answered = self._answered(function, args, kwargs)
            if inspect.isawaitable(answered):
                answered = await answered
            return self._as_declared(answered)

        def called(*args: Any, **kwargs: Any) -> Any:
            for seconds in self._waits():
                time.sleep(seconds)
            return self._as_declared(self._answered(function, args, kwargs))

        return awaited if self.method.is_asynchronous else called


def _hiding(value: Any, hidden: frozenset[str]) -> Any:
    if isinstance(value, dict):
        return {
            key: "<hidden>" if key in hidden else _hiding(one, hidden)
            for key, one in value.items()
        }
    if isinstance(value, list):
        return [_hiding(one, hidden) for one in value]
    return value


@dataclass
class DependencyPatches:
    """What stands for one dependency: what its wrapper asks on each call."""

    patching: "MonkeyPatching"
    dependency: DependencyDescription

    def next_of(self, method: str) -> PatchedCall | None:
        return self.patching.patched_call(self.dependency, method)


@dataclass(frozen=True)
class NativeReplacement:
    """A function of this process, forgotten with its test run or when the run could last no more."""

    test_run_id: str
    function: Callable[..., Any]
    expires_at: float


class MonkeyPatching:
    """The patches of every test run of one environment."""

    def __init__(
        self,
        storage: TestRunStorage,
        introspection: DependencyIntrospection,
        configuration: TestEnvironmentConfiguration,
        current_test_run: Callable[[], str],
    ) -> None:
        self.storage = storage
        self.introspection = introspection
        self.configuration = configuration
        self.current_test_run = current_test_run
        self._replacements: dict[str, NativeReplacement] = {}

    def of_dependency(self, dependency: DependencyDescription) -> DependencyPatches:
        return DependencyPatches(self, dependency)

    def error(self, reference: MethodReference, name: str, message: str) -> Exception:
        """The error `name` of the dependency, built; refused when it has none, or when it takes
        more than a message."""
        errors = self.introspection.of_reference(reference).errors
        if name not in errors:
            raise exceptions.InvalidMonkeyPatch(
                f"{reference.dependency} raises no {name!r}: it raises {', '.join(errors)}. Add "
                "another in TestEnvironmentConfiguration.dependency_errors"
            )
        try:
            return errors[name](message or f"{name}, raised by a monkey patch")
        except TypeError as error:
            raise exceptions.InvalidMonkeyPatch(
                f"{name} takes more than a message ({error}): add to dependency_errors a function "
                "that builds it"
            ) from error

    def read_response(self, method: MethodDescription, answered: Any) -> Any:
        """`answered` as what `method` declares; as it is when it declares nothing JSON knows."""
        adapter = method.response_adapter
        if adapter is None:
            return answered
        declared = method.response
        if isinstance(declared, type) and isinstance(answered, declared):
            return answered
        try:
            return adapter.validate_python(answered)
        except ValidationError as error:
            raise exceptions.InvalidMonkeyPatch(
                f"the patch of {method.reference} does not answer what the method declares — "
                f"{_first_error(error)}"
            ) from error

    def _check_parameters(self, method: MethodDescription, parameters: list[str]) -> None:
        if len(parameters) != len(method.parameters):
            raise exceptions.InvalidMonkeyPatch(
                f"{method.reference} takes ({', '.join(method.parameters)}) and the patch takes "
                f"({', '.join(parameters)})"
            )

    def _forget_replacements(self, test_run_id: str = "") -> None:
        """Those of a test run, and those of any that could last no more."""
        now = time.monotonic()
        self._replacements = {
            patch_id: one
            for patch_id, one in self._replacements.items()
            if one.test_run_id != test_run_id and one.expires_at > now
        }

    def refuse_whole_functions(self) -> None:
        """Each process by its own configuration, whoever applied the patch."""
        if not self.configuration.allows_python_functions:
            raise exceptions.InvalidMonkeyPatch(
                "this environment runs no whole Python function: declare "
                "allows_python_functions, on local or ci alone, or write a PythonExpression"
            )

    def _checked(self, method: MethodDescription, behavior: Any) -> Any:
        """`behavior` ready to be kept: refused now, not on the first call, when it cannot work.

        1. A response is what the method declares, written as JSON.
        2. An error is one the dependency raises.
        3. An expression is known node by node, a function is allowed, and both take what the
           method takes.
        Final: a sequence is checked one by one.
        """
        match behavior:
            case ReturnResponse(response=response):
                read = self.read_response(method, response)
                adapter = method.response_adapter or RESPONSE
                try:
                    return replace(behavior, response=adapter.dump_python(read, mode="json"))
                except Exception as error:
                    raise exceptions.InvalidMonkeyPatch(
                        f"{type(response).__name__} cannot be kept as JSON ({error}): use "
                        "replacement=, a function of this process"
                    ) from error
            case RaiseError(error=name, message=message):
                self.error(method.reference, str(name), message)
                return replace(behavior, error=str(name))
            case PythonExpression(source=source):
                self._check_parameters(method, ParsedExpression.parse(source).parameters)
            case PythonFunction(source=source):
                self.refuse_whole_functions()
                taken = inspect.signature(_function_of(source, {}))
                self._check_parameters(method, list(taken.parameters))
                by_position, by_name = _given_as(
                    method.parameters,
                    {
                        name: None
                        for name, one in method.parameters.items()
                        if one.kind not in (one.VAR_POSITIONAL, one.VAR_KEYWORD)
                    },
                )
                try:
                    taken.bind(*by_position, **by_name)
                except TypeError as error:
                    raise exceptions.InvalidMonkeyPatch(
                        f"the patch is not called as {method.reference} is: {error}"
                    ) from error
            case SequentialBehaviors(behaviors=behaviors):
                if not behaviors:
                    raise exceptions.InvalidMonkeyPatch("a sequence has one behavior or more")
                return replace(
                    behavior, behaviors=[self._checked(method, one) for one in behaviors]
                )
            case _:
                pass
        return behavior

    def apply(
        self,
        test_run_id: str,
        reference: MethodReference,
        behavior: Behavior | None,
        replacement: Callable[..., Any] | None,
        maximum_calls: int | None,
        must_be_used: bool,
        applied_by: str,
        outage: str = "",
    ) -> None:
        """Patch a method for a test run, from the next call on; refused, saying why, when it could
        not work. It takes the place of the patch the method had."""
        self.storage.test_run(test_run_id)
        method = self.introspection.method(reference)
        if reference.bounded_context == "additional":
            raise exceptions.InvalidMonkeyPatch(
                f"{reference.dependency} is given to no use case, so nothing calls it: register "
                "it with add_dependency to patch it"
            )
        if (behavior is None) == (replacement is None):
            raise exceptions.InvalidMonkeyPatch("a patch has a behavior or a replacement")
        if maximum_calls is not None and maximum_calls < 1:
            raise exceptions.InvalidMonkeyPatch("maximum_calls is one or more")
        patch = PlacedMonkeyPatch(
            patch_id=uuid4().hex,
            reference=method.reference,
            behavior=None if behavior is None else self._checked(method, behavior),
            maximum_calls=maximum_calls,
            must_be_used=must_be_used,
            applied_by=applied_by,
            applied_at=datetime.now(UTC).isoformat(),
            outage=outage,
        )
        if replacement is not None:
            self._forget_replacements()
            expires_at = time.monotonic() + self.storage.duration.total_seconds()
            self._replacements[patch.patch_id] = NativeReplacement(
                test_run_id, replacement, expires_at
            )
        self.storage.place(test_run_id, patch)
        logger.info(
            f"monkey patch applied: {reference} {patch.described}",
            test_run_id=test_run_id,
            applied_by=applied_by,
        )

    def apply_outage(
        self,
        test_run_id: str,
        references: list[MethodReference],
        failure: RaiseError,
        applied_by: str,
    ) -> None:
        """Every method of `references` raises `failure`; refused whole, before any of them does, when
        one of their dependencies does not raise it."""
        if not references:
            raise exceptions.InvalidMonkeyPatch(
                "an outage is of environment.proxy.dependencies.<bounded_context>, or of one "
                "dependency of it: there is no dependency in what was given"
            )
        for one in references:
            self.error(one, str(failure.error), failure.message)
        down = sorted({self.introspection.of_reference(one).name for one in references})
        for one in references:
            self.apply(
                test_run_id, one, failure, None, None, False, applied_by, ", ".join(down)
            )

    def unmet_outages(self, test_run_id: str) -> list[str]:
        """What went down and nothing called."""
        calls: dict[str, int] = {}
        for one in self.storage.applied(test_run_id):
            if one.outage:
                counted = self.storage.patched_calls(test_run_id, one)
                calls[one.outage] = calls.get(one.outage, 0) + counted
        return [outage for outage, number in calls.items() if number == 0]

    def patched_call(
        self, dependency: DependencyDescription, name: str
    ) -> PatchedCall | None:
        """What this call does instead of the method's own; `None`, the method itself."""
        test_run_id = self.current_test_run()
        method = dependency.methods.get(name)
        if not test_run_id or method is None:
            return None
        patch = self.storage.placed(test_run_id, method.reference)
        if patch is None:
            return None
        number = self.storage.count_patched_call(test_run_id, patch.patch_id)
        if patch.maximum_calls is not None and number > patch.maximum_calls:
            return None
        if patch.behavior is None:
            replacement = self._replacements.get(patch.patch_id)
            if replacement is None:
                self.storage.add_problem(
                    test_run_id,
                    f"{patch.reference} was called in another process than the one its "
                    "replacement was given to: use a behavior, which every process reads",
                )
                return None
            return PatchedCall(self, test_run_id, method, None, replacement.function)
        return PatchedCall(self, test_run_id, method, _single(patch.behavior, number), None)

    def waits_until_resumed(self, test_run_id: str, pause: PauseCall) -> Any:
        """The seconds to wait, look by look, until the test resumes the call; raises when it
        does not in time."""
        self.storage.mark(test_run_id, f"paused:{pause.pause_name}")
        deadline = time.monotonic() + pause.maximum_seconds
        while not self.storage.is_marked(test_run_id, f"resumed:{pause.pause_name}"):
            if time.monotonic() > deadline:
                problem = (
                    f"the call paused as {pause.pause_name!r} was not resumed within "
                    f"{pause.maximum_seconds} s"
                )
                self.storage.add_problem(test_run_id, problem)
                raise exceptions.PauseExpired(problem)
            yield LOOKS_EVERY

    def remove(self, test_run_id: str) -> None:
        """Every method back to its own. A replacement is forgotten with its patch."""
        self._forget_replacements(test_run_id)
        self.storage.remove_patches(test_run_id)
