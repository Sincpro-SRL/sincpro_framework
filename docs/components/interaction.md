# `Interaction[State]`

## 1. What it is for

A state several calls build — a purchase on a phone and a desktop, an assistant a team fills —,
one write at a time, every client of its owner seeing the same version. Not a plan the server
walks (`Pipeline`), not a form over one record (`EntityEdits` drafts).

## 2. What the project writes

```python
@sales.interaction
@rest.resource("/purchases")
class BuyTicket(Interaction[PurchaseState]):
    @sales.interaction.operation
    def validate(self, dto: ValidatePurchase) -> Quote: ...

    def priced(self, seats: list[str]) -> int: ...      # no mark: the class's own
```

## 3. What it gets

The methods it marks, and the base's — `start`, `read`, `list`, `heartbeat`, `presence` (and
`history` with `history = N`) — each a DTO named after the class: `BuyTicket.Read` is the class
`BuyTicketRead`. Every answer is the envelope
`{id, version, topic, state, result, released, expires_at, allowed}`.

## 4. Its REST resource

`POST /purchases` (start), `GET /purchases` (list), `GET /purchases/{id}` (read),
`POST /purchases/{id}/validate` (a write), `GET /purchases/{id}/<read>`, `POST …/release` (when
the class writes `release`), `GET …/history` (with `history = N`), `PUT`/`GET …/presence`. Every
fixed segment in the project's language with `segments=` (`{"presence": "presencia"}`).

## 5. Its events and notices

Each stored write is an `InteractionEvent` handed to `on_event`; its version is told on the
envelope's `topic` (`interaction:<ctx>.<Class>:<owner mark>:<id>`).

## 6. What to override

`may_join`, `on_event`, `start` and `read` (to fill the first state or add a result). Settings:
`owned_by`, `concurrency`, `transitions`, `expires`, `turns`, `on_expired`, `history`. Not to
override: `execute` — the turn and the version are the point.

## 7. The trace of one request

```text
POST /sales/purchases/dues-12/validate {"version": 1, …}
  -> its turn (one write at a time, every replica) -> version 1 is current? else 409
  -> validate() runs, the state stored as version 2, the topic told
  <- {id, version: 2, state, result, allowed}
```

The trace of two people at once: [interactions](../interactions/README.md).

## 8. What `find_problems` checks

`interactions.find_problems(bus)`: `expires` with no `release`; a public method that takes an
interaction's call with no `@bus.interaction.operation`.
