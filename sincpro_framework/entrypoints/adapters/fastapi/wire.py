"""The REST wire on FastAPI (PRD_15 §2) — what `FastApiGateway` builds on: one `APIRouter` per
bounded context, one OpenAPI document for generated and hand-written routes together, the app
around them and what its routes break together.

    FastApiWire(Profile.RESOURCE).build(surface)    ->  {"billing": APIRouter(prefix="/billing")}
    fastapi_app("sincpro", "1.0.0", router, is_healthy)
    app_problems(app)                         ->  []

Context — two profiles. `resource`, the default, publishes only what a use case declares
(`@rest.post("/invoices", status=201, location="/invoices/{number}")`, PRD_14 DECLARED). `rpc`
publishes every use case (CATALOG) at `POST /{group}/{kebab(Dto)}`, a `ReadOnly` on `GET` and on
`POST` for a criteria too long for a URL — documented as RPC over HTTP, never as REST. A component
served as a resource (`@rest.resource("/orders")`) takes each route from the resource table
(`entrypoints.domain.resources`).

Validate once: a Command's body is annotated with its DTO — FastAPI validates it and hands the
instance, path fields merged into the body before that one validation; a `Query` on `GET` (or a
`DELETE`) is read by a dependency from its path and query string, its criteria as JSON, and
validated once. The route calls the bus through `bus_call` — the helper a hand-written route
uses, so the two cannot differ.
"""

import asyncio
import inspect
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ValidationError
from starlette.convertors import CONVERTOR_TYPES

from sincpro_framework.auth import AccessControl
from sincpro_framework.common import failures
from sincpro_framework.common.naming import kebab
from sincpro_framework.data_layer.caching import Idempotency
from sincpro_framework.ddd.metamodel import contract_of
from sincpro_framework.ddd.metamodel.services.contract import entities_in
from sincpro_framework.ddd.query import MEDIA_TYPES, PARQUET, Streamed
from sincpro_framework.ddd.reads.reads import Search, named_in_type, parquet_written
from sincpro_framework.entrypoints.adapters.fastapi import exceptions
from sincpro_framework.entrypoints.adapters.fastapi.calling import (
    bus_call,
    requires_idempotency_key,
)
from sincpro_framework.entrypoints.adapters.fastapi.contracts import (
    CONTRACTS,
    DEFINITIONS,
    inlined,
)
from sincpro_framework.entrypoints.adapters.fastapi.problems import (
    BODY_EXTENSION,
    INSTALLED,
    PROBLEM_JSON,
    SCHEMES_EXTENSION,
    install_problem_handlers,
    problem_response,
)
from sincpro_framework.entrypoints.adapters.fastapi.tagged import TaggedDocument
from sincpro_framework.entrypoints.adapters.rest.openapi import (
    operation_security,
    operation_tenancy,
    security_schemes,
)
from sincpro_framework.entrypoints.adapters.rest.routing import (
    is_plain,
    out_of_place,
    payload_from_query,
)
from sincpro_framework.entrypoints.domain.bindings import RestBinding
from sincpro_framework.entrypoints.domain.resources import resource_route
from sincpro_framework.entrypoints.domain.surface import (
    Group,
    Operation,
    Profile,
    Resolved,
    Wire,
)
from sincpro_framework.introspection.entity_tags import role_of
from sincpro_framework.introspection.schemas import schema_of
from sincpro_framework.observability.metrics import metrics
from sincpro_framework.sincpro_abstractions import DryRunnable, Preview
from sincpro_framework.use_bus import UseFramework

TEMPLATE_FIELD = re.compile(r"\{([^{}]+)\}")
PATH_PARAMETER = re.compile(r"\{[^{}:]+(?::([^{}]+))?\}")
READ_FROM_URL = ("GET", "DELETE")
NO_CONTENT = 204


def _normalized(path: str) -> str:
    """A path as a router matches it — every `{field}` one placeholder, no trailing slash — so
    two routes that differ only in a field's name are seen as one.

        _normalized("/invoices/{number}/")  ->  "/invoices/{}"
    """
    return TEMPLATE_FIELD.sub("{}", path.rstrip("/") or "/")


def _joined(*parts: str) -> str:
    """Path segments joined by one slash each, the empty ones dropped — always rooted.

        _joined("/v1", "", "/billing/", "invoices")  ->  "/v1/billing/invoices"

    No part at all answers `/`.
    """
    return "/" + "/".join(one.strip("/") for one in parts if one.strip("/"))


def _covers(general: str, specific: str) -> bool:
    """Whether every request `specific` matches is matched by `general` too — what leaves
    `specific` unreachable when `general` was added before it.

        _covers("/cuentas/{id}", "/cuentas/nombres")     ->  True
        _covers("/cuentas/nombres", "/cuentas/{id}")     ->  False
        _covers("/files/{key:path}", "/files/a/b")       ->  True
        _covers("/items/{n:int}", "/items/nombres")      ->  False

    Context: Starlette answers with the first route added whose template matches. A segment
    with text around a parameter (`{id}.json`) is compared as written, and a converter Starlette
    does not know covers nothing — no route is ever said unreachable by a guess.

    1. Both templates split in segments.
    2. For each segment of `general`:
       2.1 `specific` has no segment there — not covered;
       2.2 a `path` parameter takes every segment left — covered;
       2.3 a literal covers only the same literal;
       2.4 a parameter covers a literal its converter matches, a parameter of the same
           converter, and — a `str` — any single-segment parameter.
    Final: covered when every segment was and `specific` has none left over.
    """
    wide = general.strip("/").split("/")
    narrow = specific.strip("/").split("/")
    for index, segment in enumerate(wide):
        if index >= len(narrow):
            return False
        parameter = PATH_PARAMETER.fullmatch(segment)
        convertor = (parameter.group(1) or "str") if parameter else None
        if convertor == "path":
            return True
        other = PATH_PARAMETER.fullmatch(narrow[index])
        if convertor is None:
            covered = other is None and segment == narrow[index]
        elif other is not None:
            taken = other.group(1) or "str"
            covered = taken == convertor or (convertor == "str" and taken != "path")
        else:
            known = CONVERTOR_TYPES.get(convertor)
            covered = (
                known is not None and re.fullmatch(known.regex, narrow[index]) is not None
            )
        if not covered:
            return False
    return len(narrow) == len(wide)


def _url_parameters(
    command: type, path_fields: Sequence[str], from_query: bool
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The path fields — and, when read from the URL, every other field as a query parameter, a
    plain one as itself and any other as JSON —, with the definitions those point at.

        _url_parameters(QueryListIssues, [], True)
            ->  ([{"name": "criteria", "in": "query",
                   "content": {"application/json": {"schema": {"$ref": "#/$defs/Criteria"}}}},
                  …],
                 {"Criteria": {…}, …})

    Context: a JSON parameter points at its definitions, which the document writes once under
    `components/schemas` (`referenced_document`) — criteria's schema in every parameter of
    every route made a document of tens of megabytes. A path field is plain, written in place.
    """
    schema = schema_of(command) if issubclass(command, BaseModel) else {}
    defs = schema.get("$defs", {})
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or ())
    parameters: list[dict[str, Any]] = [
        {
            "name": name,
            "in": "path",
            "required": True,
            "schema": inlined(properties.get(name, {"type": "string"}), defs),
        }
        for name in path_fields
    ]
    if not from_query:
        return parameters, {}
    for name, field_schema in properties.items():
        if name in path_fields:
            continue
        described: dict[str, Any] = {
            "name": name,
            "in": "query",
            "required": name in required,
        }
        if is_plain(field_schema, defs):
            described["schema"] = inlined(field_schema, defs)
        else:
            described["content"] = {"application/json": {"schema": field_schema}}
        parameters.append(described)
    return parameters, defs


def _body_without(command: type, path_fields: Sequence[str]) -> dict[str, Any]:
    """The request body's schema: the DTO without the fields the path carries — its nested
    models pointed at the components FastAPI generated for the DTO itself. FastAPI merges
    `openapi_extra` into the schema it wrote, so `problem_document` puts it in place."""
    schema = schema_of(command, "#/components/schemas/{model}")
    schema.pop("$defs", None)
    schema["properties"] = {
        name: value
        for name, value in (schema.get("properties") or {}).items()
        if name not in path_fields
    }
    schema["required"] = [
        one for one in schema.get("required") or () if one not in path_fields
    ]
    if not schema["required"]:
        del schema["required"]
    return {BODY_EXTENSION: schema}


def operation_extra(bus: UseFramework, command: type) -> dict[str, Any]:
    """`openapi_extra` of the operation answering `command` on `bus` — its `security`, what it
    requires (`x-sincpro-requires`), what tenancy does with it (`x-sincpro-tenancy`), the
    schemes it names, whether it runs once.

    Context: a hand-written route passes it to `openapi_extra=` so its document says what a
    generated route's says — who may call it and the `Idempotency-Key` it needs.

        operation_extra(billing, CommandIssueInvoice)
        ->  {"security": [...], "x-sincpro-requires": ...,
             "x-sincpro-security-schemes": {...},
             "parameters": [{"name": "Idempotency-Key", "in": "header", "required": True}]}

    1. The operation's security, as the REST document says it (`operation_security`).
    2. When it names any, the bus's security schemes — lifted into `components` later by
       `problem_document`.
    3. Final: a required `Idempotency-Key` header when the use case runs once and its Command
       does not identify itself.
    """
    extra = dict(operation_security(bus, command))
    extra.update(operation_tenancy(bus, command))
    if extra.get("security"):
        extra[SCHEMES_EXTENSION] = security_schemes([bus])
    handler = bus.handler_of(command)
    if handler is not None and requires_idempotency_key(bus, command):
        extra["parameters"] = [
            {
                "name": "Idempotency-Key",
                "in": "header",
                "required": True,
                "schema": {"type": "string"},
            }
        ]
    return extra


def _kind_of_error(error: type) -> exceptions.FailureKind:
    """The failure kind a declared error class answers with — read from the class, never
    raised, so `problem_responses` can document its status.

    1. Its `failure_kind` class attribute, when it names a known kind.
    2. A stale or duplicate aggregate is a conflict.
    Final: anything else is a domain refusal.
    """
    declared = getattr(error, "failure_kind", None)
    if isinstance(declared, str) and declared in exceptions.FailureKind._value2member_map_:
        return exceptions.FailureKind(declared)
    if issubclass(error, exceptions.StaleAggregate | exceptions.DuplicateAggregate):
        return exceptions.FailureKind.CONFLICT
    return exceptions.FailureKind.DOMAIN


def problem_responses(
    bus: UseFramework, command: type, errors: Iterable[type] = ()
) -> dict[int | str, dict[str, Any]]:
    """`responses=` of the operation answering `command` on `bus`: every problem it can answer,
    as `application/problem+json` — `errors` adds the domain errors it declares.

    Context: a hand-written route passes it to `responses=` so a client generated from the
    document knows each status it may get, and that every one is a `Problem`.

        problem_responses(billing, CommandIssueInvoice, errors=[InvoiceAlreadyIssued])
        ->  {400: ..., 422: {"description": "...; InvoiceAlreadyIssued", ...}, 500: ...,
             401: ..., 403: ...}

    1. 400, 422 and 500 — any operation can answer them.
    2. 401 and 403 when the bus's `AccessControl` requires something, or checks every call.
    3. 409 when the use case runs once — the same request still running.
    4. Final: each declared error under the status of its kind, its name appended to that
       status's description.
    """
    described: dict[int | str, dict[str, Any]] = {
        400: problem_response("The request could not be read"),
        422: problem_response("Validation or the domain refused the request"),
        500: problem_response("Internal error — nothing of the inside is told"),
    }
    access = AccessControl.of(bus)
    declaration = access.requirements_of(command) if access else None
    if declaration is not None or (access is not None and access.checks):
        described[401] = problem_response("Who is calling is not known")
        described[403] = problem_response("The identity may not do this")
    handler = bus.handler_of(command)
    if handler is not None and Idempotency.declared_by(handler):
        described[409] = problem_response("The same request is still running")
    for error in errors:
        status = failures.HTTP_STATUS_OF[_kind_of_error(error)]
        held = described.get(status) or problem_response("")
        reason = error.__name__
        held["description"] = "; ".join(one for one in (held["description"], reason) if one)
        described[status] = held
    return described


class _PathIntoBody(APIRoute):
    """A route whose DTO takes fields from the path: they are merged into the JSON body before
    FastAPI validates it, so the DTO validates once, whole. The path wins over the body."""

    def get_route_handler(self) -> Any:
        """FastAPI's handler, behind one that rewrites the request body first."""
        handler = super().get_route_handler()

        async def merged(request: Request) -> Response:
            """The request re-sent with the path fields in its JSON body.

                POST /invoices/F-9/lines  {"amount": 10}  ->  {"amount": 10, "number": "F-9"}

            1. A body that is not JSON, or not an object, goes on untouched — FastAPI answers
               it its own 400 / 422.
            2. The path parameters over the body's fields — no body at all is `{}`: an action
               whose fields are all in its path (`POST /orders/{id}/messages/{message_id}/pin`)
               is sent with none.
            Final: FastAPI's handler with a request whose `receive` answers the merged body, as
            JSON.
            """
            raw = await request.body()
            try:
                body = json.loads(raw) if raw else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return await handler(request)
            if not isinstance(body, dict):
                return await handler(request)
            content = json.dumps({**body, **request.path_params}).encode()
            headers = [
                (name, value)
                for name, value in request.scope["headers"]
                if name not in (b"content-type", b"content-length")
            ]
            headers += [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(content)).encode()),
            ]

            async def receive() -> dict[str, Any]:
                """The merged body, as one ASGI message."""
                return {"type": "http.request", "body": content, "more_body": False}

            return await handler(Request({**request.scope, "headers": headers}, receive))

        return merged


def _read_from_url(command: type) -> Any:
    """A dependency: the DTO out of the path and the query string, validated once."""
    schema = schema_of(command) if issubclass(command, BaseModel) else {}

    async def read(request: Request) -> Any:
        """The DTO from the query string and the path — the path wins — or FastAPI's own
        422, each error located under `query`.

            GET /invoices/F-9?status=open  ->  QueryInvoice(number="F-9", status="open")
        """
        payload = {
            **payload_from_query(dict(request.query_params), schema),
            **request.path_params,
        }
        try:
            return command.model_validate(payload)  # type: ignore[attr-defined]
        except ValidationError as refused:
            raise RequestValidationError(
                [
                    {**one, "loc": ("query", *one["loc"])}
                    for one in refused.errors(include_url=False)
                ]
            ) from refused

    return read


class FastApiWire(Wire[RestBinding]):
    """The REST wire's port on FastAPI: what it derives, what it refuses, what it builds."""

    binding = RestBinding

    def __init__(self, profile: Profile) -> None:
        """`profile` decides how a path is derived and whether a `Query` also answers `POST`."""
        self.profile: Profile = profile
        self._repeated: set[str] = set()

    # Deriving and naming

    def derive(self, operation: Operation, group: Group) -> RestBinding:
        """`GET` for a `ReadOnly` (a `Query` is one), `POST` for any other Command;
        `/{kebab(Dto)}` in the rpc profile, the name without `Command`/`Query` in the resource
        one; 204 for what answers nothing.

            derive(<CommandIssueInvoice>, Group(alias="billing"))   # Profile.RESOURCE
            ->  RestBinding(method="POST", path="/issue-invoice")
            derive(<QueryInvoices>, Group(alias="billing"))         # Profile.RPC
            ->  RestBinding(method="GET", path="/query-invoices")
        """
        name = operation.command.__name__
        if self.profile == Profile.RESOURCE:
            name = name.removeprefix("Command").removeprefix("Query") or name
        fields: dict[str, Any] = {
            "method": "GET" if operation.is_read_only else "POST",
            "path": f"/{kebab(name)}",
        }
        if operation.response is type(None):
            fields["status"] = NO_CONTENT
        if group.tags:
            fields["tags"] = group.tags
        return RestBinding(**fields)

    def derive_declared(
        self, operation: Operation, group: Group, declared: Mapping[str, Any]
    ) -> RestBinding:
        """What `derive` gives, and for a component served as a resource (`@rest.resource`)
        the route the resource table gives its operation under the base.

            derive_declared(<QueryGetOrder of OrderReads>, group, {"resource": "/orders"})
            ->  RestBinding(method="GET", path="/orders/{id}")
        """
        derived = self.derive(operation, group)
        base = declared.get("resource")
        if not base:
            return derived
        method, path = resource_route(
            operation.command, operation.handler, base, declared.get("segments")
        )
        return derived.model_copy(update={"method": method, "path": path})

    def prefix_of(self, group: Group) -> str:
        """`/{version}{prefix}` — the prefix is `/{alias}` unless the group says one."""
        prefix = group.prefix if group.prefix is not None else f"/{group.alias}"
        return _joined(group.version or "", prefix) if (group.version or prefix) else ""

    def name_of(self, resolved: Resolved[RestBinding]) -> str:
        """The `operationId`: the DTO's name, qualified by the group when two share it."""
        name = resolved.operation.command.__name__
        return f"{resolved.operation.alias}_{name}" if name in self._repeated else name

    def _methods(self, resolved: Resolved[RestBinding]) -> list[str]:
        """A `ReadOnly` on its derived rpc path answers `POST` too, for a criteria too long for a
        URL — a path the use case declared answers only what it declared."""
        method = resolved.binding.method or "POST"
        derived = f"/{kebab(resolved.operation.command.__name__)}"
        if (
            self.profile == Profile.RPC
            and resolved.operation.is_read_only
            and method == "GET"
            and resolved.binding.path == derived
        ):
            return ["GET", "POST"]
        return [method]

    def full_path(self, resolved: Resolved[RestBinding]) -> str:
        """The path an operation is served at — its group's prefix and its own path.

            full_path(<"/invoices" in Group(alias="billing", version="v1")>)
            ->  "/v1/billing/invoices"

        The prefix is the group's version and prefix (`prefix_of`).
        """
        return _joined(self.prefix_of(resolved.group), resolved.binding.path or "")

    def reached_by(self, resolved: Resolved[RestBinding]) -> dict[str, Any]:
        """The verb and the full path a client calls, and the Command's fields its `{name}`s
        take — a client fills them from the body it sends:

            {"method": "PUT", "path": "/v1/billing/invoices/{id}", "path_fields": ["id"]}
        """
        path = self.full_path(resolved)
        return {
            "method": resolved.binding.method or "POST",
            "path": path,
            "path_fields": re.findall(r"{(\w+)}", path),
        }

    # Validating

    def validate(self, surface: Sequence[Resolved[RestBinding]]) -> list[str]:
        """Every reason the surface cannot be served over REST — empty when it can.

            validate([GET /v1/billing/invoices/{id}, GET /v1/billing/invoices/{number}])
            ->  ["rest: GET /v1/billing/invoices/{number} answers both QueryInvoice and
                 QueryInvoiceByNumber"]
            validate([<binding with body="merge-patch">])
            ->  ["CommandPatchInvoice (rest): body='merge-patch' is served in phase 2 ..."]

        Context: the Command names that appear more than once are collected first, so their
        `operationId`s are qualified by their group.

        1. Two operations on one method and path — `{id}` and `{number}` are one path.
        2. Two operations with one `operationId`, once qualified by their group.
        3. Final: what is declared but served only in phase 2 — merge patch, `If-Match`.
        """
        names = [one.operation.command.__name__ for one in surface]
        self._repeated = {name for name in names if names.count(name) > 1}
        problems: list[str] = []
        taken: dict[tuple[str, str], str] = {}
        ids: dict[str, str] = {}
        for one in surface:
            command = one.operation.command.__name__
            path = self.full_path(one)
            for method in self._methods(one):
                key = (method, _normalized(path))
                if key in taken:
                    problems.append(
                        f"rest: {method} {path} answers both {taken[key]} and {command}"
                    )
                taken[key] = command
            operation_id = self.name_of(one)
            if operation_id in ids:
                problems.append(
                    f"rest: operationId {operation_id} names both {ids[operation_id]} and "
                    f"{one.operation.command.__module__}.{command}"
                )
            ids[operation_id] = f"{one.operation.command.__module__}.{command}"
            if one.binding.body == "merge-patch":
                problems.append(
                    f"{command} (rest): body='merge-patch' is served in phase 2 — declare its "
                    "fields optional and PATCH with JSON"
                )
            if one.binding.concurrency == "if-match":
                problems.append(
                    f"{command} (rest): concurrency='if-match' is served in phase 2 — an "
                    "If-Match accepted and not checked would be a lie"
                )
        return problems

    # Building

    def add_route(self, router: APIRouter, resolved: Resolved[RestBinding]) -> None:
        """Add one operation to `router` — one FastAPI route per method it answers.

        Context: the route's OpenAPI is written here, not by a template: the problems it can
        answer, its security, its path and query parameters inlined, a body without the path's
        fields — so the generated document says what the route does.

            add_route(router, <CommandIssueInvoice, POST "/invoices", answers a response>)
            ->  None; POST /invoices on `router`, status 200, operationId from `name_of`
            add_route(router, <CommandVoidInvoice, DELETE "/invoices/{id}", answers nothing>)
            ->  None; DELETE /invoices/{id}, `id` a path parameter, status 204

        1. The path (derived when the binding has none), its `{fields}`, the status — 204 when
           the use case answers nothing — and the `operationId`.
        2. What every method shares: response model, problem responses, tags, summary (the
           description's first line), deprecation — and, for a 204 its Command may run dry,
           the `Preview` a dry run answers with 200.
        3. Per method:
           3.1 `GET` / `DELETE` read the DTO from the URL, every field a query parameter; any
               other reads the body, without the fields the path carries.
           3.2 `x-sincpro-dto` and `x-sincpro-layer` name what answers it, `x-sincpro-role`
               what it is for its entity (`role_of`), `x-sincpro-query` that it only reads
               (`Operation.reads`) — a `Get` served by `POST` too —, `x-sincpro-entities` what
               it belongs to, `x-sincpro-dry-run` whether its Command may be run dry; the
               contracts of the entities it answers ride along for `contracted_document`.
           3.3 The `POST` twin of an rpc `Query` gets `_by_body` on its `operationId`.
        Final: `add_api_route`, with `_PathIntoBody` when a body route takes fields from the
        path.
        """
        operation, binding = resolved.operation, resolved.binding
        command = operation.command
        path = binding.path or f"/{kebab(command.__name__)}"
        path_fields = TEMPLATE_FIELD.findall(path)
        status = binding.status or (NO_CONTENT if operation.response is type(None) else 200)
        operation_id = self.name_of(resolved)
        description = operation.description or ""
        common: dict[str, Any] = {
            "status_code": status,
            "response_model": (
                None if operation.response in (None, type(None)) else operation.response
            ),
            "responses": problem_responses(operation.bus, command, binding.responses),
            "tags": [
                *(binding.tags or resolved.group.tags or (operation.alias,)),
                *(one.__name__ for one in operation.entities),
            ],
            "summary": binding.summary or description.split("\n", 1)[0] or None,
            "description": description or None,
            "deprecated": binding.deprecated is not None or None,
        }
        if status == NO_CONTENT:
            common["response_class"] = Response
            if issubclass(command, DryRunnable):
                common["responses"] = {
                    **common["responses"],
                    200: {"model": Preview, "description": "What a dry run would do"},
                }
        if _streams(operation.response, command):
            # Bytes as they are produced, never a JSON body: what it answers is said by the
            # media types an export is written in.
            common["response_model"] = None
            common["response_class"] = StreamingResponse
            common["responses"] = {
                **common["responses"],
                200: {
                    "description": "The records, streamed as they are read",
                    "content": {media: {} for media in STREAMED_MEDIA},
                },
            }
        if _searches_as_parquet(command):
            # The same page as Parquet when it is large and the caller reads it: said beside
            # the JSON answer, never in place of it.
            answered = dict(common["responses"].get(200, {}))
            answered.setdefault("content", {})[PARQUET] = {}
            common["responses"] = {**common["responses"], 200: answered}
        call = bus_call(operation.bus)
        for method in self._methods(resolved):
            from_url = method in READ_FROM_URL
            extra = operation_extra(operation.bus, command)
            parameters, definitions = _url_parameters(command, path_fields, from_url)
            extra["parameters"] = [*parameters, *extra.get("parameters", [])]
            if definitions:
                extra[DEFINITIONS] = definitions
            if not from_url and path_fields:
                extra.update(_body_without(command, path_fields))
            extra["x-sincpro-dto"] = command.__name__
            extra["x-sincpro-layer"] = str(operation.layer)
            extra["x-sincpro-role"] = str(role_of(command))
            if operation.reads:
                extra["x-sincpro-query"] = True
            if operation.entities:
                extra["x-sincpro-entities"] = [one.__name__ for one in operation.entities]
            if issubclass(command, DryRunnable):
                extra["x-sincpro-dry-run"] = True
            # The entities it belongs to — a read's (`Get[Project, …]`) is named by its DTO,
            # even when `execute` declares no answer — and the ones its answer reaches.
            extra[CONTRACTS] = {
                one.__name__: contract_of(one)
                for one in dict.fromkeys(
                    [*operation.entities, *entities_in(operation.response, set())]
                )
            }
            by_body = method == "POST" and len(self._methods(resolved)) > 1
            router.add_api_route(
                path,
                _endpoint(
                    command,
                    from_url,
                    call,
                    status,
                    binding.location,
                    self.prefix_of(resolved.group),
                ),
                methods=[method],
                operation_id=f"{operation_id}_by_body" if by_body else operation_id,
                openapi_extra=extra,
                route_class_override=(
                    _PathIntoBody if path_fields and not from_url else APIRoute
                ),
                **common,
            )

    def ordered(
        self, surface: Sequence[Resolved[RestBinding]]
    ) -> list[Resolved[RestBinding]]:
        """The surface in the order its routes are added: each route before the first one of
        its bounded context that would take every request of it on a method they share —
        `GET /cuentas/nombres` before `GET /cuentas/{id}`, whichever was declared first.

            ordered([GET /cuentas/{id}, POST /cuentas, GET /cuentas/nombres])
            ->  [GET /cuentas/nombres, GET /cuentas/{id}, POST /cuentas]

        Context: Starlette answers with the first route added whose template matches, and the
        surface's order is the registration's, which a project neither sees nor controls. Only
        a route that would answer nothing moves, so every route that answers today answers
        the same and the document keeps its order; two routes that each take some requests of
        the other (`/x/{a}/b`, `/x/c/{d}`) keep theirs. A wire of the project's own overrides
        this for an order of its own.

        1. Each route's full path and methods, read once.
        2. Each route, in the surface's order, inserted before the first route already placed
           of its context, sharing a method, that covers its path and is not covered by it.
        Final: the routes in that order.
        """
        reached = {id(one): (self.full_path(one), set(self._methods(one))) for one in surface}
        placed: list[Resolved[RestBinding]] = []
        for one in surface:
            path, methods = reached[id(one)]
            position = next(
                (
                    index
                    for index, earlier in enumerate(placed)
                    if earlier.operation.alias == one.operation.alias
                    and methods & reached[id(earlier)][1]
                    and _covers(reached[id(earlier)][0], path)
                    and not _covers(path, reached[id(earlier)][0])
                ),
                len(placed),
            )
            placed.insert(position, one)
        return placed

    def build(self, surface: Sequence[Resolved[RestBinding]]) -> dict[str, APIRouter]:
        """One `APIRouter` per bounded context, its group's prefix on it, its routes added in
        the order `ordered` gives — a fixed path before a parameter that would take it.

            build([<billing: IssueInvoice, Group(version="v1")>, <billing: QueryInvoice>,
                   <stock: Reserve>])
            ->  {"billing": APIRouter(prefix="/v1/billing"), "stock": APIRouter(...)}

        The router's prefix is the one of the first operation of that bounded context.
        """
        routers: dict[str, APIRouter] = {}
        for one in self.ordered(surface):
            alias = one.operation.alias
            router = routers.get(alias)
            if router is None:
                router = routers[alias] = APIRouter(prefix=self.prefix_of(one.group))
            self.add_route(router, one)
        return routers


def _location(request: Request, template: str, answer: Any, prefix: str) -> str:
    """`template` filled from the answer's fields, under the group's prefix and any prefix the
    app included the router under — what the request path has before this route's own."""
    route = request.scope.get("route")
    own = getattr(route, "path_format", "").format(**request.path_params)
    path = request.url.path
    outer = path[: len(path) - len(own)] if own and path.endswith(own) else ""
    values = answer.model_dump() if isinstance(answer, BaseModel) else dict(answer or {})
    return _joined(outer, prefix, template.format(**values))


STREAMED_MEDIA = tuple(MEDIA_TYPES.values())
"""What a streamed answer may be written as — the formats an export writes."""


def _streams(response: Any, command: type) -> bool:
    """Whether a use case answers bytes as they are produced (`Streamed`): its `execute` says
    so, or its DTO names it (`Export[Sale, Streamed]`, answered by the entity's reads)."""
    named = named_in_type(command)
    declared = named[1] if named is not None else response
    return any(
        isinstance(one, type) and issubclass(one, Streamed) for one in (response, declared)
    )


def _searches_as_parquet(command: type) -> bool:
    """Whether a search may answer its page as Parquet (`Search.parquet_above`)."""
    return (
        isinstance(command, type)
        and issubclass(command, Search)
        and getattr(command, "parquet_above", None) is not None
        and parquet_written()
    )


def _endpoint(
    command: type,
    from_url: bool,
    call: Any,
    status: int,
    location: str | None,
    prefix: str,
) -> Any:
    """The route's function — its signature built for FastAPI: the DTO from the body (or from
    the URL), the bus call as a dependency."""

    fields = set(getattr(command, "model_fields", {}))
    sent_in, read_in = ("body", "query string") if from_url else ("query", "body")

    async def endpoint(request: Request, response: Response, dto: Any, call: Any) -> Any:
        """Run the DTO — an empty one when an all-optional body was not sent — and answer.

        1. A field of the DTO sent where this route does not read it — in the body of a route
           that reads the URL, in the query string of one that reads the body — is a 422
           naming it, before anything runs: dropped, a `dry_run` would run the real write.
        2. `call(dto)`: the bus, through `bus_call`.
        3. A 204 answers no body, whatever the bus returned — but a dry run's `Preview`, which
           is what was asked, answered with 200.
        4. A `Streamed` answer — an export — is written as it is produced, never held.
        Final: the answer, with a `Location` header filled from it when the binding declares
        one.
        """
        misplaced = out_of_place(fields, from_url, request.query_params, await request.body())
        if misplaced:
            raise RequestValidationError(
                [
                    {
                        "loc": (sent_in, name),
                        "msg": f"{request.method} reads {name} from the {read_in}: send it there",
                        "type": "out_of_place",
                    }
                    for name in misplaced
                ]
            )
        answer = await call(dto if dto is not None else command())
        if status == NO_CONTENT:
            if isinstance(answer, Preview):
                return JSONResponse(answer.model_dump(mode="json"))
            return Response(status_code=NO_CONTENT)
        if isinstance(answer, Streamed):
            # Each chunk is produced as the client reads it, in a worker thread — the export
            # carries the context it was asked in.
            return StreamingResponse(
                iter(answer), media_type=answer.media_type, headers=answer.disposition()
            )
        if location is not None:
            response.headers["Location"] = _location(request, location, answer, prefix)
        return answer

    if from_url:
        dto = inspect.Parameter(
            "dto",
            inspect.Parameter.KEYWORD_ONLY,
            default=Depends(_read_from_url(command)),
        )
    else:
        required = bool(
            issubclass(command, BaseModel)
            and any(info.is_required() for info in command.model_fields.values())
        )
        dto = inspect.Parameter(
            "dto",
            inspect.Parameter.KEYWORD_ONLY,
            annotation=Annotated[command, Body()],
            **({} if required else {"default": None}),
        )
    endpoint.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [
            inspect.Parameter("request", inspect.Parameter.KEYWORD_ONLY, annotation=Request),
            inspect.Parameter(
                "response", inspect.Parameter.KEYWORD_ONLY, annotation=Response
            ),
            dto,
            inspect.Parameter("call", inspect.Parameter.KEYWORD_ONLY, default=Depends(call)),
        ]
    )
    return endpoint


def _served(app: FastAPI) -> Iterable[tuple[str, APIRoute]]:
    """Every API route `app` serves, with the path it is served at — through FastAPI's route
    contexts where it has them (included routers hold their own routes), else its route list.
    """
    try:
        from fastapi.routing import (
            iter_route_contexts,  # pyright: ignore[reportAttributeAccessIssue]
        )
    except ImportError:
        for route in app.routes:
            if isinstance(route, APIRoute):
                yield route.path, route
        return
    for context in iter_route_contexts(app.routes):
        original = context.original_route
        if isinstance(original, APIRoute):
            yield context.path or original.path, original


def _scrape_app() -> Any | None:
    """The ASGI app answering a Prometheus scrape — when the process records to one."""
    recorder = metrics.recorder
    asgi_app = getattr(recorder, "asgi_app", None)
    return asgi_app() if callable(asgi_app) else None


def joined_router(routers: Iterable[APIRouter]) -> APIRouter:
    """One `APIRouter` including each of `routers`, with their prefixes."""
    joined = APIRouter()
    for one in routers:
        joined.include_router(one)
    return joined


def fastapi_app(
    title: str,
    version: str,
    router: APIRouter,
    is_healthy: Callable[[], bool],
    health_path: str | None = "/healthz",
    metrics_path: str | None = "/metrics",
    readiness: Callable[[], tuple[int, dict[str, Any]]] | None = None,
    ready_path: str | None = "/readyz",
    **fastapi_kwargs: Any,
) -> FastAPI:
    """`router` in one FastAPI app, its problem handlers installed, a liveness check, a readiness
    check when `readiness` is given, and — when the process's metrics are scraped
    (`PrometheusRecorder`) — the scrape at `metrics_path`. `fastapi_kwargs` go to `FastAPI(...)`.

        fastapi_app("sincpro", "1.0.0", router, gateway.is_healthy,
                    readiness=gateway.readiness.answer)
        ->  FastAPI with /healthz, /readyz and every route
        GET /healthz                      ->  200 {"status": "ok"}  (503 "unhealthy")
        GET /readyz                       ->  200 every check  (503 the problem naming them)

    1. `separate_input_output_schemas` off unless said — one schema per DTO.
    2. The app, titled and versioned; the problem handlers installed; its document answered
       with its `ETag`, `304` to a client holding it (`TaggedDocument`).
    3. `router` included.
    4. The liveness check at `health_path`, out of the OpenAPI document — unless `None`.
    5. The readiness check at `ready_path`, out of the document — `readiness()` in a worker
       thread, its status and body; `application/problem+json` when it fails.
    Final: the scrape mounted at `metrics_path`, when the process's metrics are scraped.
    """
    fastapi_kwargs.setdefault("separate_input_output_schemas", False)
    app = FastAPI(title=title, version=version, **fastapi_kwargs)
    install_problem_handlers(app)
    if app.openapi_url:
        app.add_middleware(TaggedDocument, document=app.openapi, path=app.openapi_url)
    app.include_router(router)
    if health_path is not None:

        @app.get(health_path, include_in_schema=False)
        async def health() -> Response:
            """200 `{"status": "ok"}` while every bus is built, else 503 `unhealthy`."""
            healthy = is_healthy()
            return Response(
                json.dumps({"status": "ok" if healthy else "unhealthy"}),
                status_code=200 if healthy else 503,
                media_type="application/json",
            )

    if readiness is not None and ready_path is not None:

        @app.get(ready_path, include_in_schema=False)
        async def ready() -> Response:
            """200 and every check while each passes, else 503 and the problem naming them."""
            status, body = await asyncio.to_thread(readiness)
            return Response(
                json.dumps(body),
                status_code=status,
                media_type="application/json" if status == 200 else PROBLEM_JSON,
            )

    scrape = _scrape_app()
    if metrics_path is not None and scrape is not None:
        app.mount(metrics_path, scrape)
    return app


def app_problems(app: FastAPI) -> list[str]:
    """What `app`'s routes break together, generated and hand-written: one method and path
    twice, a route never reached, one `operationId` twice, problem handlers never installed.

        app_problems(<app with a route of its own on POST /v1/billing/invoices>)
        ->  ["rest: POST /v1/billing/invoices answered twice — ... and issue_by_hand"]
        app_problems(<app with GET /v1/cuentas/{id} included before GET /v1/cuentas/nombres>)
        ->  ["rest: GET /v1/cuentas/nombres is never reached — GET /v1/cuentas/{id}
             (ObtenerCuenta) is added before it and takes every request of it"]

    Context: the generated routes of one context are already ordered (`FastApiWire.ordered`);
    what is left is a route of the project's own, or two contexts under one prefix.

    1. Each route the app serves, by its full path:
       1.1 each method and normalized path seen once — a second one named with both;
       1.2 a route an earlier one on a method they share covers, and is not covered by —
           named with the one that takes its requests;
       1.3 each `operationId` seen once — a second one named with both paths.
    Final: the problem handlers not installed on the app.
    """
    problems: list[str] = []
    taken: dict[tuple[str, str], str] = {}
    earlier: list[tuple[set[str], str, str]] = []
    ids: dict[str, str] = {}
    for path, route in _served(app):
        name = getattr(route.endpoint, "__qualname__", route.name)
        methods = set(route.methods or ())
        for method in sorted(methods):
            key = (method, _normalized(path))
            if key in taken:
                problems.append(
                    f"rest: {method} {path} answered twice — {taken[key]} and {name}"
                )
            taken[key] = name
        shadow = next(
            (
                (sorted(methods & other_methods)[0], other_path, other_name)
                for other_methods, other_path, other_name in earlier
                if methods & other_methods
                and _covers(other_path, path)
                and not _covers(path, other_path)
            ),
            None,
        )
        if shadow is not None:
            method, other_path, other_name = shadow
            problems.append(
                f"rest: {method} {path} is never reached — {method} {other_path} "
                f"({other_name}) is added before it and takes every request of it"
            )
        earlier.append((methods, path, name))
        if route.operation_id:
            if route.operation_id in ids:
                problems.append(
                    f"rest: operationId {route.operation_id} on {ids[route.operation_id]} "
                    f"and {path}"
                )
            ids[route.operation_id] = path
    if not getattr(app.state, INSTALLED, False):
        problems.append(
            "rest: install_problem_handlers(app) was not called — failures would answer "
            "FastAPI's shapes, a domain refusal a 500"
        )
    return problems
