"""The OpenAPI 3.1 document of a REST gateway — written from the catalog, as the OpenRPC document
and the `.proto` files are, so every wire describes the same use cases the same way.

Context: each DTO's own schema carries its nested models under `$defs`; here they are lifted to
`components/schemas` and every reference points there (`Components`), so a generator (orval,
openapi-typescript) names each model once. Security comes from the guarded buses' providers
(`security_scheme()`), and each operation says what it requires as `x-sincpro-requires` — the
declarations `AccessControl` holds, readable by a person, a gateway or an agent.
"""

import copy
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sincpro_framework.common.naming import free_name
from sincpro_framework.data_layer.store import ChangeNotice
from sincpro_framework.ddd.metamodel.services.contract import classes_in
from sincpro_framework.entrypoints.adapters.rest.routing import RestRoute, is_plain
from sincpro_framework.entrypoints.infrastructure import changes
from sincpro_framework.entrypoints.infrastructure.components import Components
from sincpro_framework.introspection.entity_tags import only_reads, role_of
from sincpro_framework.introspection.schemas import COMPONENTS
from sincpro_framework.plugins.auth import OPEN, AccessControl, DeclarationKind
from sincpro_framework.plugins.tenancy import Tenancy
from sincpro_framework.sincpro_abstractions import DryRunnable

OPENAPI_VERSION = "3.1.0"

REFUSAL: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {"type": "string"},
        "reason": {"type": "string"},
        "message": {"type": "string"},
        "requirement": {"type": "string"},
        "step_up": {"type": "string"},
        "detail": {},
    },
    "required": ["kind"],
}

FAILURES = {
    "400": "The request could not be read",
    "401": "Who is calling is not known — see WWW-Authenticate",
    "403": "The identity may not do this",
    "409": "The write collided: a newer version, or a duplicate",
    "422": "Validation refused the DTO, or the domain refused the request",
}


def reference(name: str) -> dict[str, str]:
    """A pointer to a component schema."""
    return {"$ref": f"{COMPONENTS}{name}"}


def operation_security(bus: Any, dto: type) -> dict[str, Any]:
    """`security` and `x-sincpro-requires` of the operation answering `dto` on `bus`, when the
    bus is guarded — the fragment every OpenAPI host of the REST wire shares.

        operation_security(billing, CommandIssueInvoice)    # @auth.requires("invoice.issue")
        ->  {"security": [{"static": []}], "x-sincpro-requires": ["invoice.issue"],
             "x-sincpro-when-denied": "raise"}
        operation_security(billing, QueryHealth)            # nothing declared
        ->  {"security": [], "x-sincpro-access": "open"}
        operation_security(billing, QueryHealth)            # … and an `every_call` check
        ->  {"security": [{}, {"static": []}], "x-sincpro-access": "open"}
        operation_security(<a bus with no AccessControl>, CommandIssueInvoice)
        ->  {"security": [], "x-sincpro-access": "open"}

    1. A bus with no `AccessControl`: open — an empty `security` says no credential is asked,
       and `x-sincpro-access` says so plainly.
    2. Nothing declared for the DTO: open too; when an `every_call` check may still refuse,
       a credential is optional — `{}` beside each scheme — not unasked.
    3. Otherwise one requirement per provider that has a security scheme.
    Final: a `requires` declaration also says its requirements and what happens when they
    are denied.
    """
    access = AccessControl.of(bus)
    if access is None:
        return {"security": [], "x-sincpro-access": OPEN}
    declaration = access.requirements_of(dto)
    schemes = [one.name for one in access.providers if one.security_scheme() is not None]
    if declaration is None:
        optional = [{}, *({name: []} for name in schemes)] if access.checks else []
        return {"security": optional, "x-sincpro-access": OPEN}
    described: dict[str, Any] = {"security": [{name: []} for name in schemes]}
    if declaration.kind == DeclarationKind.REQUIRES:
        described["x-sincpro-requires"] = [str(one) for one in declaration.requirements]
        described["x-sincpro-when-denied"] = declaration.when_denied.value
    return described


def operation_tenancy(bus: Any, dto: type) -> dict[str, str]:
    """`x-sincpro-tenancy` of the operation answering `dto` on `bus` — what tenancy does with it,
    in `tenancy.describe()`'s words —, when a `Tenancy` is on the bus: a frontend reads whether
    it must name a tenant; nothing when no `Tenancy` is.

        operation_tenancy(billing, CommandIssueInvoice)   ->  {"x-sincpro-tenancy": "isolated"}
        operation_tenancy(<a bus with no Tenancy>, X)     ->  {}
    """
    tenancy = Tenancy.of(bus)
    decided = None if tenancy is None else tenancy.decision_of(bus, dto)
    return {} if decided is None else {"x-sincpro-tenancy": decided}


def security_schemes(buses: Iterable[Any]) -> dict[str, Any]:
    """Every provider of the guarded `buses` as an OpenAPI security scheme, once each.

        security_schemes([billing, sales])      # StaticProvider and an ApiKeyProvider
        ->  {"static": {"type": "http", "scheme": "bearer"},
             "api-keys": {"type": "apiKey", "in": "header", "name": "x-api-key"}}

    A provider name two buses share is described by the first; one with no scheme is left
    out.
    """
    schemes: dict[str, Any] = {}
    for bus in buses:
        access = AccessControl.of(bus)
        for provider in access.providers if access else ():
            scheme = provider.security_scheme()
            if scheme is not None:
                schemes.setdefault(provider.name, scheme)
    return schemes


def _query_parameters(
    schema: Mapping[str, Any], components: Components
) -> list[dict[str, Any]]:
    """Each field of a registered `schema` as a query parameter — a plain one as itself, an enum
    too, any other as JSON (`content: application/json`), the form `payload_from_query` reads
    back.

        _query_parameters({"properties": {"status": {"type": "string"},
                                          "criteria": {"$ref": "#/components/schemas/Criteria"}}},
                          <the components>)
        ->  [{"name": "status", "in": "query", "required": False,
              "schema": {"type": "string"}},
             {"name": "criteria", "in": "query", "required": False,
              "content": {"application/json":
                          {"schema": {"$ref": "#/components/schemas/Criteria"}}}}]
    """
    required = set(schema.get("required") or ())
    parameters: list[dict[str, Any]] = []
    for name, field_schema in (schema.get("properties") or {}).items():
        described = copy.deepcopy(field_schema)
        parameter: dict[str, Any] = {
            "name": name,
            "in": "query",
            "required": name in required,
        }
        if is_plain(field_schema, components.schemas):
            parameter["schema"] = described
        else:
            parameter["content"] = {"application/json": {"schema": described}}
        parameters.append(parameter)
    return parameters


def _operation(route: RestRoute, method: str, components: Components) -> dict[str, Any]:
    """The OpenAPI operation of `route` on `method`.

    1. The DTO's schema, the answer's and the contract of each entity it belongs to registered in
       `components` — a read's answer may say nothing of its entity when `execute` declares no
       type —, each under the name its class has in the document.
    2. `operationId` — `_by_body` on the `POST` twin of a `GET` — summary (the description's
       first line), tags (alias, layer and the entities it concerns), a 200 and every failure as
       `Error`, the DTO, the layer and what it is for its entity (`role_of`) as `x-sincpro-*`,
       `x-sincpro-query` when it only reads (`only_reads`), and the operation's security; the
       entities it belongs to as `x-sincpro-entities`, and `x-sincpro-dry-run` when its Command
       may be run dry (`DryRunnable`) — what a screen builds an entity's actions from.
    3. The path fields as path parameters.
    Final: on `GET` the other fields as query parameters, on any other method the DTO as an
    optional JSON body.
    """
    operation = route.operation
    registered = components.register(
        operation.name, operation.json_schema, classes_in(operation.dto), route.alias
    )
    input_ref = reference(registered)
    lifted = components.schemas[registered]
    answered: dict[str, Any] = {"type": "object"}
    if operation.response_json_schema:
        classes = classes_in(operation.response)
        titled = operation.response_json_schema.get("title", f"{operation.name}Answer")
        name = next(
            (one for one, held in classes.items() if held is operation.response),
            free_name(titled, classes),
        )
        answered = reference(
            components.register(name, operation.response_json_schema, classes, route.alias)
        )
    entities = [components.register_entity(one, route.alias) for one in operation.entities]
    described: dict[str, Any] = {
        "operationId": (
            f"{route.operation_id}_by_body"
            if method == "POST" and "GET" in route.methods
            else route.operation_id
        ),
        "summary": operation.description.split("\n", 1)[0],
        "description": operation.description,
        "tags": [route.alias, operation.layer, *entities],
        "responses": {
            "200": {
                "description": "Answered",
                "content": {"application/json": {"schema": answered}},
            },
            **{
                status: {
                    "description": text,
                    "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/Error"}}
                    },
                }
                for status, text in FAILURES.items()
            },
        },
        "x-sincpro-dto": operation.name,
        "x-sincpro-layer": operation.layer,
        "x-sincpro-role": str(role_of(operation.dto)),
        **operation_security(route.bus, route.operation.dto),
        **operation_tenancy(route.bus, route.operation.dto),
    }
    if only_reads(operation.dto):
        described["x-sincpro-query"] = True
    if entities:
        described["x-sincpro-entities"] = entities
    if isinstance(operation.dto, type) and issubclass(operation.dto, DryRunnable):
        described["x-sincpro-dry-run"] = True
    parameters = [
        {
            "name": name,
            "in": "path",
            "required": True,
            "schema": (lifted.get("properties") or {}).get(name, {"type": "string"}),
        }
        for name in route.path_parameters
    ]
    if method == "GET":
        remaining = {
            **lifted,
            "properties": {
                name: value
                for name, value in (lifted.get("properties") or {}).items()
                if name not in route.path_parameters
            },
        }
        parameters += _query_parameters(remaining, components)
    else:
        described["requestBody"] = {
            "required": False,
            "content": {"application/json": {"schema": input_ref}},
        }
    if parameters:
        described["parameters"] = parameters
    return described


def _changes_operation(
    routes: Sequence[RestRoute], topics_max: int | None
) -> dict[str, Any] | None:
    """The OpenAPI operation of the stream of changes: the topics a client names — `topics_max`
    at most, when the project says so —, answered as Server-Sent Events — each `notice` a topic
    and its position. `x-sincpro-topics` lists what each read's topics start with and the read
    that opens them; none when no read answers a topic."""
    by_dto = {route.operation.dto: route for route in routes}
    noticed = changes.noticed_reads((route.bus, route.operation.dto) for route in routes)
    if not noticed:
        return None
    topics: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
    if topics_max is not None:
        topics["maxItems"] = topics_max
    return {
        "operationId": "changes",
        "summary": "Stream the changes of the topics the reads answer",
        "parameters": [
            {
                "name": "topic",
                "in": "query",
                "required": True,
                "style": "form",
                "explode": True,
                "schema": topics,
            }
        ],
        "responses": {
            "200": {
                "description": "Server-Sent Events: `notice`, a topic and where it stands",
                "content": {
                    "text/event-stream": {
                        "itemSchema": ChangeNotice.model_json_schema(),
                    }
                },
            },
            "404": {"description": "A topic no read answers, or one the caller's does not"},
        },
        "x-sincpro-topics": [
            {"topic": f"{start}{{key}}", "read": by_dto[dto].operation_id}
            for start, _, dto in noticed
        ],
    }


def openapi_document(
    title: str,
    version: str,
    routes: Iterable[RestRoute],
    servers: Iterable[str] = (),
    changes_path: str | None = "/changes",
    changes_topics_max: int | None = None,
) -> dict[str, Any]:
    """The OpenAPI 3.1 document of `routes` — what `RestGateway.openapi()` answers.

        openapi_document("sincpro-rest", "1.0.0", routes, servers=["https://api.acme.bo"])
        ->  {"openapi": "3.1.0", "info": {...}, "paths": {"/billing/...": {"post": {...}}},
             "components": {"schemas": {...}, "securitySchemes": {...}},
             "servers": [{"url": "https://api.acme.bo"}]}

    1. One path item per route, one operation per method it answers — and, at
       `changes_path`, the stream of changes of the topics they answer (`_changes_operation`).
    2. The providers of every guarded bus as `securitySchemes`, once each.
    3. Final: the document, its models under `components/schemas`.
    """
    components = Components("Error")
    components.schemas["Error"] = {"type": "object", "properties": {"error": REFUSAL}}
    paths: dict[str, dict[str, Any]] = {}
    schemes: dict[str, Any] = {}
    listed = list(routes)
    for route in listed:
        item = paths.setdefault(route.path, {})
        for method in route.methods:
            item[method.lower()] = _operation(route, method, components)
        access = AccessControl.of(route.bus)
        for provider in access.providers if access else ():
            scheme = provider.security_scheme()
            if scheme is not None:
                schemes.setdefault(provider.name, scheme)
    streamed = (
        None if changes_path is None else _changes_operation(listed, changes_topics_max)
    )
    if streamed is not None:
        paths[str(changes_path)] = {"get": streamed}
    document: dict[str, Any] = {
        "openapi": OPENAPI_VERSION,
        "info": {"title": title, "version": version},
        "paths": paths,
        "components": {"schemas": components.schemas},
    }
    if schemes:
        document["components"]["securitySchemes"] = schemes
    if servers:
        document["servers"] = [{"url": url} for url in servers]
    return document
