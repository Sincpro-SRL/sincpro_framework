# Interactions

An interaction is one place for a process that several calls build: its state, shared by every
client of its owner, and the operations on that state. `Interaction[State]` is a class whose
marked methods become use cases of the bus. The framework stores the state in the context store,
runs one write at a time per interaction, checks the version each client read, and tells open
screens when the state moved.

It is the backend's live context: an application layer that keeps state. The client talks to the
interaction; the interaction reads and writes what it needs — through the Features and
ApplicationServices of its context, or directly through the repositories, adapters and
infrastructure it holds — and keeps, between calls, what the process has gathered so far.

```mermaid
flowchart LR
    Client["Clients (N at once)"] --> Interaction["Interaction<br/>state in the context:<br/>process memory or a store"]
    Interaction --> Features["Features, ApplicationServices"]
    Features --> Persistence["Persistence"]
    Interaction --> Direct["Repositories, adapters,<br/>infrastructure"]
```

Why a team reaches for one:

- **Fast to change.** The state is a DTO kept in the context, not a table: its shape changes
  with the screen, and no migration follows.
- **Stateful, end to end.** What the process gathered — the step reached, the choices made, the
  rows picked — stays on the server between calls, for every client of the owner.
- **Many clients, one state.** N people or devices operate the same state; the turn and the
  version keep each write whole and tell each screen to read again.
- **It can do what a use case does.** An operation may read and save through the repositories it
  holds, in one unit of work — the operation is then the transaction, at runtime —, or call a
  Feature through `self.feature_bus`.
- **It lives as long as needed.** In process memory it lives as long as the process; on a shared
  store it survives a restart and every replica sees it. `expires` ends one left idle.

## The problem

Treasury approves supplier payments in two steps. Ana opens the review of payment PAY-7 on her
desktop and adds a note: "Invoice matches the purchase order". Luis opens the same review on his
phone a minute later and approves it. Ana, still looking at the screen she loaded before Luis's
approval, adds a second note that contradicts the approval.

Written as separate Features, each call loads a row, changes a piece of it and saves it. Ana's
second note overwrites Luis's approval because neither call checked what the other wrote (a lost
update). A double tap on "approve" approves twice. A review abandoned at lunch keeps the payment
locked forever, because nothing ends it. The rules of the process, which step is allowed after
which, are spread over five handlers, and nobody can read the process in one place.

## The engineering concept

The industry name is a **virtual actor** or **durable entity**: an addressable object with state,
whose operations run one at a time per identity. Microsoft Orleans calls it a
[grain](https://learn.microsoft.com/en-us/dotnet/orleans/grains/), Dapr an
[actor](https://docs.dapr.io/developing-applications/building-blocks/actors/actors-overview/),
Azure Functions a [durable entity](https://learn.microsoft.com/en-us/azure/azure-functions/durable/durable-functions-entities).
Three more established patterns complete it:

- [Optimistic Offline Lock](https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html)
  (Fowler): each write names the version it read and loses when another write came first; HTTP
  expresses the same rule with [conditional requests](https://www.rfc-editor.org/rfc/rfc9110#name-conditional-requests).
- [Server Session State](https://martinfowler.com/eaaCatalog/serverSessionState.html) (Fowler):
  the state of a conversation with a client lives on the server, not in the client.
- An idempotency key per call, the idea behind the HTTP
  [`Idempotency-Key` header](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/):
  a retried call runs once and answers what it answered the first time.

## How the industry solves it

| Approach | How it works | Trade-off |
|---|---|---|
| Orleans grains, Dapr actors | The runtime activates one instance per identity on one node, runs its turns one at a time, persists state through a provider, offers timers and reminders | Strong single-writer model. Needs the actor runtime and its placement service in the deployment. |
| Durable entities, Temporal workflows | Operations are signals to a durable object; the runtime records history and replays it | Durable and observable. The code follows the engine's determinism rules and the engine is part of the deployment. |
| Session table plus row lock or ETag | Each handler reads the row, checks a version or locks it, writes it | No new infrastructure. Every handler repeats the concurrency, ownership and expiry code. |
| Client-side state (Redux, a form store) | The browser holds the process state and sends it whole at the end | Simple server. A second device or a second person never sees the same state. |

## How Sincpro does it, and why

**One class, read top to bottom.** The state model, each operation, the allowed transitions and
the expiry live in one class. Each method marked `@treasury.interaction.operation` is a use case of
the bus, named by its DTO, on every wire the bus is served on. An unmarked method is the class's
own helper.

**The state lives in the context store, not in an activated object.** Each call loads the state
from the store section `interactions`, runs the method and stores the new state when it changed.
Any replica serves any call; there is no placement or activation. In memory
(`InMemoryContexts`) the state lives as long as the process; on a shared store
(`KeyValueContexts` over Redis or a database) every replica reads the same state and survives a
restart.

**Whose an interaction is comes from the call's context.** `owned_by` names the context keys that
own it: by default one user within a tenant (`Owner.BY_TENANT_AND_USER`), so a phone and a
desktop share it; `Owner.BY_TENANT` lets every user of the tenant take part; `()` makes it
everybody's. The client never writes the owner. `may_join` narrows who takes part inside it.

**A turn and a version.** Each write takes the interaction's turn, a lease on its id in the
store, so two writes never interleave on any replica (`Turns.ONE_AT_A_TIME`). Each write also
names the version it read (`Concurrency.VERSIONED`): a write decided on a state the client had
not seen loses with `EntryConflict`. `Concurrency.LATEST` applies writes to the stored state, and
`Concurrency.MERGE` accepts a write over a moved version when the top-level fields it changes were
not changed since. Reads never wait for a turn.

**It writes where the write belongs.** The interaction holds the process state: notes, the step
reached, who approved. The payment, its status and its aggregate version belong to the domain
repository. An operation may save the payment itself, through a repository it holds, in one unit
of work — right for a write only this process makes: archive, deactivate, deliver. When another
use case needs the same write — a REST call, an event, another interaction —, the operation
calls the Feature that makes it through `self.feature_bus`, so one place checks the invariant;
the example below does so for the approval. The interaction version and the aggregate version
speak about different objects, and both are checked.

**The live stream says "read again".** Every stored version is told on the interaction's topic
(`interaction:treasury.PaymentReview:<owner mark>:<id>`) as a `ChangeNotice` carrying the version,
never the state. A screen reads again through `read`, as the caller. The owner mark is a digest of
the owner, so two tenants that share an id never hear each other.

**What happens later runs as the class's own writes.** `schedule(after, dto)` stores a timer with
the state; `signal(treasury, dto)` writes from a webhook or an event subscriber as the owner that
opened it; `sweep(treasury)` fires due timers and releases expired interactions. Each runs the same
checks, in the same turn, and answers the same envelope.

A [pipeline](pipelines.md) fits a sequence the server walks and resumes. A [draft](drafts.md)
fits a form's unfinished values for one record. An interaction fits a state that clients build
over many calls, in any order, alone or together.

<a id="review-flow"></a>

## The flow of a review

```mermaid
sequenceDiagram
    participant Ana as Ana (desktop)
    participant Review as PaymentReview
    participant Store as Context store
    participant Feature as ApprovePayment
    participant Luis as Luis (phone)
    Ana->>Review: StartReview(id="review-PAY-7")
    Review->>Store: open at v1, notice on the topic
    Luis->>Review: StartReview(id="review-PAY-7")
    Review-->>Luis: already open: may_join, answers v1
    Luis->>Review: AddNote(version=v1)
    Review->>Store: take the turn, v1 is current, store v2, notice
    Ana->>Review: AddNote(version=v1)
    Review-->>Ana: EntryConflict: read again
    Luis->>Review: Approve(version=v2, call_id)
    Review->>Feature: CommandApprovePayment
    Feature-->>Review: approved (domain commit)
    Review->>Store: store v3, notice
```

## Executable example

The example keeps the interaction state in `InMemoryContexts` and the payment in a dictionary
that stands in for the domain repository.

### The domain Feature and the interaction

```python
from datetime import UTC, datetime, timedelta

from pydantic import Field

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.context import EntryConflict, Owner, use_context
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.interactions import (
    Interaction,
    InteractionCommand,
    InteractionNotFound,
    TransitionNotAllowed,
    find_interaction_problems,
)

treasury = BoundedContext("treasury", log_after_execution=False)
treasury.store_context_in(InMemoryContexts())
PAYMENTS = {"PAY-7": {"amount": 1200, "status": "pending"}}


class CommandApprovePayment(DataTransferObject):
    payment_id: str


class ResponsePaymentApproved(DataTransferObject):
    payment_id: str
    status: str


@treasury.feature(CommandApprovePayment)
class ApprovePayment(Feature):
    def execute(self, dto: CommandApprovePayment) -> ResponsePaymentApproved:
        payment = PAYMENTS[dto.payment_id]
        if payment["status"] != "pending":
            raise DomainError(f"{dto.payment_id} is {payment['status']}")
        payment["status"] = "approved"
        return ResponsePaymentApproved(payment_id=dto.payment_id, status="approved")


class ReviewState(DataTransferObject):
    status: str = "open"
    payment_id: str = ""
    notes: list[str] = Field(default_factory=list)
    approved_by: str = ""


class StartReview(InteractionCommand):
    payment_id: str


class AddNote(InteractionCommand):
    text: str


class Approve(InteractionCommand):
    pass


class Cancel(InteractionCommand):
    pass


@treasury.interaction
class PaymentReview(Interaction[ReviewState]):
    owned_by = Owner.BY_TENANT                      # every reviewer of the tenant shares it
    transitions = {"open": {"add_note", "approve"}}
    expires = timedelta(hours=8)
    history = 20

    def start(self, dto: StartReview) -> None:
        self.state.payment_id = dto.payment_id

    @treasury.interaction.operation
    def add_note(self, dto: AddNote) -> None:
        self.state.notes.append(dto.text)

    @treasury.interaction.operation
    def approve(self, dto: Approve) -> ResponsePaymentApproved:
        approved = self.feature_bus(
            CommandApprovePayment(payment_id=self.state.payment_id), ResponsePaymentApproved
        )
        self.state.status = "approved"
        self.state.approved_by = str(self.context.get("user_id"))
        return approved

    @treasury.interaction.operation
    def release(self, dto: Cancel) -> None:
        self.state.status = "cancelled"


assert find_interaction_problems(treasury) == []
```

`release` is the method that ends an interaction and gives back what it held; the sweep calls it
for an expired review. `transitions` allows `add_note` and `approve` only while the status is
`open`.

### Two reviewers, one state

A `start` that names its own id opens the review or, when it is already open for the owner,
joins it. Ana writes over a version that moved and loses; Luis's approval runs once even when the
client sends it twice; an approved review takes no more notes.

```python
ANA = {"tenant_id": "acme", "user_id": "ana"}
LUIS = {"tenant_id": "acme", "user_id": "luis"}

with treasury.context(ANA):
    opened = treasury(StartReview(id="review-PAY-7", payment_id="PAY-7"))
    assert opened.allowed == ["add_note", "approve", "release"]

with treasury.context(LUIS):
    joined = treasury(StartReview(id="review-PAY-7", payment_id="PAY-7"))
    noted = treasury(AddNote(id=joined.id, version=joined.version, text="Matches the PO"))

with treasury.context(ANA):
    try:
        treasury(AddNote(id=opened.id, version=opened.version, text="Hold it"))
        raise AssertionError("a write over a version that moved loses")
    except EntryConflict:
        pass

with treasury.context(LUIS):
    approved = treasury(Approve(id=joined.id, version=noted.version, call_id="tap-1"))
    repeated = treasury(Approve(id=joined.id, version=noted.version, call_id="tap-1"))
    assert repeated.version == approved.version                # the retry ran nothing
    assert approved.result.status == "approved" and approved.allowed == ["release"]
    assert PAYMENTS["PAY-7"]["status"] == "approved"
    try:
        treasury(AddNote(id=joined.id, version=approved.version, text="Late note"))
        raise AssertionError("an approved review takes no notes")
    except TransitionNotAllowed:
        pass
```

### Reading, history, notices, other tenants and expiry

```python
with treasury.context(ANA):
    current = treasury(PaymentReview.Read(id="review-PAY-7"))
    assert current.state.approved_by == "luis"
    writes = treasury(PaymentReview.History(id="review-PAY-7")).result
    assert [(one.member, one.actor) for one in writes] == [
        ("start", "ana"),
        ("add_note", "luis"),
        ("approve", "luis"),
    ]
    notice = use_context().notices().positions([current.topic])[0]
    assert notice.position == str(current.version)             # the topic holds the version

with treasury.context({"tenant_id": "globex", "user_id": "eve"}):
    try:
        treasury(PaymentReview.Read(id="review-PAY-7"))
        raise AssertionError("another tenant never reads it")
    except InteractionNotFound:
        pass

later = datetime.now(UTC) + timedelta(hours=9)
assert PaymentReview.sweep(treasury, now=later) == ["review-PAY-7"]
with treasury.context(ANA):
    assert treasury(PaymentReview.Read(id="review-PAY-7")).released
```

## Reference

### What a class declares

| Setting | Default | Meaning |
|---|---|---|
| `owned_by` | `Owner.BY_TENANT_AND_USER` | Context keys that own the interaction; `Owner.BY_TENANT`, `()`, or the project's own keys such as `("api_key",)` |
| `concurrency` | `Concurrency.VERSIONED` | What a write does with the version it read |
| `turns` | `Turns.ONE_AT_A_TIME` | Whether two writes of one interaction run at the same time |
| `turn_timeout` | 10 seconds | How long a write waits for the turn before `InteractionBusy` |
| `transitions` | `None` | `{status: {method, ...}}`, the writes allowed from each `state.status`; reads, `release` and presence are never gated |
| `expires` | `None` | Inactivity deadline, moved by every write; past it only `release` sees the interaction |
| `on_expired` | `OnExpired.RESTART` | What a `start` naming an expired id does: release and open again, or `REFUSE` |
| `presence_ttl`, `activities` | 15 seconds, `None` | How long a heartbeat counts, and the tokens its `activity` takes |
| `history` | `0` | How many writes to remember; the generated `history` operation answers them oldest first |

A setting is read when Python reads the class. A mistake in the class body, such as a method
without a DTO or a transition naming a method the class lacks, is a `ProgrammingError` at import.

### Operations and routes

Each operation answers `InteractionAnswer[State, Result]`, generated per method
(`PaymentReviewApproveAnswer`): `id`, `version`, `topic`, `state`, `result`, `released`,
`expires_at` and `allowed`, the writes a client may call now. With `@rest.resource("/reviews")` on
the class:

| Operation | DTO | Route |
|---|---|---|
| `start` | `PaymentReview.Start`, or the class's own | `POST /reviews` |
| `list` | `PaymentReview.List` | `GET /reviews` |
| `read` | `PaymentReview.Read` | `GET /reviews/{id}` |
| a write (`add_note`) | `AddNote` | `POST /reviews/{id}/add_note` (the method name) |
| a read of the class (`InteractionQuery`) | the class's DTO | `GET /reviews/{id}/<name>` |
| `release` | the class's DTO | `POST /reviews/{id}/release` |
| `history` | `PaymentReview.History` | `GET /reviews/{id}/history` |
| `heartbeat` | `PaymentReview.Heartbeat` | `PUT /reviews/{id}/presence` |
| `presence` | `PaymentReview.Presence` | `GET /reviews/{id}/presence` |

`InteractionCommand` carries `id`, `version` and `call_id`; `InteractionQuery` carries `id`. A
`heartbeat` never moves the version. The contract publishes an `interactions` section per class
with its state, owner keys, concurrency, transitions, expiry and operations.

### Methods

| Method | Where | Does |
|---|---|---|
| `self.state` | inside an operation | The state of this call; changes are stored when the method returns, and an unchanged state keeps its version |
| `self.feature_bus(dto, type)` | inside an operation | Runs a Feature of the bounded context: the atomic business work |
| `may_join(dto)` | override | Whether this caller takes part; `True` by default |
| `on_event(event)` | override | Each stored write as an `InteractionEvent` (`STARTED`, `CHANGED`, `SIGNALED`, `RELEASED`) once the call answered; a failure is logged and never undoes the write |
| `schedule(after, dto)` | inside a write | A timer that runs one of the class's writes later; fired by `sweep`, once |
| `save()` then `continue_with(dto)` | inside a write | Store the state now, then run one more use case that reads it |
| `PaymentReview.signal(treasury, dto)` | anywhere | A write as the owner that opened the interaction, over its latest state, without a version |
| `PaymentReview.sweep(treasury, now, scope)` | a cron | Fires due timers and releases expired interactions; `Sweep.EVERY_OWNER` or `Sweep.OWNER_IN_PLAY` |
| `PaymentReview.state_of(id)` | another use case | The stored state of the owner in play |

`interaction_sweeps(treasury, every)` in `sincpro_framework.entrypoints.adapters.cron` builds a cron
registry with one sweep per registered interaction, every minute by default.

### Closed sets and errors

| StrEnum | Members |
|---|---|
| `Concurrency` | `VERSIONED`, `LATEST`, `MERGE` |
| `Turns` | `ONE_AT_A_TIME`, `CONCURRENT` |
| `OnExpired` | `RESTART`, `REFUSE` |
| `Sweep` | `EVERY_OWNER`, `OWNER_IN_PLAY` |
| `MethodKind` | `START`, `WRITE`, `RELEASE`, `READ`, `HEARTBEAT`, `PRESENCE`, `LIST`, `HISTORY` |

| Error | HTTP | When | The client |
|---|---|---|---|
| `EntryConflict` | 409 | Another write stored a version after the one this write names | Reads again and lets the person decide again |
| `TransitionNotAllowed` | 409 | `transitions` do not allow this method now, or the interaction was released | Shows what `allowed` lists |
| `InteractionBusy` | 409 | Another write held the turn past `turn_timeout` | Calls again |
| `InteractionNotFound` | 404 | Not this owner's, never started, or expired | Starts a new one |
| `InteractionRefused` | 403 | `may_join` said no | Tells the person they are not part of it |

### Storage

The interactions are the `interactions` section of the bounded context's store:
`store_context_in(store, interactions=KeyValueContexts(...))` puts them on a store of their own.
An entry lasts the store's `entry_ttl` (7 days by default) after its last write, and the store
holds the last version of each: an interaction written five hundred times weighs what its state
weighs, not five hundred states. Each owner keeps
an index of its open interactions and when each is due, so a listing and a sweep read the index,
not every entry. With no store set, the interactions live in process memory as long as the
process: a sound choice for one replica that may lose its open interactions on a restart; set a
shared store when replicas share them or they must outlive the process. `release` is needed only
when an interaction holds something outside its state — seats, stock — to give back on expiry.
`find_interaction_problems(treasury)` names a deadline longer than the store keeps an entry, and a public method
that takes an interaction's call without the operation mark.

## What it does not do

- It does not make a domain write atomic with its own state. When an operation commits a domain
  change — itself or through a Feature — and the interaction state then fails to store, the two
  are apart and the next call reads the interaction as it was. Design the domain write to answer
  a repeat.
- It runs no sweep by itself. Expiry and timers act when a cron calls `sweep`, for example through
  `interaction_sweeps`.
- It keeps no history unless `history` is set, and only the last `history` writes.
- It is not a workflow engine: it replays nothing and walks no plan. A server-driven sequence is a
  [pipeline](pipelines.md).
- Presence is a heartbeat with a time to live: a client that stops beating disappears after
  `presence_ttl`.
- Two concurrent sweeps can both call `release`; what `release` gives back goes through a Feature
  that answers a repeat.

[Interaction implementation](../../sincpro_framework/interactions/) ·
[Sweep cron](../../sincpro_framework/entrypoints/adapters/cron/entrypoint/interaction_sweeps.py) ·
[Ownership and stale-version tests](../../tests/interactions/test_interactions.py) ·
[Turns, timers and signals tests](../../tests/interactions/test_interaction_runtime.py) ·
[Storage tests](../../tests/interactions/test_interaction_storage.py) ·
[REST tests](../../tests/interactions/test_interactions_over_rest.py)
