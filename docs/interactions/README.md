# Interactions: one place for a process several calls build

Some work is not one call. A person picks seats, changes them, holds two, pays — from a phone,
then from a desktop. A team fills an assistant together. A screen recomputes as fields change.
Written as N Features, each reads and writes a piece of the same thing, and nobody can read the
process in one place.

An **Interaction** is that one place: a class whose **state** every client of its owner shares,
and whose **methods** are the operations on it — run one at a time per interaction, as Orleans, Dapr
and Durable Entities run theirs, with timers, and writable by id from anywhere that knows it.

```text
client (phone)  ──┐                         ┌─ feature_bus: QuoteSeats, HoldSeat (the atomic work)
client (desktop) ─┼─> sales.BuyTicket.validate ──> self.state (in the context store, versioned)
another user  ────┘                         └─ continue_with: one use case once the state is stored
```

| You need | Use |
|---|---|
| One call that does one thing | a `Feature` |
| A plan the server walks, that resumes where it failed | a `Pipeline` ([core/pipelines.md](../core/pipelines.md)) |
| A form's values kept while one record is edited | `Edit` + drafts ([persistence](../persistence/README.md)) |
| **A state clients build over many calls, in any order, alone or together** | **an `Interaction`** |

## 1. Write one

```python
from pydantic import Field

from sincpro_framework import DataTransferObject
from sincpro_framework.interactions import Interaction, InteractionCommand


class PurchaseState(DataTransferObject):          # what every client sees
    status: str = "new"
    seats: list[str] = Field(default_factory=list)
    total: int | None = None


class ValidatePurchase(InteractionCommand):       # carries id and version for you
    seats: list[str]


class HoldPurchase(InteractionCommand):
    seat: str


class ReleasePurchase(InteractionCommand):
    pass


@sales.interaction
class BuyTicket(Interaction[PurchaseState]):
    @sales.interaction.operation
    def validate(self, dto: ValidatePurchase) -> Quote:
        quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
        self.state.seats = dto.seats
        self.state.total = quote.total
        self.state.status = "quoted"
        return quote

    @sales.interaction.operation
    def hold(self, dto: HoldPurchase) -> HeldSeat:
        return self.feature_bus(CommandHoldSeat(seat=dto.seat), HeldSeat)

    @sales.interaction.operation
    def release(self, dto: ReleasePurchase) -> None:
        for seat in self.state.seats:
            self.feature_bus(CommandFreeSeat(seat=seat))
        self.state.status = "released"
```

That is all of it:

- **Each method marked `@sales.interaction.operation` is an operation** — one use case of the
  bus, named by its DTO (`sales.ValidatePurchase`), on every wire the class is published on. It
  takes one DTO: an `InteractionCommand` writes, an `InteractionQuery` only reads. A public
  method with no mark is the class's own, called only by it; `find_problems(bus)` names one that
  takes an interaction's call, most likely a forgotten mark. The mark is written above any
  other decorator of the method, by the bus the class is registered on.
- **`self.state` is the shared state.** Change it — in place too (`self.state.seats.append(…)`):
  when the method returns, the base compares it with what it read and stores it if it changed.
  A write that changes nothing stores nothing, and the version stays.
- **`start`, `read`, `heartbeat`, `presence` and `list` are methods of `Interaction`** — open
  the base and each is there, with what it does. The base answers them for a class that does not
  write them, each with a DTO named after the class: `BuyTicket.Start`, `BuyTicket.Read`,
  `BuyTicket.Heartbeat`, `BuyTicket.Presence`, `BuyTicket.List`. A class that writes `start` or
  `read` has its own; `history = 50` adds `BuyTicket.History`.
- **Dependencies are injected** as in any ApplicationService: `self.prices`, typed by the
  bounded context's base (section 5).
- **The atomic work stays in Features**, through `self.feature_bus`. A seat two buyers want is
  the Feature's to refuse, not the interaction's.

## 2. What a client does

Every operation answers the same envelope — the state every client now sees, what the method
returned, and what the client may call next:

```json
{"id": "01a25…", "version": 7, "topic": "interaction:sales.BuyTicket:9f2c…:01a25…",
 "state": {"status": "quoted", "seats": ["a1"], "total": 10},
 "result": {"total": 10}, "released": false, "expires_at": "2026-12-09T15:30:00Z",
 "allowed": ["hold", "validate", "release"]}
```

`allowed` is what a screen enables: the writes `transitions` allow from this status, and
`release` — none once released. A `heartbeat` answers who is here in `result`, so a client polls
one call.

Its type is the class and the method: `BuyTicketValidateAnswer`, an
`InteractionAnswer[PurchaseState, Quote]`. OpenAPI and the client contract publish one per
operation.

The calls, as a client writes them with `@sincpro/client-framework` — each operation a member,
the id and the version sent by themselves:

```ts
import { interactionSession, restOperations, restTransport } from "@sincpro/client-framework";
import { api } from "./generated/client";                  // generated from the contract

const operations = restOperations(restTransport({ base: "/v1", headers: session }));
// api.buyTicketInteraction: the class's operations, grouped as `<camelCase class>Interaction`
const purchase = interactionSession(operations, api.buyTicketInteraction, redraw);
await purchase.start({});                                   // opens one
await purchase.validate({ seats: ["a1"] });                 // id + last version go by themselves
purchase.snapshot();                                        // { id, version, topic, state, allowed, present }
// purchase.beat(clientId, activity) is the session's heartbeat; purchase.read / list as members
await purchase.beat("phone", "paying");                     // who is here, and what each is doing
await purchase.release({});
```

**Reaching one process by a shared name.** A `start` that sends its own `id` opens the
interaction under it — or, when it is already open for that owner, joins it: `start` does not
run again, `may_join` is asked, and the state is answered. Everybody who names
`dues-2026-12` lands in the same one, with no id passed around:

```ts
const dues = interactionSession(operations, api.duesInteraction, redraw);
await dues.start({ id: "dues-2026-12" });                    // opens or joins
```

Two clients that start the same id at the same moment: one opens it, the other gets a 409 and
its next `start` joins.

**Hearing it change.** Every answer carries the interaction's `topic`
(`interaction:sales.BuyTicket:<owner mark>:<id>` — the mark a digest of its owner, so two
tenants that share an id never hear each other). Each version stored is told on it as a `ChangeNotice` — the
topic and the version, never the state — where the context is saved. A screen that holds the
envelope listens on `GET /changes?topic=…` and reads again when the version told is not the one
it holds:

```ts
const live = new EventSource(`/changes?topic=${encodeURIComponent(envelope.topic)}`);
live.addEventListener("notice", (e) => {
  if (JSON.parse(e.data).position !== String(envelope.version)) read();   // the same read
});
```

The stream opens the topic by calling `read` as the caller: another owner's interaction is a 404,
before any stream. Every device and every replica that shares the store is told; a dropped
interaction is told with an empty position ([a stream of changes](../entrypoints/changes.md)).

**Finding what is open.** `list` answers the owner's open interactions — not expired, not
released, those `may_join` lets the caller into —, the most recently written first, each with
`id`, `version`, `state` and `expires_at`.

Over REST an interaction is a resource: `@rest.resource("/purchases")` on the class serves
`POST /purchases` (start), `GET /purchases` (list), `GET /purchases/{id}` (read) and each write as
an action, `POST /purchases/{id}/validate` — the whole table in
[REST resources](../entrypoints/resources.md). Over JSON-RPC and MCP, one method or tool each. The contract tells a
client everything it needs: each operation carries `interaction` and `member`
(`"BuyTicket"`, `"validate"`), and an `interactions` section describes each class:

```json
"interactions": {
  "BuyTicket": {
    "state": "PurchaseState",
    "owned_by": ["tenant_id", "tenant_ids", "user_id"],
    "concurrency": "versioned",
    "transitions": {"new": ["validate"], "quoted": ["hold", "validate"]},
    "expires": "PT900S",
    "operations": ["sales.BuyTicketHeartbeat", "sales.BuyTicketPresence", "sales.BuyTicketRead", "sales.BuyTicketStart", "sales.HoldPurchase", "sales.ReleasePurchase", "sales.ValidatePurchase"]
  }
}
```

### What can go wrong, and what the client does

| Answer | Kind | Why | The client |
|---|---|---|---|
| 409 | `conflict` (`EntryConflict`) | Another device or user wrote since this client read | `read`, show the new state, let the person decide again |
| 422 | `invalid` | A write without `version` (`VERSIONED`), an `activity` not allowed, no `id` | Fix the call: always send the last `version` answered |
| 404 | `not_found` (`InteractionNotFound`) | Not this owner's, never started, or expired | Start a new one — or `start` the same id, which opens it again |
| 409 | `in_progress` (`InteractionBusy`) | Another write of this interaction held its turn past `turn_timeout` | Call again |
| 403 | `permission_denied` (`InteractionRefused`) | `may_join` said no | Tell the person they are not part of it |
| 409 | `conflict` (`TransitionNotAllowed`) | `transitions` do not allow this method now, or it was released | Show what is allowed from `state.status` |

A `heartbeat` never moves the version, so a client may beat every few seconds without ever
making another client's write lose.

### Two people writing at once, step by step

Two people share one interaction when its owner is not one person: `owned_by = Owner.BY_TENANT`
(everybody of the company) — the default is one user, on any of their devices.

```text
Ana (desktop)                          server                                  Luis (phone)
POST /purchases {id:"dues-12"}   ──>   opens dues-12, v1, tells the topic
                                 <──   {id, version:1, topic, allowed}
                                                                   POST /purchases {id:"dues-12"}
                                       already open: may_join(Luis) → joins
                                                                   {id, version:1, topic} ──>
POST /purchases/dues-12/validate {version:1}
                                       in its turn: v1 is current → runs, stores v2,
                                       tells the topic at "2" once committed
                                 <──   {version:2, state, allowed}
                                       GET /changes: "2" ≠ the 1 Luis holds   ──> notice
                                                                   GET /purchases/dues-12 → v2
                                                                   POST …/hold {version:1}
                                       v1 is no longer current → 409 conflict ──> reads v2 again,
                                                                                  shows what won
```

What makes it safe is in the base, not in the class: the turn (one write of an interaction at a
time, on every replica), the version every write sends, the owner's mark in the topic, and the
notice told once the write is stored.

## 3. Who shares it

Whose an interaction is comes from the **context of the call** — the token, the headers — never
from a field the client writes. `owned_by` names the context keys:

| `owned_by` | Shared by | Example |
|---|---|---|
| `Owner.BY_TENANT_AND_USER` (default) | One person, all their devices | A purchase on a phone and a desktop |
| `Owner.BY_TENANT` | Everybody in the company | An assistant a team fills together |
| `()` | Everybody | A public board |
| `("api_key",)` | Whoever the call names with that key | A partner integration |

Within those, `may_join` decides who takes part — `self.state` is the stored state:

```python
class Room(Interaction[RoomState]):
    owned_by = Owner.BY_TENANT

    def may_join(self, dto) -> bool:
        return self.context.get(ContextKey.USER_ID) in self.state.guests
```

Open by default: anyone the owner lets in takes part, until the project says otherwise.

### Two writers at once

| `concurrency` | A write | Use it when |
|---|---|---|
| `Concurrency.VERSIONED` (default) | must send the `version` it read; an older one loses | People decide on what they saw: a price, a seat |
| `Concurrency.LATEST` | may leave `version` out and applies to what is stored now | Each write adds on its own: items to a list, a counter |
| `Concurrency.MERGE` | over a version that moved, still applies when the state's top-level fields it changes were not changed since | Several people on one form, each on their own fields |

Under `MERGE` two people who change different fields of one state from the same version both
win; the second on a field the first already changed loses with `EntryConflict`, as under
`VERSIONED`. What each write changed is kept for the last 50 writes — the limit of how far back a
version merges.

Either way nothing is overwritten unseen. Each write runs in the interaction's **turn**
(`turns = Turns.ONE_AT_A_TIME`, the default): a lease on its id in the context store, so a second
write — from another device, another replica — waits for the first and reads what it stored. A
`LATEST` write therefore never loses; a `VERSIONED` one loses only to what its client had not
seen. `Turns.CONCURRENT` runs writes as they arrive and lets the version decide. A wait longer
than `turn_timeout` (10 seconds) is `InteractionBusy`. Reads never wait.

A write may carry a **`call_id`** — the client's key for this call: sent again after a timeout or
a double click, it runs once and answers its first result (`Idempotency-Key`).

## 4. The rest of what a class may say

```python
class BuyTicket(Interaction[PurchaseState]):
    transitions = {"new": {"validate"}, "quoted": {"validate", "hold"}}   # optional
    expires = timedelta(minutes=15)                                       # optional
    presence_ttl = timedelta(seconds=15)
    activities = frozenset({"picking", "paying"})                         # optional
    on_expired = OnExpired.RESTART                                        # the default
```

- **`transitions`** — the writes allowed from each `state.status`. Without it, every write runs
  in any order: the process need not have a shape. A read, `release` and presence are never
  gated. A name the class does not have is refused when Python reads the class.
- **`release`** — how an interaction ends and gives back what it held. It runs from any status,
  once: after it, the interaction is read and never written, and a second `release` runs
  nothing. An interaction need not end at all.
- **`expires`** — every write moves the deadline. Past it only `release` sees the interaction.
  `BuyTicket.sweep(bus)`, from a cron with no user in play, gives back what **every owner**
  holds — a user who never came back included: each `release` runs inside its owner's context.
  A class without `release` has its expired entries dropped, and what was released before is
  dropped past its deadline. `scope=Sweep.OWNER_IN_PLAY` sweeps only the owner the context
  names (a cron per tenant). A sweep reads only what is due: each owner keeps an index of its
  open interactions with the moment each is due — its deadline or its earliest timer —, so a
  thousand open carts with an hour to go cost one read of the index, not a thousand. Two sweeps
  at once may both call `release`: what it gives back is a Feature's, and a Feature answers a
  repeat.
- **`on_expired`** — what a `start` that names an expired id does. `OnExpired.RESTART` releases
  it — its `release` runs once — and opens it again under the same id, so a name clients share
  (`dues-2026-12`) always answers; `OnExpired.REFUSE` keeps the id taken until the sweep.
- **`self.schedule(after, dto)`** — inside a write, run one of the class's own writes on this
  interaction once `after` has passed: a hold that lets the seats go after ten minutes, a reminder.
  Stored with the state; `sweep` fires each one due, as the owner, over the latest state, once
  (its id is the call's `call_id`). A released interaction fires nothing more.
- **`BuyTicket.signal(bus, dto)`** — a write from anywhere that knows the id: an event
  subscriber, a webhook, a cron. It runs as the owner that opened the interaction, over its latest
  state, in its turn — no version, no owner in play needed:

  ```python
  @payments.feature([PaymentConfirmed])
  class ConfirmPurchase(Feature):
      def execute(self, event: PaymentConfirmed) -> None:
          BuyTicket.signal(self.bus, MarkPaid(id=event.purchase_id, call_id=event.id))
  ```

  The event's id as `call_id` makes a redelivered event run once. A named id two owners opened
  — two tenants' `dues-2026-12` — is signalled inside the context of the one it is for
  (`with bus.context({"tenant_id": "acme"}):`); outside any, it is refused rather than run as
  either.
- **`history = 20`** — the last writes are remembered: version, method, who, when and the
  fields each changed — answered by a generated `history` operation (`BuyTicket.History`),
  newest first. None are kept by default.
- **`on_event(self, event)`** — each stored write, once the call answered, as an
  `InteractionEvent`: `change` (`STARTED`, `CHANGED` by a client, `SIGNALED` by the server —
  a timer or a signal —, `RELEASED`), `version`, `member` and the top-level `fields` it changed.
  Publish it, audit it, tell another context:

  ```python
  def on_event(self, event: InteractionEvent) -> None:
      self.publisher.publish(event)
  ```

  A failure there is logged and never undoes the write: it is already stored.
- **`continue_with(dto)`** — after the state is stored (`self.save()`), run one more use case on
  the bus: a Feature, an ApplicationService, a `Pipeline` whose `run_id` the state keeps.
- **`BuyTicket.state_of(id)`** — another use case of the context reads the state the clients
  built. Changing it is one of the class's operations: the class stays the one place that writes.

**The sweep a project cannot forget.** `interaction_sweeps(bus)` is a cron registry with one
cron per interaction the bus registered, each calling its `sweep` every minute (`every=`):

```python
from sincpro_framework.entrypoints.adapters.cron import CronGateway, interaction_sweeps

CronGateway([interaction_sweeps(sales)]).run()
```

A `CronRuns` the replicas share runs each tick once. `find_problems(bus)` names what a review
should look at:

- interactions saved in this process's memory because no store was set — a restart loses every
  open one;
- an interaction that expires and writes no `release`, so what it holds outside the store is
  never given back;
- a deadline longer than the store keeps an entry (`entry_ttl`, 7 days by default): the entry is
  gone first and `release` never runs;
- a public method that takes a call but carries no operation mark.

**Where they are stored, and for how long.** The interactions are the `interactions` section of
the context's store: the one store, or one of their own —
`store_context_in(redis, interactions=KeyValueContexts(DatabaseKeyValue(database, "interactions"),
entry_ttl=timedelta(days=90)))`. An entry lasts the store's `entry_ttl` after its last write; an
interaction without `expires` lives that long past its last write and is then gone without
`release` — give it `expires` and a `release` when it holds something.

Every mistake in the class body — a method without a DTO, a heartbeat whose DTO names no client,
a graph without `status` — is a `ProgrammingError` when Python reads the class, not on a
client's first call.

## 5. Extending it

**Write a generated operation yourself** to add to it: `def start(self, dto: StartRoom)` fills
the first state; `def read(self, dto: ReadRoom)` answers a result of its own.

**A bounded context's own base** keeps what all its interactions share, stays generic, and
types the context's dependencies, as its `Feature` and `ApplicationService` do:

```python
StateT = TypeVar("StateT", bound=DataTransferObject)


class SalesInteraction(Interaction[StateT], SalesDependencies, Generic[StateT]):
    owned_by = Owner.BY_TENANT

    def may_join(self, dto) -> bool:
        return "sales" in (self.context.get("roles") or [])


@sales.interaction
class BuyTicket(SalesInteraction[PurchaseState]): ...
```

**What it is built from** is public for a tool that reads it: `BuyTicket.declaration` lists the
state, each `InteractionMethod` (method, `MethodKind`, DTO, answer) and the settings.

## Why it is built this way

**One class, not N use cases.** The process is read top to bottom in one file: its state, what
each call does to it, what is allowed when. The Features it calls stay small and reusable.

**The state lives in the context store**, where drafts and pipeline runs live: on a shared store
(`KeyValueContexts` over Redis) it survives a restart and every replica reads the same one; in
memory, it lives as long as the process. It is owned the way everything the
context saves is owned — by the keys of the call, so one person never reads another's.

**Nested documents outside the context's codec.** Presence, each owner's index and the owners
index are the framework's own JSON, merged atomically in the store's key-value section: a
context's codec carries one level of simple values, as a header does, and would drop them on
Redis.

**An index of what is open, never a listing of a folder.** A key-value store lists nothing: what
is open, and when each is due, is written beside it — spread over shards, so an owner with
thousands open rewrites a sixteenth of its index per write and owners that start at once seldom
touch the same document. A listing reads the index; a sweep reads only what is due; an owner
leaves the owners index with its last interaction; the owners of each id are kept together, so
a signal never runs as the wrong one.

**One turn per interaction, and a version.** A write waits for the one running on the same interaction —
nothing else, never a read —, so two writes never interleave and a `LATEST` write never loses;
the version still tells a client that decided on what it had not seen. Presence is a document
apart, so saying "I am here" never races a write.

**Timers and signals in the state.** What an interaction does later, and what the world tells it, run
as its own writes: the same checks, the same turn, the same answer. Nothing runs beside the
class.

**Typed answers per operation.** A generated client knows what `validate` returns, and what the
state looks like after it, without reading the server.

**The application tells; the wire carries; the client reads.** A write stores the state and
tells its topic where the context is saved — the store every replica shares, which wakes the
waiting streams when it can (Redis, Postgres). The stream carries a topic and a version, never
the state: a client reads it through `read`, as the caller, so it never sees what a read would
refuse, and stays a REST client that holds a snapshot.

**Events after the write, never inside it.** `on_event` runs once the call answered, from what
was stored: a subscriber that fails cannot undo a write a client already saw.

Code: `sincpro_framework/interactions` — `domain/` (the calls, the declaration, the methods),
`domain/events.py` (`InteractionEvent`), `adapters/entries.py` (the store), `services/` (start,
operate, heartbeat, presence, history, sweep), `entrypoint/interaction.py` (the class),
`entrypoint/problems.py` (`find_problems`), `mixins/bus_interactions.py` (`@bus.interaction`);
the cron in `entrypoints/adapters/cron/interaction_sweeps.py`, the stream in
`entrypoints/infrastructure/changes.py`. Tests: `tests/interactions/`.

