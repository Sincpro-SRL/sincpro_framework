# REST resources

What a project serves over HTTP is written where a reader looks for it: a component is served at
one base the project writes, and every operation it answers takes its route from one table — the
same for every project. A DTO that needs another route says it, and wins. One command prints the
whole table of a running service.

Every block on this page runs, in order, in `tests/docs/test_persistence_guide.py`.

## The three ways a route is decided

| What the project writes | What it gets | When |
|---|---|---|
| `@rest.resource("/orders")` on a component | each operation under `/orders`, by what it is for its entity (the tables below) | a built-in component — `EntityReads`, `EntityEdits`, `EntityConversation`, an `Interaction` — or any Feature answering several DTOs |
| `@rest.get("/orders/{id}/total")` on a DTO, or `api.route(Dto, "GET /orders/{id}/total")` | that route, whoever answers the DTO | one operation the table does not fit; it wins over the resource |
| `@rest()` on a Feature of one DTO | `POST /<dto-name>` — the name in kebab case without `Command`/`Query` —, `GET` for a `ReadOnly` | a single use case whose path does not matter |

Everything is under the bounded context's group: `FastApiGateway([sales])` serves `/sales/…`,
`api.group(sales, prefix="/api", version="v1")` serves `/v1/api/…`. A base named as its context
(`@rest.resource("/pedidos")` on the `pedidos` bus) would be `/pedidos/pedidos/…`: give the group
an empty prefix, `api.group(pedidos, prefix="", version="v1")` → `/v1/pedidos/{id}/…`.

## A component served as a resource

```python
from pydantic import Field

from sincpro_framework import DataTransferObject, UseFramework
from sincpro_framework.context import InMemoryContexts
from sincpro_framework.entrypoints import FastApiGateway, rest
from sincpro_framework.entrypoints.services.route_table import routes, table
from sincpro_framework.interactions import Interaction, InteractionCommand, InteractionQuery


class CartState(DataTransferObject):
    status: str = "new"
    seats: list[str] = Field(default_factory=list)


class PickSeats(InteractionCommand):
    seats: list[str]


class QuoteSeats(InteractionQuery):
    pass


tickets = UseFramework("tickets", log_after_execution=False)
tickets.store_context_in(InMemoryContexts())


@tickets.interaction
@rest.resource("/purchases")
class BuyTicket(Interaction[CartState]):
    @tickets.interaction.operation
    def pick(self, dto: PickSeats) -> int:
        self.state.seats = list(dto.seats)
        return len(dto.seats)

    @tickets.interaction.operation
    def quote(self, dto: QuoteSeats) -> int:
        return 10 * len(self.state.seats)


api = FastApiGateway([tickets])
served = [(method, path) for method, path, *_ in routes(api)]
assert served == [
    ("GET", "/tickets/purchases"),                    # list
    ("POST", "/tickets/purchases"),                   # start
    ("GET", "/tickets/purchases/{id}"),               # read
    ("POST", "/tickets/purchases/{id}/pick"),         # a write of the class
    ("GET", "/tickets/purchases/{id}/presence"),      # presence
    ("PUT", "/tickets/purchases/{id}/presence"),      # heartbeat
    ("GET", "/tickets/purchases/{id}/quote"),         # a read of the class
]
```

`routes(api)` is what the command below prints: method, path, DTO, handler, who may call it, and
what it is for its entity.

## The tables

**A record's reads and edits** (`EntityReads`, `EntityEdits`):

| Role | Route under the base |
|---|---|
| `search` | `GET /orders` |
| `get` | `GET /orders/{id}` |
| `get_many` | `GET /orders/many` |
| `literal_search` | `GET /orders/lookup` |
| `events` | `GET /orders/{id}/events` |
| `export` | `GET /orders/export` |
| `preview` | `POST /orders/preview` |
| `edit` | `PATCH /orders/{id}` |
| `delete` | `DELETE /orders/{id}` |
| `archive` / `restore` | `POST /orders/{id}/archive` · `/restore` |
| `purge` | `POST /orders/purge` |

**A record's conversation** (`EntityConversation`), under the same base as its record:

| Role | Route |
|---|---|
| `timeline` | `GET /orders/{id}/messages` |
| `post_message` | `POST /orders/{id}/messages` |
| `edit_message` | `PATCH /orders/{id}/messages/{message_id}` |
| `change_message` | `POST /orders/{id}/messages/{message_id}/{action}` — `delete`, `restore`, `redact`, `pin`, `unpin` |
| `react_to_message` | `PUT /orders/{id}/messages/{message_id}/reactions/{emoji}` — `{"remove": true}` takes it away |
| `message_revisions` | `GET /orders/{id}/messages/{message_id}/revisions` |
| `follow` | `PUT /orders/{id}/following` — `{"following": false}` stops |
| `mark_read` | `PUT /orders/{id}/read` |

**An interaction** (`Interaction`):

| Operation | Route |
|---|---|
| `start` | `POST /purchases` |
| `list` | `GET /purchases` |
| `read` | `GET /purchases/{id}` |
| a write of the class (`pick`) | `POST /purchases/{id}/pick` |
| a read of the class (`quote`) | `GET /purchases/{id}/quote` |
| `release` — when the class writes one | `POST /purchases/{id}/release` |
| `history` — with `history = N` | `GET /purchases/{id}/history` |
| `heartbeat` / `presence` | `PUT` / `GET /purchases/{id}/presence` |

**Any other operation** of a resource is one of its actions: `POST /orders/{id}/<name>` when its
DTO has an `id`, `POST /orders/<name>` otherwise, `GET` for a `ReadOnly` — `<name>` the DTO's name
in kebab case without `Command`/`Query`.

**The project's language.** Every fixed segment of every table — `messages`, `following`, `read`,
`reactions`, `revisions`, `events`, `presence`, `release`, `history`, `lookup`, … — is the
project's to rename with `segments=`; `{fields}` and the names of a class's own methods stay as
they are:

```python
from sincpro_framework.entrypoints.domain.resources import resource_route

assert resource_route(PickSeats, BuyTicket, "/compras", {"presence": "presencia"}) == (
    "POST",
    "/compras/{id}/pick",
)
assert resource_route(BuyTicket.Heartbeat, BuyTicket, "/compras", {"presence": "presencia"}) == (
    "PUT",
    "/compras/{id}/presencia",
)
```

`@rest.resource("/pedidos", segments={"messages": "mensajes"})` serves a conversation at
`/pedidos/{id}/mensajes`.

The tables live with what they route: `entrypoints.domain.resources.ROUTES` for reads and edits,
`conversations…entity_conversation.ROUTES` for a conversation, `Interaction.resource_route` for an
interaction. A component of the project's own says its routes the same way: a class method
`resource_route(dto) -> "<METHOD> <path>" | None`.

## Ids in the path, everything else in the query or the body

The `{name}`s of a path are fields of the DTO — `{id}`, `{message_id}`, `{action}`. A name that is
not a field is refused when the app is built. A `GET` (and a `DELETE`) reads every other field
from the query string, a field that is not plain (a list, an object, a criteria) as JSON; every
other method reads them from the JSON body, the path's values over the body's. An action whose
fields are all in its path is sent with no body.

```python
from fastapi.testclient import TestClient

http = TestClient(api.app())
buyer = {"baggage": "user_id=ana"}

opened = http.post("/tickets/purchases", json={}, headers=buyer).json()
picked = http.post(
    f"/tickets/purchases/{opened['id']}/pick",
    json={"version": opened["version"], "seats": ["a1", "a2"]},        # id comes from the path
    headers=buyer,
).json()
read = http.get(f"/tickets/purchases/{opened['id']}", headers=buyer).json()
assert (read["version"], read["state"]["seats"]) == (picked["version"], ["a1", "a2"])
assert http.get(f"/tickets/purchases/{opened['id']}/quote", headers=buyer).json()["result"] == 20
```

## A route a DTO says

```python
from sincpro_framework import Feature, ReadOnly


class QueryPurchaseTotals(ReadOnly):         # a ReadOnly: a GET, its fields in the query
    day: str


@rest.get("/purchases/totals/{day}")         # on the DTO: whoever answers it, this route
class QueryPurchaseTotalsByDay(QueryPurchaseTotals):
    pass


@tickets.feature(QueryPurchaseTotalsByDay)
@rest.resource("/purchases")
class PurchaseFigures(Feature):
    def execute(self, dto: QueryPurchaseTotalsByDay) -> None:
        return None


api = FastApiGateway([tickets])
assert ("GET", "/tickets/purchases/totals/{day}") in [
    (method, path) for method, path, *_ in routes(api)
]
api.route(QuoteSeats, "GET /purchases/{id}/price")       # the same, written where the app is
assert ("GET", "/tickets/purchases/{id}/price") in [
    (method, path) for method, path, *_ in routes(api)
]
```

A fixed segment and a parameter at the same place (`/purchases/totals/{day}` beside
`/purchases/{id}/…`) are ordered by the wire: the fixed one is tried first.

## Ask the project what it serves

```text
$ python -m sincpro_framework.entrypoints routes my_service.entrypoints.http.app:api
method  path                                dto              handler    access         role
GET     /tickets/purchases                  BuyTicketList    BuyTicket  open           command
POST    /tickets/purchases                  BuyTicketStart   BuyTicket  open           command
GET     /tickets/purchases/{id}             BuyTicketRead    BuyTicket  open           command
…
```

`find_problems()` on the gateway names a component served on derived paths — a handler that
answers several DTOs with `@rest()` instead of `@rest.resource(base)`; `routes` prints it under
the table, marked `!`.

```python
assert api.find_problems() == []
printed = table(routes(api))
assert printed.splitlines()[0].split() == ["method", "path", "dto", "handler", "access", "role"]
```

`module:name` names a gateway or a list of them. The same table is what the client contract
lists under each operation's bindings, and what OpenAPI documents; a generated client calls
through the contract, so moving a route only regenerates it.

## `RestGateway`

The Starlette host (`rest.md`) publishes every use case at its derived path and takes
`gateway.route(Dto, "GET /x/{id}")`; it does not read `@rest.resource`. A service that wants
resources is served by `FastApiGateway`.
