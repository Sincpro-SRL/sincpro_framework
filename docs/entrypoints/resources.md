# Bind a family of operations to a REST resource

A resource binding assigns one base path to the supported operations of an application component. The operation role contributes to deriving the method and path, and explicit bindings can select a different route.

## Why bind a family of operations together?

An editor can expose reads and commands concerning the same resource. A shared resource binding keeps their public paths related while each operation retains its own DTO, handler and access decision. Verify the derived bindings when adding a new role to the component.

Review the discovered surface after binding a component. A registration may answer several DTOs and exposing the component can add several routes at once.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### A component served as a resource

```python
from pydantic import Field

from sincpro_framework import DataTransferObject, UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.entrypoints import FastApiGateway, rest
from sincpro_framework.entrypoints.entrypoint.route_table import routes, table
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

### The tables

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

### Ids in the path, everything else in the query or the body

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

### A route a DTO says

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

### Ask the project what it serves

```python
assert api.find_problems() == []
printed = table(routes(api))
assert printed.splitlines()[0].split() == ["method", "path", "dto", "handler", "access", "role"]
```
