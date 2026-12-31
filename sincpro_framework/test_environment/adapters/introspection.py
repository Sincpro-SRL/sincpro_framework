"""What a test sees of the application: each dependency its bounded contexts register, by context
and name, with its methods, their types and the errors it raises.

    found = DependencyIntrospection(configuration)
    found.dependencies["payments.payment_gateway"].methods["charge_payment"].response  ->  ChargeResponse
    found.by_bounded_context["payments"]["payment_gateway"]                          ->  the same one
    found.reference_of(gateway.charge_payment)   ->  payments.payment_gateway.charge_payment
    found.untyped_methods()                      ->  what stops a client from being generated

Context: there is one mechanism for everything registered with `add_dependency` — a repository, a
bucket, a queue, a bank —: nothing here knows what a dependency is for.
"""

import inspect
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, TypeAdapter

from sincpro_framework.common.naming import snake, type_name
from sincpro_framework.test_environment.adapters.recorded_dependency import RecordedDependency
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.configuration import (
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.domain.monkey_patches import (
    ErrorKind,
    MethodReference,
)
from sincpro_framework.test_environment.infrastructure.carried import carried_as_json

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext

ERRORS_OF_ANY_DEPENDENCY: dict[str, Callable[[str], Exception]] = {
    ErrorKind.TIMEOUT.value: TimeoutError,
    ErrorKind.CONNECTION_ERROR.value: ConnectionError,
    ErrorKind.UNEXPECTED_ERROR.value: RuntimeError,
}
PLAIN_VALUES = (str, bytes, int, float, bool, type(None), dict, list, tuple, set, frozenset)
ADDITIONAL = "additional"
"""The bounded context said of what none registers."""


@dataclass(frozen=True)
class MethodDescription:
    """One method of a dependency."""

    reference: MethodReference
    function: Callable[..., Any]
    parameters: dict[str, inspect.Parameter]
    response: Any
    """What it says it answers — `Any` when it does not say."""
    is_asynchronous: bool
    missing_types: list[str]
    not_transferable: str = ""
    """Why no client outside the process can call it — empty when one can."""

    @property
    def response_adapter(self) -> TypeAdapter[Any] | None:
        """What reads an answer sent as JSON; `None` when no JSON describes it."""
        if self.response is Any:
            return None
        try:
            adapter = TypeAdapter(carried_as_json(self.response))
            adapter.json_schema()
        except Exception:
            return None
        return adapter


@dataclass
class DependencyDescription:
    """One dependency, under the name a test reads it by: `payments.payment_gateway`; without a
    context for an additional one."""

    name: str
    bounded_context: str
    registered_name: str
    instance: Any
    methods: dict[str, MethodDescription] = field(default_factory=dict)
    errors: dict[str, Callable[[str], Exception]] = field(default_factory=dict)
    """The errors a patch may raise, by name: those every dependency has, those its own module
    defines and those the configuration adds."""


def _itself(instance: Any) -> Any:
    """The dependency under its wrapper."""
    if isinstance(type(instance), type) and issubclass(type(instance), RecordedDependency):
        return object.__getattribute__(instance, "_dependency")
    return instance


def is_wrappable(instance: Any) -> bool:
    """Whether its calls can be recorded and patched: not a plain value, a class, a bounded context
    — whose executions are recorded already — nor what SQLAlchemy asks for by its exact type.
    """
    from sincpro_framework.bounded_context import BoundedContext

    found = _itself(instance)
    return not (
        isinstance(found, (*PLAIN_VALUES, type, BoundedContext))
        or type(found).__module__.partition(".")[0] == "sqlalchemy"
    )


def _is_of_the_project(function: Callable[..., Any]) -> bool:
    """Whether the project wrote it: what a library leaves untyped is not its mistake."""
    package = str(getattr(function, "__module__", "") or "").partition(".")[0]
    path = getattr(getattr(function, "__code__", None), "co_filename", "")
    return not (
        inspect.isbuiltin(function)
        or package == "sincpro_framework"
        or package in sys.stdlib_module_names
        or "site-packages" in path
    )


def _why_not_transferable(parameters: dict[str, inspect.Parameter], response: Any) -> str:
    """Context: a client is written with this text and compared with it later, so it is the same
    on every Python and in every process."""
    for one in parameters.values():
        named = one.replace(annotation=one.empty, default=one.empty)
        written = f"{named}: {type_name(one.annotation)}"
        if one.kind in (one.VAR_POSITIONAL, one.VAR_KEYWORD, one.POSITIONAL_ONLY):
            return f"it takes {written}, which has no name of its own"
        try:
            TypeAdapter(carried_as_json(one.annotation)).json_schema()
        except Exception:
            return f"no JSON describes its argument {written}"
    try:
        TypeAdapter(carried_as_json(response)).json_schema(mode="serialization")
    except Exception:
        return f"no JSON describes what it answers: {type_name(response)}"
    return ""


def first_paragraph(function: Callable[..., Any]) -> str:
    """What a method says it does, without its details."""
    return (inspect.getdoc(function) or "").partition("\n\n")[0]


def describe_method(
    reference: MethodReference, function: Callable[..., Any]
) -> MethodDescription | None:
    """`function` with its types read; `None` when Python cannot say what it takes."""
    not_read = ""
    try:
        signature = inspect.signature(function, eval_str=True)
    except NameError as error:
        signature = inspect.signature(function)
        not_read = f"{error}: import the type outside `if TYPE_CHECKING:`"
    except (TypeError, ValueError):
        return None
    parameters = dict(signature.parameters)
    missing = [
        f"argument {name}" for name, one in parameters.items() if one.annotation is one.empty
    ]
    response: Any = signature.return_annotation
    if response is signature.empty:
        missing.append("response")
        response = Any
    if not_read:
        missing.append(not_read)
        response = Any
    if not _is_of_the_project(function):
        open_ended = [name for name, one in parameters.items() if one.annotation is Any]
        why = f"a library leaves it untyped: {', '.join(missing)}" if missing else ""
        if open_ended:
            why = f"a library takes any object as {', '.join(open_ended)}"
        missing = []
    else:
        why = f"it is not typed: {', '.join(missing)}" if missing else ""
    return MethodDescription(
        reference=reference,
        function=function,
        parameters=parameters,
        response=response,
        is_asynchronous=inspect.iscoroutinefunction(function),
        missing_types=missing,
        not_transferable=why or _why_not_transferable(parameters, response),
    )


def _is_of_pydantic(instance: Any, name: str) -> bool:
    """Whether a model has the method only for being one: `model_dump` says nothing of a
    dependency."""
    defined_by = next(one for one in type(instance).__mro__ if name in vars(one))
    return defined_by.__module__.partition(".")[0] in ("pydantic", "pydantic_settings")


def _methods(description: DependencyDescription) -> dict[str, MethodDescription]:
    found: dict[str, MethodDescription] = {}
    instance = description.instance
    names = [
        name
        for name in dir(type(instance))
        if not name.startswith("_")
        and not (isinstance(instance, BaseModel) and _is_of_pydantic(instance, name))
    ]
    candidates = {
        name: getattr(instance, name)
        for name in names
        if callable(inspect.getattr_static(type(instance), name, None))
        or isinstance(
            inspect.getattr_static(type(instance), name, None), (classmethod, staticmethod)
        )
    }
    if inspect.isroutine(instance):
        candidates = {"call": instance}
    elif callable(instance):
        candidates["call"] = instance.__call__
    for name, function in candidates.items():
        if isinstance(function, type):
            continue
        reference = MethodReference(
            description.bounded_context, description.registered_name, name
        )
        described = describe_method(reference, function)
        if described is not None:
            found[name] = described
    return found


def _errors(
    instance: Any, added: list[Callable[[], Exception]]
) -> dict[str, Callable[[str], Exception]]:
    """Every error a patch of `instance` may raise, by name."""
    module = sys.modules.get(type(instance).__module__)
    if inspect.isfunction(instance):
        module = sys.modules.get(instance.__module__)
    of_its_module = {
        name: one
        for name, one in vars(module or object).items()
        if isinstance(one, type) and issubclass(one, Exception) and not name.startswith("_")
    }

    def built(builder: Callable[[], Exception]) -> Callable[[str], Exception]:
        return lambda message: builder()

    of_the_configuration = {
        one.__name__: one if isinstance(one, type) else built(one) for one in added
    }
    return {**ERRORS_OF_ANY_DEPENDENCY, **of_its_module, **of_the_configuration}


def _implements(instance: Any, function: Any, name: str) -> bool:
    """Whether `function`, read from a class, is a method of `instance`."""
    wanted = getattr(function, "__func__", function)
    found = inspect.getattr_static(type(instance), name, None)
    return getattr(found, "__func__", found) is wanted


@dataclass
class PatchesInOrder:
    """What several environments of one process do to one dependency: the first that has something
    for a call decides it."""

    patches: list[Any]

    def next_of(self, method: str) -> Any:
        found = (one.next_of(method) for one in self.patches)
        return next((one for one in found if one is not None), None)


class DependencyIntrospection:
    """Every dependency of the environment, read once the application registered them."""

    def __init__(self, configuration: TestEnvironmentConfiguration) -> None:
        self.configuration = configuration
        self.dependencies: dict[str, DependencyDescription] = self._found()
        self.by_bounded_context: dict[str, dict[str, DependencyDescription]] = (
            self._by_bounded_context()
        )
        self.additional: dict[str, DependencyDescription] = {
            one.registered_name: one
            for one in self.dependencies.values()
            if one.bounded_context == ADDITIONAL
        }

    def _registered(self) -> list[tuple[str, str, Any]]:
        """Each dependency once: the first context that registers it is the one it is of."""
        seen: set[int] = set()
        found = []
        registered = [
            (bounded_context.name, name, instance)
            for bounded_context in self.configuration.bounded_contexts
            for name, instance in bounded_context.dynamic_dep_registry.items()
            if name not in self.configuration.excluded_dependencies
        ]
        added = [
            (ADDITIONAL, name, instance)
            for name, instance in self.configuration.additional_dependencies.items()
        ]
        for bounded_context, name, instance in (*registered, *added):
            itself = _itself(instance)
            if id(itself) in seen or not is_wrappable(itself):
                continue
            seen.add(id(itself))
            found.append((bounded_context, name, itself))
        return found

    def _found(self) -> dict[str, DependencyDescription]:
        """By where a test reads it: its context, in snake_case as `executions` names it, and its
        name — `payments.payment_gateway`."""
        found: dict[str, DependencyDescription] = {}
        for bounded_context, name, instance in self._registered():
            path = (
                name if bounded_context == ADDITIONAL else f"{snake(bounded_context)}.{name}"
            )
            description = DependencyDescription(path, bounded_context, name, instance)
            description.methods = _methods(description)
            description.errors = _errors(instance, self.configuration.dependency_errors)
            found[path] = description
        return found

    def _by_bounded_context(self) -> dict[str, dict[str, DependencyDescription]]:
        """What each context registers, by the names it uses: one that several share is in each."""
        described = {id(one.instance): one for one in self.dependencies.values()}
        found = {
            snake(bounded_context.name): {
                name: described[id(_itself(instance))]
                for name, instance in bounded_context.dynamic_dep_registry.items()
                if name not in self.configuration.excluded_dependencies
                and id(_itself(instance)) in described
            }
            for bounded_context in self.configuration.bounded_contexts
        }
        both = sorted(set(found) & set(self.configuration.additional_dependencies))
        if both:
            raise exceptions.InvalidConfiguration(
                f"{', '.join(both)} is a bounded context and an additional dependency: "
                "environment.proxy.dependencies reads both by name, give the second another"
            )
        return found

    def _names(self) -> str:
        return ", ".join(sorted(self.dependencies)) or "none"

    def dependency(self, name: str) -> DependencyDescription:
        if name not in self.dependencies:
            raise exceptions.InvalidMonkeyPatch(
                f"no dependency is named {name!r}: there are {self._names()}"
            )
        return self.dependencies[name]

    def of_reference(self, reference: MethodReference) -> DependencyDescription:
        for one in self.dependencies.values():
            if (one.bounded_context, one.registered_name) == (
                reference.bounded_context,
                reference.dependency,
            ):
                return one
        raise exceptions.InvalidMonkeyPatch(
            f"{reference.bounded_context} has no dependency {reference.dependency!r}: there are "
            f"{self._names()}"
        )

    def method(self, reference: MethodReference) -> MethodDescription:
        """The method a reference names; refused, listing those there are."""
        dependency = self.of_reference(reference)
        if reference.method not in dependency.methods:
            raise exceptions.InvalidMonkeyPatch(
                f"{dependency.name} has no method {reference.method!r}: it has "
                f"{', '.join(dependency.methods)}"
            )
        return dependency.methods[reference.method]

    def reference_of(self, method: Callable[..., Any]) -> MethodReference:
        """Which method this is, however it was read: from the environment, from the dependency
        itself or from its class.

        1. The wrapper of a recorded method is opened down to the bound method.
        2. A bound method is of the dependency it is bound to.
        Final: one read from a class is of the only dependency that implements it.
        """
        known = getattr(method, "reference", None)
        if isinstance(known, MethodReference):
            return known
        while not hasattr(method, "__self__") and hasattr(method, "__wrapped__"):
            method = getattr(method, "__wrapped__")  # noqa: B009
        owner, name = getattr(method, "__self__", None), getattr(method, "__name__", "")
        for one in self.dependencies.values():
            if owner is not None and one.instance is owner and name in one.methods:
                return one.methods[name].reference
            if one.instance is _itself(method):
                return one.methods["call"].reference
        implementing = [
            one
            for one in self.dependencies.values()
            if name in one.methods and _implements(one.instance, method, name)
        ]
        if len(implementing) == 1:
            return implementing[0].methods[name].reference
        if implementing:
            raise exceptions.InvalidMonkeyPatch(
                f"{name} is a method of {', '.join(one.name for one in implementing)}: read it "
                "from one of them — environment.proxy.dependencies.<bounded_context>.<name>"
            )
        raise exceptions.InvalidMonkeyPatch(
            f"{method!r} is no method of a dependency of this environment: there are {self._names()}"
        )

    def references_of(self, dependency: Any) -> list[MethodReference]:
        """Every method of a dependency, given itself; none when it is no dependency."""
        return [
            method.reference
            for one in self.dependencies.values()
            if one.instance is _itself(dependency)
            for method in one.methods.values()
        ]

    def untyped_methods(self) -> list[str]:
        """The methods of the project that do not say their types, each with what is missing."""
        return [
            f"{dependency.name}.{name}: {', '.join(method.missing_types)}"
            for dependency in self.dependencies.values()
            for name, method in dependency.methods.items()
            if method.missing_types
        ]

    def _wrapped(self, found: DependencyDescription, patches: Any) -> RecordedDependency:
        for bounded_context in self.configuration.bounded_contexts:
            for one in bounded_context.dynamic_dep_registry.values():
                if one is not found.instance and _itself(one) is found.instance:
                    return one
        return RecordedDependency(
            found.instance,
            found.name,
            patches(found),
            frozenset(self.configuration.sensitive_fields),
        )

    def wrap(self, bounded_context: "BoundedContext", recorder: Any, patches: Any) -> None:
        """Put each dependency of `context` behind its wrapper: the same one in every context
        that shares it. `patches` answers what a method does in place of its own."""
        for name, registered in list(bounded_context.dynamic_dep_registry.items()):
            itself = _itself(registered)
            found = next(
                (one for one in self.dependencies.values() if one.instance is itself), None
            )
            if found is None or name in self.configuration.excluded_dependencies:
                continue
            if registered is itself:
                wrapped = self._wrapped(found, patches)
                bounded_context.add_dependency(name, wrapped, replaces=registered)
                registered = wrapped
            else:
                before = object.__getattribute__(registered, "_patches")
                both = PatchesInOrder([patches(found), before])
                object.__setattr__(registered, "_patches", both)
            object.__getattribute__(registered, "_recorders").add(recorder)
