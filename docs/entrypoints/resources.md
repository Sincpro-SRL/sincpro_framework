# Bind a family of operations to a REST resource

A component answers many operations about one thing: a record's reads and edits, its conversation, the
steps of an interaction. `@rest.resource("/customers")` serves them all under one base, each at the
route its meaning gives it, the same in every project. A route the project wants another way is written
on its DTO, and wins.

## The problem: every screen with its own names

The customers' screen needs a list, a record, a form with its preview, a trash, a history and an export:
eleven operations. One developer publishes `POST /getCustomer`, another `GET /customer-list`, a third
`POST /orders/searchByDate`. The web application keeps a table by hand of which address does what, and
each new entity adds eleven lines to it. Nobody chose any of those names. Each one was the first that
came to mind.

## The engineering concept

- [Resource-oriented design](https://google.aip.dev/121): an API is a set of resources with a few
  standard methods, so knowing one resource is knowing all of them.
- [Custom methods](https://google.aip.dev/136): what is no standard method is an action of the resource,
  named by its verb. [Stripe](https://docs.stripe.com/api/invoices/finalize) writes it as
  `POST /v1/invoices/{id}/finalize`.
- What a method means is HTTP's: [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110), and
  [RFC 5789](https://www.rfc-editor.org/rfc/rfc5789) for `PATCH`.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Routers of a view set (Django REST Framework) | A class with `list`, `retrieve`, `update`, and a router that names the routes | The same idea, over a model. Actions are methods of a class of HTTP |
| Resource routes (Rails, Laravel) | `resources :orders` gives seven routes | Seven fixed ones; the rest is written by hand |
| OData, Spring Data REST | The routes come from the schema of the database | Nothing to write. What the database holds is what the API is |
| GraphQL | One address and a schema of types | No routes to name. HTTP's cache and statuses are left out |

## How Sincpro does it, and why

- **The route comes from what the operation is, never from its name.** The DTO says it by its base:
  `Get[Customer, …]` is the `get`, `Archive[Customer]` the `archive`. Renaming one of them moves no
  address.
- **A component says its own.** A conversation and an interaction are not reads or edits of a record, so
  each one declares where its operations go, in the same words.
- **Anything else is an action.** A Command the table does not know is `POST /{id}/ship-order` when its
  DTO has an `id`, and `POST /ship-order` when it has none. A `ReadOnly` is a `GET`.
- **What the project writes wins.** `@rest.get("/customers/{id}/summary")` on a DTO, or `route` where the
  application is composed.
- **The words are the project's.** `segments=` renames the fixed parts of a route: `mensajes` where the
  table says `messages`.

```mermaid
flowchart LR
    DTO["A DTO of the component"] --> Own{"It declares<br/>its route?"}
    Own -- yes --> Route["That route"]
    Own -- no --> Component{"Its component<br/>says one?"}
    Component -- yes --> Table["The table of the component"]
    Component -- no --> Role{"A read or an edit<br/>of a record?"}
    Role -- yes --> Common["The common table"]
    Role -- no --> Action["An action: POST /{id}/name"]
```

## Executable example

### A record's reads and edits

```python
from dataclasses import dataclass

from pydantic import Field

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Edit,
    Entity,
    EntityEdits,
    Get,
    ResponseEdit,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
)
from sincpro_framework.entrypoints import FastApiGateway, rest
from sincpro_framework.entrypoints.entrypoint.route_table import routes, table
from sincpro_framework.interactions import Interaction, InteractionCommand, InteractionQuery


@dataclass
class Customer(Entity):
    name: str = ""


class ResponseCustomer(ResponseRecord):
    customer: Customer


class ResponseCustomers(ResponsePaginatedQuery):
    customers: list[Customer]


class ResponseEditCustomer(ResponseEdit):
    customer: Customer


class QueryGetCustomer(Get[Customer, ResponseCustomer]):
    pass


class QueryCustomers(Search[Customer, ResponseCustomers]):
    pass


class CommandEditCustomer(Edit[Customer, ResponseEditCustomer]):
    pass


sales = UseFramework("sales", log_after_execution=False)
sales.store_context_in(InMemoryContexts())
sales.add_dependency("repository", MemoryRepository())


@sales.feature([QueryGetCustomer, QueryCustomers, CommandEditCustomer])
@rest.resource("/customers")
class CustomerForms(EntityEdits[Customer]):
    pass


def served(gateway: FastApiGateway) -> list[tuple[str, ...]]:
    return [(method, path) for method, path, *_ in routes(gateway)]


api = FastApiGateway([sales])
assert served(api) == [
    ("GET", "/sales/customers"),                      # the search
    ("GET", "/sales/customers/{id}"),                 # one record
    ("PATCH", "/sales/customers/{id}"),               # the form
]
```

### The steps of an interaction

```python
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
assert served(api) == [
    ("GET", "/tickets/purchases"),                    # list
    ("POST", "/tickets/purchases"),                   # start
    ("GET", "/tickets/purchases/{id}"),               # read
    ("POST", "/tickets/purchases/{id}/pick"),         # a write of the class
    ("GET", "/tickets/purchases/{id}/presence"),      # who is there
    ("PUT", "/tickets/purchases/{id}/presence"),      # I am here
    ("GET", "/tickets/purchases/{id}/quote"),         # a read of the class
]
```

The `id` travels in the path, and everything else in the query or in the body.

```python
from fastapi.testclient import TestClient

http = TestClient(api.app())
buyer = {"baggage": "user_id=ana"}

opened = http.post("/tickets/purchases", json={}, headers=buyer).json()
picked = http.post(
    f"/tickets/purchases/{opened['id']}/pick",
    json={"version": opened["version"], "seats": ["a1", "a2"]},
    headers=buyer,
).json()
read = http.get(f"/tickets/purchases/{opened['id']}", headers=buyer).json()
assert (read["version"], read["state"]["seats"]) == (picked["version"], ["a1", "a2"])
quoted = http.get(f"/tickets/purchases/{opened['id']}/quote", headers=buyer).json()
assert quoted["result"] == 20
```

### A route the project writes

On the DTO, whoever answers it, or where the application is composed:

```python
class ResponseTotals(DataTransferObject):
    sold: int


@rest.get("/purchases/totals/{day}")
class QueryPurchaseTotals(ReadOnly):
    day: str


@tickets.feature(QueryPurchaseTotals)
@rest.resource("/purchases")
class PurchaseFigures(Feature):
    def execute(self, dto: QueryPurchaseTotals) -> ResponseTotals:
        return ResponseTotals(sold=2)


api = FastApiGateway([tickets]).route(QuoteSeats, "GET /purchases/{id}/price")
assert ("GET", "/tickets/purchases/totals/{day}") in served(api)
assert ("GET", "/tickets/purchases/{id}/price") in served(api)
```

### What a component served without a base says

`@rest()` on a component gives each operation a route made of its name. It works, and nobody will find
it: the gateway says so.

```python
hidden = UseFramework("hidden", log_after_execution=False)
hidden.store_context_in(InMemoryContexts())
hidden.add_dependency("repository", MemoryRepository())


@hidden.feature([QueryGetCustomer, QueryCustomers])
@rest()
class HiddenForms(EntityEdits[Customer]):
    pass


assert api.find_problems() == []
[advice] = FastApiGateway([hidden]).find_problems()
assert "serve it at one base" in advice

printed = table(routes(api))
assert printed.splitlines()[0].split() == ["method", "path", "dto", "handler", "access", "role"]
```

## Reference

### A record (`EntityReads`, `EntityEdits`)

| The DTO is a | Route under the base |
|---|---|
| `Search` | `GET` |
| `Get` | `GET /{id}` |
| `GetMany` | `GET /many` |
| `LiteralSearch` | `GET /lookup` |
| `DomainEvents` | `GET /{id}/events` |
| `Export` | `GET /export` |
| `PreviewEntity` | `POST /preview` |
| `Edit` | `PATCH /{id}` |
| `Delete` | `DELETE /{id}` |
| `Archive`, `Restore` | `POST /{id}/archive`, `POST /{id}/restore` |
| `Purge` | `POST /purge` |
| anything else | `POST /{id}/<name>` with an `id` in the DTO, `POST /<name>` without; `GET` for a `ReadOnly`. `<name>` is the DTO's in kebab case, without `Command` or `Query` |

What each operation does is in [record operations](../application_components/records.md).

### An interaction

| Operation | Route |
|---|---|
| `start`, `list` | `POST`, `GET` |
| `read` | `GET /{id}` |
| a write of the class, `release` | `POST /{id}/<name>` |
| a read of the class, `history` | `GET /{id}/<name>` |
| `heartbeat`, `presence` | `PUT /{id}/presence`, `GET /{id}/presence` |

See [interactions](../application_components/interactions.md).

### A conversation, an inbox and chats

| Operation | Route |
|---|---|
| The timeline, a new message | `GET /{id}/messages`, `POST /{id}/messages` |
| Edit a message, its revisions | `PATCH /{id}/messages/{message_id}`, `GET /{id}/messages/{message_id}/revisions` |
| Delete, restore, redact, pin, unpin | `POST /{id}/messages/{message_id}/{action}` |
| React | `PUT /{id}/messages/{message_id}/reactions/{emoji}` |
| Follow, mark as read | `PUT /{id}/following`, `PUT /{id}/read` |
| A message a channel received | `POST /{id}/messages/received` |
| `NotificationInbox`: read it, mark it | `GET`, `PUT /read` |
| Chats: open one, a direct one, mine | `POST`, `POST /direct`, `GET /mine` |
| Chats: edit one, its members | `PATCH /{id}`, `PATCH /{id}/members` |

See [conversations](../application_components/conversations.md).

### What the project writes

| Written | Effect |
|---|---|
| `@rest.resource(base, segments=, tags=, deprecated=)` | The base, which starts with `/`; the fixed parts of its routes in other words, `{"messages": "mensajes"}` |
| `@rest.get(path)` on a DTO | Its own route, over any table |
| `gateway.route(Dto, "GET /x/{id}")` | The same, where the application is composed |
| `resource_route(cls, dto)` in a component of the project's | Where its operations go: `"POST /{id}/pay"`, or `None` for the common table |
| `gateway.find_problems()` | The components served without a base |
| `python -m sincpro_framework.entrypoints routes app.http:api` | Every route, with its DTO, its handler, who may call it and what it is for its entity. `command` is anything the project added, a query too |

## What it does not do

- **It leaves nothing of the component out.** Exposing one adds a route per operation, several at once:
  read the printed table after adding it. `exclude=` of the gateway takes one off.
- **It nests no resource under another.** `/customers/{id}/orders` is a route the project writes; the
  orders of a customer are otherwise `GET /orders` with a filter.
- **It is served by `FastApiGateway`.** JSON-RPC, gRPC and MCP call each operation by its name.

[Table of routes](../../sincpro_framework/entrypoints/domain/resources.py) ·
[Tests](../../tests/entrypoints/test_rest_resources.py) ·
[FastAPI](fastapi.md) · [Record operations](../application_components/records.md)
