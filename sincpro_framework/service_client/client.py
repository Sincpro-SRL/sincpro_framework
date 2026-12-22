"""`ServiceClient`: how a generated client reaches a service over REST — the base every
`<Context>Client` stands on.

    billing = BillingClient("https://billing.qa.example.bo", {"authorization": f"Bearer {token}"})
    opened = billing.open_account(CommandOpenAccount(member_name="Ana"))    ->  ResponseOpenAccount
    billing.open_account(command, {"x-correlation-id": "registering-ana"})  headers of one call

Context: a call carries the flow it is made in — correlation, cause, tenant, trace — as every wire
of the framework does, so a use case that calls another service needs to pass nothing; a test
names its own correlation in the call's headers, which win. Only what the caller set of a Command
is sent: what it left out takes the default of the service that runs, not of the day the client
was generated.
"""

import json
from collections.abc import Collection, Mapping
from typing import Any, ClassVar
from urllib.parse import quote

from pydantic import TypeAdapter

from sincpro_framework.common.failures import Problem
from sincpro_framework.context import context_propagation, use_context
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.observability.tracing.propagation import trace_carrier
from sincpro_framework.service_client import exceptions
from sincpro_framework.sincpro_abstractions import DataTransferObject

READ_FROM_URL = frozenset({"GET", "DELETE"})
"""The methods whose route reads the fields from the URL; every other one reads the body."""

KIND_OF_STATUS = {
    400: exceptions.FailureKind.INVALID,
    401: exceptions.FailureKind.UNAUTHENTICATED,
    403: exceptions.FailureKind.PERMISSION_DENIED,
    404: exceptions.FailureKind.NOT_FOUND,
    409: exceptions.FailureKind.CONFLICT,
    422: exceptions.FailureKind.INVALID,
    429: exceptions.FailureKind.EXHAUSTED,
    502: exceptions.FailureKind.UNAVAILABLE,
    503: exceptions.FailureKind.UNAVAILABLE,
    504: exceptions.FailureKind.UNKNOWN_OUTCOME,
}
"""The kind of a failure answered by something that is not a sincpro service — a proxy, a load
balancer —, which says only its status."""


def _in_url(value: Any, as_json: bool) -> str:
    """A field as the URL carries it: a plain value as itself, any other as JSON.

    _in_url("open", False)      ->  "open"
    _in_url(True, False)        ->  "true"
    _in_url(["a", "b"], True)   ->  '["a", "b"]'
    """
    if as_json or not isinstance(value, str):
        return json.dumps(value)
    return value


def _values(command: DataTransferObject) -> dict[str, Any]:
    """What the caller set of `command`, as JSON values by their names on the wire — a criteria
    whole, since it is the framework's own and each of its parts says which one it is."""
    values = command.model_dump(mode="json", by_alias=True, exclude_unset=True)
    for name in command.model_fields_set:
        given = getattr(command, name)
        if isinstance(given, Criteria):
            wire = type(command).model_fields[name].alias or name
            values[wire] = given.model_dump(mode="json", by_alias=True)
    return values


def _problem_of(status: int, body: bytes) -> Problem:
    """What the service said of its failure — or, answered by something else on the way, the
    kind its status means and the start of its text."""
    try:
        told = json.loads(body)
        members = {name: told[name] for name in Problem.model_fields if name in told}
        disclosed = {
            name: value for name, value in told.items() if name not in Problem.model_fields
        }
        return Problem.model_validate({**members, "extensions": disclosed})
    except (ValueError, TypeError, AttributeError):
        problem = Problem.for_kind(
            KIND_OF_STATUS.get(status, exceptions.FailureKind.INTERNAL),
            f"HTTP_{status}",
            body[:500].decode("utf-8", "replace") or None,
        )
        return problem.model_copy(update={"status": status})


class ServiceClient:
    """One service, reached at its base URL."""

    contract_version: ClassVar[str] = ""
    """The version of the contract a generated client was written from."""

    def __init__(
        self,
        base_url: str = "",
        headers: Mapping[str, str] | None = None,
        http: Any = None,
    ) -> None:
        """`headers` go with every call. `http` is the client the calls are made with — an
        `httpx.Client` with the project's own timeout, authentication or certificates, or a
        Starlette `TestClient` of an app in this process —; none, and one is opened at
        `base_url`."""
        if http is None:
            try:
                import httpx  # pyright: ignore[reportMissingImports]
            except ImportError as error:
                raise ImportError(
                    "a service client needs httpx: pip install httpx"
                ) from error
            http = httpx.Client(timeout=30)
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers or {})
        self.http = http

    def _answered(self, operation: str, response: Any, answer: Any) -> Any:
        """The answer as its type; a file — an export — as its bytes; `OperationFailed` with the
        service's problem when it failed."""
        if response.status_code >= 400:
            raise exceptions.OperationFailed(
                operation, _problem_of(response.status_code, response.content)
            )
        if not response.content:
            return None
        if "json" not in response.headers.get("content-type", ""):
            return response.content
        return TypeAdapter(answer).validate_json(response.content)

    def call(
        self,
        operation: str,
        method: str,
        path: str,
        command: DataTransferObject,
        answer: Any,
        path_fields: Collection[str] = (),
        json_fields: Collection[str] = (),
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        """Run `operation` on the service with what `command` was given, and answer as `answer`.

        1. The fields the caller set, as JSON values, by their names on the wire.
        2. Those of the path put in it; the rest where the method's route reads them: the URL
           (`json_fields`, those that are no plain value, as JSON) or the body.
        3. The flow in play and its trace, the client's headers, then the call's: the last wins.
        4. Not reached: `ServiceUnavailableError`, it did not run. Sent with no answer back:
           `OutcomeUnknownError`, it may have run. Nothing is retried here.
        Final: the answer (`_answered`).
        """
        import httpx  # pyright: ignore[reportMissingImports]

        values = _values(command)
        for name in path_fields:
            if values.get(name) in (None, ""):
                raise exceptions.ProgrammingError(
                    f"{operation} needs {name}: {path} names it"
                )
            path = path.replace(
                f"{{{name}}}", quote(_in_url(values.pop(name), False), safe="")
            )
        sent: dict[str, Any] = {}
        if method in READ_FROM_URL:
            sent["params"] = {
                name: _in_url(value, name in json_fields)
                for name, value in values.items()
                if value is not None
            }
        else:
            sent["json"] = values
        carried = {
            **context_propagation.inject(use_context()),
            **trace_carrier(),
            **{name.lower(): value for name, value in self.headers.items()},
            **{name.lower(): value for name, value in (headers or {}).items()},
        }
        try:
            response = self.http.request(
                method, f"{self.base_url}{path}", headers=carried, **sent
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
            raise exceptions.ServiceUnavailableError(
                f"{operation}: {self.base_url} is not answering: {error}"
            ) from error
        except httpx.TransportError as error:
            raise exceptions.OutcomeUnknownError(
                f"{operation}: {self.base_url} took the call and did not answer: {error}"
            ) from error
        return self._answered(operation, response, answer)


class OperationGroup:
    """The operations of a generated client that go under one name — `payments.seeds` —, each
    called with its arguments by name."""

    def __init__(self, client: ServiceClient) -> None:
        self.client = client

    def run(
        self,
        operation: str,
        method: str,
        path: str,
        command: type[DataTransferObject],
        given: Mapping[str, Any],
        answer: Any,
        path_fields: Collection[str] = (),
        json_fields: Collection[str] = (),
    ) -> Any:
        """Run `operation` with the arguments `given`; one that is the Command's default was not
        given: it does not travel, and the service's own holds."""
        fields = command.model_fields
        set_by_caller = {
            name: value
            for name, value in given.items()
            if fields[name].is_required() or value != fields[name].default
        }
        return self.client.call(
            operation,
            method,
            path,
            command(**set_by_caller),
            answer,
            path_fields,
            json_fields,
        )
