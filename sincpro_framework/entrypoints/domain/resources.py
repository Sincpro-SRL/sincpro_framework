"""A resource: one base the project writes, and the route of each operation under it, read off what
the operation is for its entity — the same table for every project.

    @rest.resource("/orders")
    class OrderReads(EntityEdits[Order], Feature): ...

    | Role             | Route under the base   |
    |------------------|------------------------|
    | search           | GET    ""              |
    | get              | GET    /{id}           |
    | get_many         | GET    /many           |
    | literal_search   | GET    /lookup         |
    | events           | GET    /{id}/events    |
    | export           | GET    /export         |
    | preview          | POST   /preview        |
    | edit             | PATCH  /{id}           |
    | delete           | DELETE /{id}           |
    | archive          | POST   /{id}/archive   |
    | restore          | POST   /{id}/restore   |
    | purge            | POST   /purge          |

A component that answers operations the core does not know — a record's conversation, an
interaction — says the route of each of its DTOs (`resource_route(dto)` on the handler), in the
same words. Any other operation is an action of the resource, Stripe's way: `POST /{id}/<name>`
when its DTO names a record (`id`), `POST /<name>` otherwise — `GET` for a `ReadOnly` —, `<name>`
the DTO's name in kebab case without `Command`/`Query`.

A fixed segment of a table is the project's to rename: `@rest.resource("/pedidos",
segments={"messages": "mensajes"})` serves `GET /pedidos/{id}/mensajes`.

A route is written `"<METHOD> <path>"`, the path's `{name}`s the DTO's fields: what a route a DTO
declares (`@rest.get(...)` on the DTO, `gateway.route(Dto, "GET /x/{id}")`) also says, and it
wins over the table.
"""

from collections.abc import Callable, Mapping
from typing import Any

from sincpro_framework.common.naming import kebab
from sincpro_framework.entrypoints.domain.bindings import HttpMethod
from sincpro_framework.introspection.entity_tags import Role, role_of
from sincpro_framework.sincpro_abstractions import ReadOnly

ROUTES: dict[Role, str] = {
    Role.SEARCH: "GET ",
    Role.GET: "GET /{id}",
    Role.GET_MANY: "GET /many",
    Role.LITERAL_SEARCH: "GET /lookup",
    Role.EVENTS: "GET /{id}/events",
    Role.EXPORT: "GET /export",
    Role.PREVIEW: "POST /preview",
    Role.EDIT: "PATCH /{id}",
    Role.DELETE: "DELETE /{id}",
    Role.ARCHIVE: "POST /{id}/archive",
    Role.RESTORE: "POST /{id}/restore",
    Role.PURGE: "POST /purge",
}
"""The route of each framework read and edit of one entity under its resource's base."""


def route_parts(spec: str) -> tuple[HttpMethod, str]:
    """`"GET /orders/{id}"` as its method and its path — a path left out is the base itself.

    route_parts("GET /orders/{id}")   ->  ("GET", "/orders/{id}")
    route_parts("GET ")               ->  ("GET", "")
    """
    method, _, path = spec.strip().partition(" ")
    method = method.upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ValueError(
            f"{spec!r} is no route: write it '<METHOD> <path>' — 'GET /orders/{{id}}'"
        )
    return method, path.strip()  # type: ignore[return-value]


def action_route(dto: type) -> str:
    """The route of an operation the table does not name: an action of the resource.

    action_route(CommandShipOrder)     ->  "POST /{id}/ship-order"     # it has `id`
    action_route(CommandImportOrders)  ->  "POST /import-orders"
    action_route(QueryOverdueOrders)   ->  "GET /overdue-orders"       # a ReadOnly
    """
    name = dto.__name__.removeprefix("Command").removeprefix("Query") or dto.__name__
    method = "GET" if issubclass(dto, ReadOnly) else "POST"
    fields = getattr(dto, "model_fields", {})
    return f"{method} {'/{id}' if 'id' in fields else ''}/{kebab(name)}"


def resource_route(
    dto: type, handler: type, base: str, segments: Mapping[str, str] | None = None
) -> tuple[HttpMethod, str]:
    """Where `dto` is served under `base`: what its handler says for it, else the table by its
    role, else an action of the resource — each fixed segment renamed by `segments`.

        resource_route(QueryGetOrder, OrderReads, "/orders")         ->  ("GET", "/orders/{id}")
        resource_route(CommandPostOrderMessage, OrderTalk, "/orders")
            ->  ("POST", "/orders/{id}/messages")                     # the conversation says it
        resource_route(CommandPostOrderMessage, OrderTalk, "/pedidos", {"messages": "mensajes"})
            ->  ("POST", "/pedidos/{id}/mensajes")
    """
    said: Callable[[type], str | None] | None = getattr(handler, "resource_route", None)
    spec: Any = said(dto) if callable(said) else None
    if spec is None:
        role = role_of(dto)
        spec = ROUTES.get(role) if isinstance(role, Role) else None
    method, path = route_parts(spec or action_route(dto))
    renamed = (segments or {}).get
    path = "/".join(renamed(part, part) for part in path.split("/"))
    return method, f"{base.rstrip('/')}{path}" or "/"
