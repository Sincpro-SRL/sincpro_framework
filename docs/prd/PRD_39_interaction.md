# PRD_39: Interaction — a session the client drives

- **Status**: the session runs, 2026-12-07. Slices 1–5 are in `sincpro_framework.interactions`
  and proved by `tests/interactions/test_interactions.py`: the class, an optional graph,
  state and version in the context store, `feature_bus`, `release` from any status, `sweep`
  of the owner in play, presence off the version, one root-bus call after `save`, and the
  contract fields `interaction` and `member` plus an `interactions` section. Slice 6 (a fact
  on the queue) is not built. `sweep` is the function a cron calls inside the owner's context;
  the framework does not schedule it. The generated client group is the contract those fields
  describe; the TypeScript generator that reads them lives in @sincpro/client-framework.
- **Word**: `Interaction`. `Wizard` stays the screen in @sincpro/web-framework that fills one
  record in steps. `Session` stays a sign-in (`docs/core/sessions.md`). The word enters
  `UBIQUITOUS_LANGUAGE.md` of @sincpro/client-framework, next to ApplicationService, with the generator.
- **Does not replace**: `Pipeline` (`docs/core/pipelines.md`), drafts (`docs/core/drafts.md`),
  PRD_20 (a distributed undo the participating service does not know about). Those three stay.

## 1. Abstract

An Interaction is one class a person drives. It holds a backend state several clients share — a
phone and a desktop of the same person, or two people — and it publishes operations
(`start`, `validate`, `hold`, `confirm`, `release`). The client chooses the next call. A
call may repeat. The class says which calls are legal in the current state.

An operation may run a Feature of its own context through `feature_bus`, with the dependencies
already injected. It may start one existing use case — Feature or ApplicationService — on the
root bus only after the session is saved, one level, the way an entrypoint does. It does not
receive `app_service_bus`. A long job, or another service, is a `Pipeline` whose `run_id` the
session stores. The Interaction does not walk a plan.

What it retains (a seat, a stock hold) is released by `release`: called by the client, and by a
sweep when the entry expires. A draft that expires only disappears. An Interaction that expires
gives back what it held.

Presence ("I am here", from which device) is a second entry, short-lived, per client. A
heartbeat does not change the version of the business state. Two devices writing the business
state conflict on the version, as a draft does.

The core bus is unchanged when no Interaction is declared. Same cut as telemetry: there, or not.

## 2. Where it sits

```text
person (phone, desktop, another service)
    →  one operation, a Command on the root bus
         →  Interaction method
              →  feature_bus: Features of this context, same unit of work
              →  after save, once: root bus(Command of an existing use case)
              →  or store a Pipeline run_id and return
    →  state in the context store, owned as a draft is owned
    →  presence in another entry of the same store
```

| | Pipeline | Interaction | Draft | Web `Wizard` |
|---|---|---|---|---|
| Who moves it | The server walks `steps` | The client calls an operation | The screen saves values | The screen, one record |
| Order | Fixed. What succeeded is skipped | A graph. A call may repeat | None | The steps of one record |
| What is stored | How far the run got. Not what a step answered | The session: status, values, what is held | The form's values | Nothing of its own (`useRecord`) |
| On abandon | The run expires. What was written stays | `release` releases what was held | The values disappear | The form is discarded |
| Calls | Each step is a Feature | An operation calls Features. One use case, after save | None | The record's save |
| Read the flow in | `steps` | The methods and `transitions` | — | `Wizard.Step` |

## 3. Use-case matrix

| Case | Use | Why |
|---|---|---|
| Buy a ticket: quote many times, hold seats, pay or leave | Interaction | The client drives. Leaving must release the seats |
| Generate dues: adjust the month and the scope, the server recomputes, then one write | Interaction with nothing held, when the questions and the recompute are the product. Two use cases (a read and a command) when they are not shared and nothing is held | CAUOR's assistant is the light end. A draft loses the answers; it does not recompute |
| Charge, emit the receipt, notify — and resume if one fails | Pipeline | It is planned to run |
| Confirm the ticket, then charge, emit and send | `confirm` saves, then starts that Pipeline and stores its `run_id` | The session ends as the driver. The plan runs |
| The same purchase open on a phone and a desktop | Interaction, one owner, presence per `client_id` | The state is the backend's. Each device is a presence |
| A step must ask another microservice and wait | The operation starts a Pipeline (or calls the injected port if the answer is needed now). The session stores the handle | The Interaction does not sit inside the other service's transaction |
| Nightly collect, bill, close | Pipeline | No person chooses the next step |
| Fill one record, field by field | Web `Wizard` + draft | There is no session and nothing to release |
| A message on a record | A fact of the record | Not a session |
| Undo a write that already landed in two contexts | PRD_20, when it is built | The participating Feature stays unaware. An Interaction knows its own holds |
| Show who is looking, with no business state | Do not build an Interaction | Presence without a session is a channel, later |

## 4. When to use it, and when not

Use an Interaction when all three are true:

1. A person, or two clients, choose the next call. The server does not walk the list.
2. The state between those calls is the product (a quote, a hold, a shared draft of a process), and it must survive a reload on every device that shares the owner.
3. Leaving the thing has a consequence the store's TTL does not perform by itself (release a hold), or more than one client must see the same state.

Do not use one when:

- The work should run to the end, with retries and a resume. That is a Pipeline. `Await` is the job paused, not a person browsing.
- One command writes one aggregate. A Feature.
- Two Features must commit or fail together, once, now. An ApplicationService.
- The only need is "remember what I typed". A draft.
- The only need is a screen of steps over one record. Web `Wizard`.
- The only need is a durable undo across contexts. PRD_20.
- The class would own rules of an aggregate (whether a seat can be held, the price). Those stay on the aggregate. The operation calls the Feature that uses them.

## 5. The shape (not built)

One class to inherit, wrapped once per bounded context the way `Feature` and
`ApplicationService` are (`framework.py` mixes in that context's dependencies). A service
inherits that wrapper, never the framework base.

Three types, all of them module-level, the same way a Command already is. Nothing is nested in
the class.

1. **The state type**, one DTO, passed as the type argument: `Interaction[PurchaseState]`.
   That is the whole declaration. The server stores that shape and nothing else of the class.
   The client reads that same shape. `self.state` is the value, typed as `PurchaseState`, for
   this execution only.
2. **One input DTO per method the class writes**, also module-level, extending
   `InteractionCommand` so `id` and `version` are not redeclared. The method's parameter binds
   that DTO to that method. The return type is the method's own answer.
3. **The class**, its transitions, and its public methods. A method whose name starts with `_`
   is a helper: not an operation, not in the contract.

A class attribute such as `object_state = PurchaseState` is the same fact written again, and it
does not type `self.state`. The type argument already is the pass, the same slot where `Feature`
takes its Command. There is no second name.

No attribute of the instance is state. One instance serves every execution, as a Feature does,
so a value left on `self` would leak into the next request. The base loads `self.state` before
the method and stores it after, like `self.context`. The method mutates `self.state` and returns
only its own answer. It does not return the state. The framework puts both on the wire.

Two methods that take the same DTO are a `ProgrammingError` at registration. The bus dispatches
by DTO type, as it does for a Feature, so one type can answer one method.

```python
class PurchaseState(DataTransferObject):
    status: Literal["new", "quoted", "held", "closed"] = "new"
    quote: Quote | None = None
    held: list[str] = []


class ValidatePurchase(InteractionCommand):
    seats: list[str]


class HoldSeat(InteractionCommand):
    seat: str


class ConfirmPurchase(InteractionCommand):
    pass


class ReleasePurchase(InteractionCommand):
    pass


@sales.interaction
class BuyTicket(Interaction[PurchaseState]):
    """Quote, hold, confirm. `release` gives the seats back."""

    transitions = {
        "new": {"validate", "release"},
        "quoted": {"validate", "hold", "release"},
        "held": {"confirm", "release"},
    }
    expires = timedelta(minutes=15)

    def validate(self, dto: ValidatePurchase) -> Quote:
        quote = self.feature_bus(CommandQuote(dto.seats), Quote)
        self.state.quote = quote
        self.state.status = "quoted"
        return quote

    def hold(self, dto: HoldSeat) -> None:
        self.feature_bus(CommandHoldSeat(dto.seat))
        self.state.held.append(dto.seat)
        self.state.status = "held"

    def confirm(self, dto: ConfirmPurchase) -> Purchase:
        self.save()
        return self.continue_with(CommandChargeAndIssue(run_id=self.state.id), Purchase)

    def release(self, dto: ReleasePurchase) -> None:
        for seat in self.state.held:
            self.feature_bus(CommandReleaseSeat(seat))
        self.state.held.clear()
        self.state.status = "closed"
```

`CommandHoldSeat` stays a Feature. A till with no Interaction calls it on its own.
`CommandHoldSeat` and the input `HoldSeat` are different types: one is the atomic use case, the
other is this session's call.

### What the base provides, and what the class writes

| | Who writes it | What it does |
|---|---|---|
| `start` | the base | Creates the entry, `status` `new`, returns its `id`. A class overrides it only to fill the state |
| `read` | the base | Returns the state for an `id`. A query. Does not bump `version` |
| `heartbeat`, `presence` | the base | The other entry. `heartbeat` does not take the version |
| `validate`, `hold`, `confirm`, `release` | the class | Each is one use case. `release` is the class's because only it knows what it held. The sweep calls it. A class that holds nothing may omit it; expiry then only removes the entry |

A call other than `start` without an `id` is refused. The first screen calls `start`, then
sends that `id` and the `version` it last saw.

### What one call returns

The method's return is `result`. The base answers the client with an envelope, the same one for
every operation, including `start` and `read`:

```python
class Answer(DataTransferObject):
    result: Quote | None        # the method's return; null when it returns None
    state: PurchaseState        # the structure after this call
    version: int                # the version now stored
    id: str
```

A command whose state is byte-identical at the end does not write and does not bump the
version. The contract still says `command`: the method is allowed to update. `read` and
`presence` are the queries. There is no second mark to put on a method.

The screen that opens calls `read` and draws `state`. The screen that acts calls `validate`
and draws `result` and the `state` that came back with it. It does not call `read` again to
learn what `validate` just stored.

### Injection

The same dependencies a Feature of that context receives, plus `feature_bus`, because the
wrapper is the context's `Interaction`. `self.context` is this execution's. `self.state` is
this execution's entry, typed by the type argument.

`app_service_bus` is not injected. The one call out, after `save()`, is `continue_with`. The
base runs it on the root bus, counts, and raises `ProgrammingError` on a second call or a call
made before `save()`.

A dependency is an attribute the container set (`self.prices`). It is not stored. A private
method (`_amount`) is neither stored nor exported.

### Conflicts, presence, keys

An illegal transition is a `DomainError` (`FAILED_PRECONDITION`). The client sends the
`version` it saw; a second writer of that version loses with `EntryConflict`, as a draft does,
and calls `read`.

`heartbeat` records `(id, client_id, user, at, says)` in a separate entry. `says` is a short
token the class allows (`"quoting"`). A client that stops refreshing is absent after the
presence TTL (proposal: 15 seconds). The phone and the desktop of one user are two presences.

```text
SINCPRO_INTERACTION_CONTEXT : <owner> : sales.BuyTicket : <id>
SINCPRO_INTERACTION_PRESENCE : <id> : <client_id>
```

Owner from the context, `Owner.BY_TENANT_AND_USER` by default, `owned_by = ()` when one session
is everyone's. A context that names no tenant and no user still stores, as drafts do.

While an operation runs, the context carries `SINCPRO_INTERACTION_CONTEXT` with the interaction
and the id, the way a pipeline run carries its key. Logs, spans and the failure that escapes say
it. Nothing else reads it.

## 6. The one-level rule

`app_service_bus` stays internal. An ApplicationService still cannot call another one.

An Interaction operation:

- calls Features on `feature_bus` inside its unit of work;
- may call `continue_with` once, after `save()`, with a Command that is not one of its own
  operations. The base runs that Command on the root bus;
- may store a Pipeline `run_id` and return.

A call from an operation to another operation of the same Interaction through the bus is a
`ProgrammingError`: the state would load twice. The method calls the other method, or the client
makes the next request.

A microservice is an injected dependency, or a Pipeline step in that service. The Interaction
does not construct a client.

## 7. Ecosystem

| Piece | What it does for an Interaction | When |
|---|---|---|
| sincpro_framework bus | Registers each operation as its own use case: span, error chain, context, dependencies. Decorator `@bus.interaction` | First slice |
| Context store | State and presence. No new database | First slice |
| Drafts' `Owner` and `EntryConflict` | Whose it is, and the lost race | First slice |
| Feature / `feature_bus` | The atomic work | First slice |
| Root bus | One use case after save | With the first `confirm` that needs it |
| Pipeline | The plan that runs after confirm, or the long call | When a case needs it |
| Idempotency | A hold that a double tap must not take twice | With `hold` |
| Auth | `@auth.requires` on the class or on one operation | With the first exposed operation |
| Tenancy | The owner includes `tenant_id`. Isolation stays the Feature's | Unchanged |
| Cron | Sweep expired sessions and call `release` | Second slice |
| Outcomes / queue | `InteractionChanged`, `PresenceChanged`, for a subscriber | When a client must be pushed |
| Client contract (PRD_33) | One group per class, `{Name}Interaction`, methods by their own names: `client.buyTicketInteraction.validate(...)` | When a screen or a phone calls it |
| @sincpro/client-framework | Generated methods. No second runtime | With the contract |
| @sincpro/web-framework | A screen calls those methods. It does not grow a second wizard. The record `Wizard` stays | A story, when a screen needs it |
| @sincpro/mobile | The same generated client | The same contract |
| Object storage, files | Unrelated. A file on a step is the Feature's, as today | — |
| PRD_20 rollbacks | Not this. Holds the Interaction took are released by `release`, in this context | — |

Each operation is one Command, so REST, JSON-RPC, gRPC and MCP publish it with the decorators a
Feature already wears. No wire of its own.

## 8. How the generated client shows it

The contract stays **one document per bounded context** (`sincpro.client-contract/1`, PRD_33).
An Interaction is not a second context and not a subcontext: a bounded context is a bus and a
model, and this class calls that bus's `feature_bus`. A second contract would force the screen
to import two clients and the operation to call its own context from outside.

What already happens to a Command: `operations` keyed by identity, `role`, `query`, `entities`,
`targets`, `bindings`. The generated file exports `api`. The bounded context injects that object
as its client, so a call is the context's. The generator (`client.ts`) has two places for an
operation that is not an Interaction:

- one entity (`ownerOf`: its only entity, or the one its answer carries, or its one target) →
  a method of that entity. `memberOf` strips the entity from the Command's name.
  `CommandHoldSeat` on `Seat` is `client.seat.hold`.
- no single entity → a method of the context. `methodOf` strips only `Command` or `Query`.
  `CommandPreviewInstallments` is `client.previewInstallments`.

An Interaction is a third place, and the place is the point: the session is the group, and the
method keeps the name the class gave it. The generator spells it in the camelCase it already
uses (`client.cuota.generar`), so the call is `client.buyTicketInteraction.validate()`, not
`client.buy_ticket_interaction.validate()` and not `client.startBuyTicket()`. The suffix
`Interaction` is what makes the group readable as a session. `client.buyTicket.validate()` would
read as an aggregate.

`entities` stays, for what a write invalidates. When `interaction` is set, `groupOf` does not
use it: `ValidatePurchase` touches `Seat` and would otherwise land in `client.seat`, next to
`get`. The atomic Feature stays there. The session's call stays in its group.

The operation adds two fields, both optional for a reader that ignores them, so the format
number stays `/1`. `interaction` is the class. `member` is the Python method, and it is the
method the client writes. A missing `member` is refused at generation: the generator does not
invent `validatePurchase` from the DTO.

```json
"sales.ValidatePurchase": {
  "role": "command",
  "query": false,
  "entities": ["Seat"],
  "interaction": "BuyTicket",
  "member": "validate"
}
```

The `interactions` section is the flow in one place: the state, the graph, the operations. The
group the client calls is built from `interaction` and `member` on each operation. Two sessions
can both have `validate`. They are different groups. `claimed()` still refuses two groups, or
two methods of one group, with the same name.

```json
"interactions": {
  "BuyTicket": {
    "state": { "$ref": "#/$defs/PurchaseState" },
    "transitions": { "new": ["validate", "release"], "quoted": ["validate", "hold", "release"] },
    "expires": "PT15M",
    "operations": ["sales.ValidatePurchase", "sales.StartBuyTicket"]
  }
}
```

```ts
const client = {
  seat: { get, hold },                 // CommandHoldSeat, the Feature, still callable alone
  buyTicketInteraction: {              // the session
    start,                             // the base
    read,
    validate,                          // the class
    hold,
    confirm,
    release,
    heartbeat,
    presence,
  },
  previewInstallments,                 // a context command with no session, as today
}
```

The output the contract publishes is the envelope, not the bare return. `result` is the
method's return type. `state` is `PurchaseState`, the same `$ref` the section names, so the
client has one structure to read and every method returns it already updated:

```json
"output": {
  "properties": {
    "result": { "$ref": "#/$defs/Quote" },
    "state": { "$ref": "#/$defs/PurchaseState" },
    "version": { "type": "integer" },
    "id": { "type": "string" }
  }
}
```

```ts
const opened = await client.buyTicketInteraction.start()
const quoted = await client.buyTicketInteraction.validate({
  id: opened.id, version: opened.version, seats,
})
// quoted.result is the quote; quoted.state is the session, status included
const again = await client.buyTicketInteraction.read({ id: opened.id })
```

`id` and `version` are on `InteractionCommand`, so they appear in `input` because the DTO has
them. The class does not add them by hand.

An operation with no `interaction` is grouped exactly as today. These fields and the
`interactions` section are optional for a reader that ignores them, so the format stays `/1`
and a client generated before this change still calls `client.payment.approve`.

`query` stays honest. `read` and `presence` are queries. A method the class writes is a command:
it is allowed to store, and two devices must see what it stored. A call that leaves the state
unchanged does not write; the contract does not grow a mark for that.

Pipeline steps are not in this section and not on the client. The client calls one Command, the
recipe. Publishing a step would invite a screen to run the plan out of order.

### The whole spectrum, and the one that is not this

| The need | What the contract already says | What the client shows |
|---|---|---|
| A field of a record changes and the form must react (the on-change) | `role: "preview"`, `dry_run`, the entity's model. No session. A preview does not save (persistence/preview.md; an `@onchange` per field was left out on purpose) | `client.invoice.preview`. The screen calls it while typing. Not an Interaction |
| One command, one aggregate | `role: "command"`, the entity's group | `client.payment.approve` |
| A question with no record of its own | no single entity, a method of the context | `client.previewInstallments`. Promote it to an Interaction only when the answers are a shared session |
| A plan that must run | one Command. Its steps are Features the contract does not have to publish | `client.runNightly({ run_id })` |
| A session the person drives | `interaction` + `member`. The group is `{Class}Interaction` | `client.buyTicketInteraction.validate({ id, seats })` |
| "I am here" from a phone and a desktop | two methods of that same group | `client.buyTicketInteraction.heartbeat`, `client.buyTicketInteraction.presence` |
| Another service does the slow part | no method for the other service's internals. This context stores a `run_id` | the screen keeps calling `client.buyTicketInteraction`, and reads the run if it must |

A step that needs the record's reaction calls that entity's preview inside the operation. The
screen does not call `preview` and `validate` for the same keystroke. One door.

## 9. Risks

| Risk | What keeps it small |
|---|---|
| The class becomes the place the rules live | A rule of an aggregate stays on the aggregate. The operation calls the Feature. Review rejects a price computed in the Interaction |
| Two orchestrators, one transaction | §6. No `app_service_bus`. One root-bus call, after save |
| A heartbeat races a reserve | Presence is another entry. It does not bump the version |
| The sweep never runs, seats stay held | `release` is idempotent. `sweep` releases expired entries of the owner in play. Nothing in the framework schedules it: the process calls it |
| Two devices overwrite | `EntryConflict`. The client calls `read` and shows that `state` |
| Session data kept on `self` | One instance serves every call. Only the state type is stored, loaded into `self.state` for that call. A review that finds a request value on another attribute rejects it |
| It gets used as a Pipeline | No `steps`, no auto-resume of a plan. A review that finds `execute` walking operations rejects it |
| A single record's reaction is rebuilt here | That reaction is already `preview`. This base does not grow an `@onchange` per field. A later UI feature that needs a session — several calls, two devices, something held — is an operation of a class, on this same core |
| `entities` pulls the call under the aggregate | `groupOf` does not run when `interaction` is set (§8). The call stays in `{Class}Interaction`. The Feature of that entity stays in the entity's group |
| The socket product arrives first | The first clients read. Push is an event on the queue the process already has. The class opens no connection |
| The name collides with Session or Wizard | This document. The language file changes only with the code |
| A shared owner (`owned_by = ()`) lets anyone drive it | The default owner is the tenant and the user. Empty owner is explicit |

## 10. What was rejected

| Alternative | Why it lost |
|---|---|
| Stretch `Pipeline` with more `Await`s | The server still walks a recipe. A quote is not a failed step. Expiry does not release a seat. Presence would write the run |
| Inject `app_service_bus` into ApplicationServices | The bus was left internal so two orchestrators do not share a transaction. Fourteen criteria, this passed 8 |
| An actor runtime (mailbox, grain, durable object) | Another dispatcher and another store. The bus, the store and the owner already exist |
| Keep writing Features and a React `useState` | The flow is not in one class. A reload loses it. A hold is not returned. CAUOR's dues assistant is this, and it is the gap |
| CRDT for the session | Two people must not both hold the last seat. The version conflict is the rule. Presence is the only last-write field, and it is per client |
| One document for state and presence | The heartbeat would conflict with `hold` |
| Call the server object Wizard | The screen component already has the name, and it only fills one record |
| Export it as its own bounded context | A context is a bus. The class would lose `feature_bus` and the screen would import two clients. The group lives on the client of the context it already calls |
| A group named like an entity, `client.buyTicket.validate` | It reads as an aggregate. The group is `client.buyTicketInteraction`, and the method stays `validate` |
| Flat methods, `client.startBuyTicket()` | The session is the context of the call. Baking it into every method name loses the group, and `start` of two sessions collide |

Counted against fourteen yes/no criteria (one class, client-chosen order, shared backend state,
presence off the version, release on leave, bus with a trace, one ApplicationService without its
bus injected, a microservice as a dependency, does not run itself, no new dispatcher, optional,
the context store, version conflict, usable by reading before any socket): Pipeline extended
4, ApplicationService with the bus injected 8, actor runtime 9, drafts and loose Features 6,
Interaction 14.

Industry anchors, not copies. Stripe's PaymentIntent is the session: the client confirms, a
failure returns to a state where it can be tried again, cancel releases what was held, too many
confirms expire it (`cancellation_reason=expired`). Ably Spaces is the presence: participant
state is ephemeral and is not the application state; one user on two devices is two members.
Neither product is imported.

## 11. Order of building

Each slice is nothing until a case needs it. The case that holds something (a seat) is the one
that forces the sweep. The case that only recomputes does not.

| # | Slice | Proves |
|---|---|---|
| 1 | The class, `transitions`, state, version, `feature_bus`, `release` called by the client | Built. A second call sees the quote. A repeated write is legal when no graph says otherwise. An illegal call is refused. Two writers, one conflict |
| 2 | Sweep of expired entries calls `release` | Built. The caller opens the owner's context and calls `sweep`. A second sweep does not call `release` again |
| 3 | Presence, read by the other client | Built. A heartbeat does not change the version |
| 4 | One root-bus call after save | Built. `continue_with` before `save`, or twice, is a `ProgrammingError`. A stored Pipeline `run_id` is the caller's, not a second protocol |
| 5 | The operation group on the client contract | Built on this side: `interaction`, `member`, and `interactions`. The generator that groups them is @sincpro/client-framework |
| 6 | A fact on the queue when presence or state changes | Not built. A subscriber can push later. The class still opens nothing |

## 12. A base, not the on-change

Odoo's `@api.onchange` is a UI feature: a structure is on screen, one change must come back with other values and a warning. A record that only needs that already has `preview`. It is not this delivery.

What this base leaves for that kind of feature, when a case outgrows a single preview:

- The screen calls one method of the group (`validate`) with the structure as it is. The answer is the structure reacted, plus the warnings. The method is an operation, so it has the bus, the dependencies and the trace.
- The session keeps that structure. The next call, and another device, start from it. A preview does not.
- The reaction itself stays a Feature or a computation of the aggregate. The class only holds the call and the state.

Nothing of that is a new protocol, a modifier, or a domain of fields. Those are the on-change product, and they wait for a case. The first slices do not build them. They also do not close the door: an operation may answer a reacted structure, and the contract already carries its input and its output.

## 13. Open

- The presence TTL defaults to 15 seconds (`presence_ttl` on the class).
- `says` is a free string of at most 80 characters. A class that sets `says` to a frozenset
  refuses anything outside it.
- The error chain: the operation runs on the application-service chain (it calls `feature_bus`)
  rather than a new third chain. Decided here unless a case shows a failure the two chains
  classify differently.
