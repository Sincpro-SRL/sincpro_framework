"""`PublishedBoundedContext`: what tests may ask of a running service, published as a bounded
context of its own.

    published = PublishedBoundedContext("payments")             the bounded context `payments_testing`
    published.publish_function("environment", check_readiness)  its arguments and its answer, typed
    published.app()                                             its operations over HTTP, as JSON
    published.contract()                                        what a Python or TypeScript client
                                                                is generated from

Context: every operation is one typed function — what the environment does, a
dataset, a method of a dependency — turned into a Command and a Feature. So the framework's own gateway,
its client contract and its client generators serve the tests as they serve the application:
there is no second protocol and no second generator. The bounded context is the tests' own; the
service's are not changed and publish nothing of this.

An operation has a place, its `group` and its `member`, that the contract carries and a generated
client keeps: `environment/start_test_run`. Every one is a POST whose body is
its arguments as JSON — one shape for an argument of any type.
"""

import inspect
from collections.abc import Callable, Mapping
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import PydanticSchemaGenerationError, create_model

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.common.naming import pascal
from sincpro_framework.entrypoints import RestGateway, client_contracts, rest
from sincpro_framework.entrypoints.entrypoint.client_contract import with_version
from sincpro_framework.exceptions import ClientError
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.json_values import json_values
from sincpro_framework.test_environment.infrastructure.carried import (
    carried_as_json,
    written_as_json,
)

type Arguments = Mapping[str, tuple[Any, Any]]
"""Each argument of an operation by its name: its type and its default, `...` when it has none."""


def _signature(function: Callable[..., Any]) -> tuple[Arguments, Any]:
    """What `function` takes and what it answers, by its annotations — `Any` for what has
    none; refused for one that is awaited, or that takes what has no name."""
    if inspect.iscoroutinefunction(function):
        raise exceptions.ProgrammingError(
            f"{function.__name__} is async, and the test environment has no loop of the service's to "
            "await it on: write it as a function that answers"
        )
    try:
        signature = inspect.signature(function, eval_str=True)
    except NameError as error:
        raise exceptions.ProgrammingError(
            f"{function.__name__} is annotated with a type its module does not import while it "
            f"runs: {error}. Import it outside `if TYPE_CHECKING:`"
        ) from error
    named = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    if any(one.kind not in named for one in signature.parameters.values()):
        raise exceptions.ProgrammingError(
            f"{function.__name__} takes *args, **kwargs or an argument by position only: name "
            "each argument, so a client generated for a test gives it"
        )
    taken = {
        name: (
            Any if one.annotation is one.empty else one.annotation,
            ... if one.default is one.empty else one.default,
        )
        for name, one in signature.parameters.items()
    }
    unknown = signature.return_annotation is signature.empty
    return taken, Any if unknown else signature.return_annotation


def _definitions_in(schema: Any, definitions: Mapping[str, Any], found: set[str]) -> None:
    """Every definition `schema` reaches, by name, added to `found`."""
    if isinstance(schema, list):
        for one in schema:
            _definitions_in(one, definitions, found)
    if not isinstance(schema, dict):
        return
    name = str(schema.get("$ref", "")).removeprefix("#/$defs/")
    if name in definitions and name not in found:
        found.add(name)
        _definitions_in(definitions[name], definitions, found)
    for one in schema.values():
        _definitions_in(one, definitions, found)


def _say_what_is_always_answered(contract: dict[str, Any]) -> None:
    """Every field of what is only answered, required: a default is written like any other value,
    so a client never asks whether `execution.sql_statements` is there. What a test may send keeps its own.
    """
    definitions = contract["$defs"]
    sent: set[str] = set()
    answered: set[str] = set()
    for operation in contract["operations"].values():
        _definitions_in(operation["input"], definitions, sent)
        _definitions_in(operation["output"], definitions, answered)
    answers = [operation["output"] or {} for operation in contract["operations"].values()]
    for schema in [*answers, *(definitions[name] for name in sorted(answered - sent))]:
        if "properties" in schema:
            schema["required"] = list(schema["properties"])


def _command(name: str, arguments: Arguments, description: str) -> type[DataTransferObject]:
    """The Command `name`, with a field per argument; refused when JSON cannot carry one."""
    fields: dict[str, Any] = dict(arguments)
    try:
        return create_model(name, __base__=DataTransferObject, __doc__=description, **fields)
    except PydanticSchemaGenerationError as error:
        raise exceptions.ProgrammingError(
            f"{name} takes an argument that cannot be sent as JSON: {error}"
        ) from error


def _written(run: Callable[..., Any], answer: Any, is_json: bool) -> Callable[..., Any]:
    """`run`, what it answers ready for the gateway: as it is when `answer` types it, value by
    value when `answer` says nothing of what it holds, untouched when it is JSON already."""
    if is_json:
        return lambda **given: JSONResponse(run(**given))
    if answer is Any or answer in (dict, Mapping) or answer == dict[str, Any]:
        return lambda **given: json_values(run(**given))
    return run


def _then(run: Callable[..., Any], write: Callable[[Any], Any]) -> Callable[..., Any]:
    """`run`, what it answers handed to `write`."""
    return lambda **given: write(run(**given))


def _handler(
    name: str,
    command: type[DataTransferObject],
    run: Callable[..., Any],
    answer: Any,
    description: str,
) -> type[Feature]:
    """The Feature that runs `run` with the arguments the test sent, and only with those. An error
    of the caller's kind goes as it is; any other is told with its type and its message, which the
    test needs to know what failed."""

    def execute(self: Feature, dto: DataTransferObject) -> Any:
        given = {one: getattr(dto, one) for one in dto.model_fields_set}
        try:
            return run(**given)
        except ClientError:
            raise
        except Exception as error:
            raise exceptions.OperationRaised(f"{type(error).__name__}: {error}") from error

    execute.__annotations__ = {"dto": command, "return": answer}
    return type(f"Run{name}", (Feature,), {"execute": execute, "__doc__": description})


class PublishedBoundedContext:
    """The bounded context a test environment publishes."""

    __test__ = False

    def __init__(self, service: str) -> None:
        self.bounded_context: BoundedContext[Any] = BoundedContext(
            f"{service}_testing", log_after_execution=False
        )
        self._places: dict[str, tuple[str, str]] = {}
        self._gateway: RestGateway | None = None

    def publish(
        self,
        group: str,
        member: str,
        run: Callable[..., Any],
        arguments: Arguments,
        answer: Any,
        description: str = "",
        is_json: bool = False,
    ) -> None:
        """Publish `run` as the operation `member` of `group`, called with the arguments the test
        sent and only with those. An empty `group` is an operation of the context itself. What
        `run` answers is written as it is when `is_json` says it is JSON already.

        1. Two operations of one place are refused.
        2. Its Command, from `arguments`, and its Feature, which answers `answer` — bytes, in
           either, as base64 text (`carried_as_json`).
        Final: it is on the bus, reached by a POST, its place noted for the contract.
        """
        name = pascal(f"{group}_{member}")
        identity = f"{self.bounded_context.name}.{name}"
        if identity in self._places:
            raise exceptions.ProgrammingError(
                f"two operations of the test environment are {group}.{member}: name one otherwise"
            )
        if not is_json and (writing := written_as_json(answer)) is not None:
            answer, write = writing
            run = _then(run, write)
        sent = {
            one: (carried_as_json(kind), start) for one, (kind, start) in arguments.items()
        }
        command = _command(name, sent, description)
        handler = _handler(name, command, _written(run, answer, is_json), answer, description)
        path = f"/{group}/{member}" if group else f"/{member}"
        self.bounded_context.feature(command)(rest.post(path)(handler))
        self._places[identity] = (group, member)

    def publish_function(
        self, group: str, function: Callable[..., Any], run: Callable[..., Any] | None = None
    ) -> None:
        """Publish `function` under its own name, with its arguments, its answer and its
        docstring; `run`, when given, is what runs in its place."""
        arguments, answer = _signature(function)
        self.publish(
            group,
            function.__name__,
            run or function,
            arguments,
            answer,
            inspect.getdoc(function)
            or f"{function.__name__.replace('_', ' ').capitalize()}.",
        )

    @property
    def gateway(self) -> RestGateway:
        """The gateway of the context, built once everything is published."""
        if self._gateway is None:
            self._gateway = RestGateway(
                [self.bounded_context], title=self.bounded_context.name
            )
        return self._gateway

    def contract(self) -> dict[str, Any]:
        """The client contract of the context, each operation with its place."""
        contract = client_contracts(self.gateway)[self.bounded_context.name]
        _say_what_is_always_answered(contract)
        for identity, (group, member) in self._places.items():
            contract["operations"][identity].update(group=group, member=member)
        return with_version(contract)

    def app(self) -> Any:
        """The operations over HTTP: an ASGI application, with its documentation at `/docs`."""
        return self.gateway.app(
            metrics_path=None, ready_path=None, contract_path=None, changes_path=None
        )
