# Test environment: real flows, data from zero, what every component did

A test environment runs a project's flows on its real database, with data set up from zero
through its own use cases, and records what every use case did: its context, the SQL it ran,
what it logged, the cache, the idempotency, an access refusal, its answer. Every component a
use case touches — the database, the stores of the context, a broker — can be read and emptied
from the test. The same environment serves a pytest test, a server a browser test drives, a QA
environment, an AI agent, and a test that drives a system of several services from outside.

| You need | You use |
|---|---|
| Data from zero, by name | `Seeds`: functions that call the project's use cases |
| A clean real database in every test | `TestDatabase`: the schema once; emptied or rolled back after each test |
| What each use case did | `FlowRecorder` / `testing.flow`: a `FlowRecord` of `FlowStep`s |
| Rules that must always hold | Invariants, checked after every test |
| What a component holds | `bus.deps.<name>` for a dependency, `TestStore(bus.store(StoreSection.X)).contents()` for a store |
| Regression | `flow.for_snapshot()` with a snapshot tool (syrupy) |
| All of it from a browser, a QA run or an agent | `testing_routes(environment)`, `RemoteTestEnvironment(base_url)` |
| N services, their databases, stores and broker, from outside them | `TestSystem.from_environment()`, `BrokerListener` |
| What a service shows a test that drives it from outside | `TestExposure`, in the service's testing entrypoint only |
| Never production | `SINCPRO_TEST_TARGET`: `local`, `ci`, `qa` or `staging` |

Everything lives in `sincpro_framework.testing`. `TestDatabase` and `Isolation` need the
`sqlalchemy` extra; `testing_routes` needs `fastapi`; `RemoteTestEnvironment` and `TestSystem`
need `httpx`; `BrokerListener` needs `faststream`.

## Where tests run: never production

Everything here empties databases and stores, so it first asks where it runs.
`SINCPRO_TEST_TARGET` declares it, on the process that runs the tests and on every server that
mounts the testing routes:

| Value | Where |
|---|---|
| `local` | A developer's machine |
| `ci` | A pipeline's run |
| `qa` | An environment kept for testing |
| `staging` | The last stop before production, with data nobody depends on |

Everything that empties — `TestEnvironment`, `TestDatabase.empty()`, `TestStore.empty()`,
`TestSystem.reset()` — and `testing_routes(...)` refuse, naming the variable, when it is not set
or names anything else. No value names production. The variable says what a process was told: a
deployment that copies a whole QA manifest copies it too, so the app production runs is the one
that never imports the testing entrypoint. A project sets it where its tests start — its `Makefile`, its CI, or its conftest
for a developer's machine:

```python
# tests/conftest.py
os.environ.setdefault("SINCPRO_TEST_TARGET", "local")
```

On `qa` and `staging`, where others reach the server, `testing_routes(...)` also refuses without
`SINCPRO_TEST_TOKEN`. Every request to the routes presents it in the `x-sincpro-test-token`
header, or answers 401. On `local` and `ci` it is optional, and asked for when it is set.

## Set it up once

The project describes its environment in one place:

```python
# tests/environment.py
from sincpro_framework.testing import Seeds, TestDatabase, TestEnvironment

from my_service.infrastructure.database import database
from my_service.migrations import migrations

seeds = Seeds()


@seeds.seed
def three_members_with_dues() -> dict[str, Any]:
    maria = members(CommandRegisterMember(name="María", code="MFAQ00123"))
    dues(CommandGenerateMonthlyDues(months=["2026-09", "2026-10", "2026-11"]))
    return {"maria": maria.id}


def every_member_covers_their_dues() -> dict[str, Any]:
    """The coverage each member keeps, where it is not what their dues say — empty when it is."""
    ...


environment = TestEnvironment(
    databases=[TestDatabase(database, migrations)],
    seeds=seeds,
    invariants=[every_member_covers_their_dues],
)
```

```python
# tests/conftest.py
pytest_plugins = ("sincpro_framework.testing.plugin",)


@pytest.fixture(scope="session")
def test_environment():
    return environment
```

## Write a test

A test calls the buses as production does. `testing` is the plugin's fixture:

```python
@pytest.mark.seed("three_members_with_dues")
def test_a_member_pays_and_the_treasurer_approves(testing):
    maria = testing.created["maria"]

    with security.as_identity(MARIA):
        payment = payments(CommandPayMonthlyDues(member_id=maria, months=["2026-09"]))
    with security.as_identity(TREASURER):
        payments(CommandApprovePayment(payment_id=payment.id))

    assert testing.flow.denied == []
    assert testing.flow.of(CommandApprovePayment)[0].response["receipt_number"] == 1
```

What each test gets:

1. **A clean database and clean stores.** Every test starts empty; the schema was built once for
   the session. Every store of every bus — drafts, interactions, sessions, cache, idempotency,
   circuits — is emptied after it too, and so is what this process holds in memory: every
   `Cache` and every `InMemoryKeyValue`, whoever built them. A shared store no bus stands on —
   the Redis a `Cache` of the project was built with — is named once,
   `TestEnvironment(stores=[redis_store])`. One whose engine cannot list its keys (Memcached,
   DynamoDB) is left as it is, and the log says so.
2. **The seeds of its marker.** `@pytest.mark.seed("a", "b")` runs them in order before the test;
   what they created is `testing.created`. `testing.seed("c")` runs one more inside the test.
3. **The flow.** `testing.flow` is every use case the test set going, seeds included, in the
   order it started.
4. **The same SQL on every run.** Python's cyclic garbage collector is off during the test:
   SQLAlchemy reads again a record that was collected, so with it on the same test could run one
   more `SELECT` some of the times. A server's flow has no such hold: leave its SQL out of a
   snapshot, `flow.for_snapshot(leaving_out=["statements"])`.
5. **The invariants checked after it.** A test that leaves data no rule allows fails, naming the
   invariant and what breaks it. A test that breaks one on purpose names it:
   `@pytest.mark.without_invariants("every_member_covers_their_dues")`.

Tests are laid out by bounded context, each folder with a `conftest.py` of the fixtures its
tests start from, and a `workflows/` folder for the flows whose steps build on each other:

```
tests/e2e_backend/
    environment.py            the TestEnvironment: databases, seeds, invariants
    conftest.py               test_environment, SINCPRO_TEST_TARGET
    members/conftest.py       fixtures of members: a member with a draft, …
    members/test_editing_a_member.py
    payments/conftest.py      a payment waiting for review, …
    payments/test_reviewing_a_payment.py
    workflows/test_from_registration_to_receipt.py
```

A fixture builds on a seed (`testing.seed("a_payment_waiting_for_review")`) or on another
fixture. A workflow test has no seed: each step works on what the one before left, and the
`testing` fixture cleans everything when it ends.

## Inside a test: every component

Nothing a use case touches is hidden from a test. A bus's dependencies are `bus.deps`, the same
instances its features receive, typed by its dependency context; its stores are
`bus.store(section)`:

```python
def test_saving_writes_the_record_drops_the_draft_and_runs_one_update(testing, maria_with_a_draft):
    with security.as_identity(ADMIN):
        members(CommandEditMember(id="M-1", action=EditAction.SAVE, version=…, origin_version=…))

    saving = testing.flow.of(CommandEditMember)[-1]
    drafts = TestStore(members.store(StoreSection.DRAFTS)).contents()
    assert [key for key in drafts if key.startswith(ContextKey.ENTITY_DRAFT_CONTEXT)] == []
    assert members.deps.repository.get(Member, "M-1").phone == "71111111"
    assert [one.sql for one in saving.statements if one.sql.startswith("UPDATE")] == [
        "UPDATE member SET updated_at=?, version=?, phone=? WHERE member.id = ? AND member.version = ?"
    ]
    assert saving.context[ContextKey.USER_ID] == "ADMIN"
```

| To read | Through |
|---|---|
| A record, a query of its own | `bus.deps.repository`: `get`, `fetch_all`, `context()` for its session |
| The SQL each use case ran | `step.statements`: `FlowStatement(sql, rows, milliseconds, failure)`, parameters apart |
| What each use case logged | `step.logs`: `FlowLog(level, event, fields)` |
| Who ran it, as access resolved them | `step.context` |
| Drafts, interactions, sessions, cache, idempotency, circuits | `TestStore(bus.store(StoreSection.X)).contents()` |
| The events a database stored for a flow | `TestSystem(...).stored_events(correlation_id)` |

`contents()` answers every key a store holds, read back as JSON, under the same keys on every
engine: a context by its name, an entry — a draft, an interaction — by its key
(`ContextKey.ENTITY_DRAFT_CONTEXT…`, `ContextKey.INTERACTION_CONTEXT…`), and every other
section as it is written. `empty()` deletes them. Neither exists on the store itself: a use case
that holds one finds no method that empties it. Both stand on `KeyValueStore.keys(prefix)`,
which the in-memory, Redis/Valkey and database stores answer; Memcached and DynamoDB cannot list
their keys and say so.

## Seeds

A seed is a function of the project that sets data up through its use cases and answers what it
created. It runs as the system; a seed that needs a person to act says so inside itself
(`security.as_identity(...)`). One seed builds on another by calling it:

```python
@seeds.seed
def a_payment_waiting_for_review() -> dict[str, Any]:
    created = three_members_with_dues()
    with security.as_identity(member(created["maria"])):
        payment = payments(CommandPayMonthlyDues(member_id=created["maria"], months=["2026-09"]))
    return {**created, "payment": payment.id}
```

A seed never inserts rows by hand: data the use cases did not write can hold what production
never does, and a test passes on it.

## The database

`TestDatabase(database, schema, isolation)` takes the project's `Database` and how its tables
come to exist:

- `schema`: the project's `Migrations` (every step, as production gets them), or the `MetaData`
  of its tables.
- `isolation`:
  - `Isolation.EMPTY_TABLES` (default) lets every commit happen and empties every table after
    the test, children first, or in one `TRUNCATE` on Postgres. It holds whatever runs the
    test: a server in another thread, a pool, a second connection.
  - `Isolation.ROLLBACK` binds every session to one connection inside a transaction rolled back
    after the test; a commit of the code releases a savepoint. It is faster, and correct only
    while everything runs on that one connection in the test's process. On SQLite it applies
    SQLAlchemy's documented recipe so the driver honours transactions and savepoints.

The tables of the migrations' bookkeeping (`alembic_version…`) are never emptied. The database is
the one the project's settings point at in its tests: SQLite in a temporary folder, or a Postgres
started for the run (for example with Testcontainers).

## The flow record

A `FlowRecord` is the steps of a flow in the order they started. Each `FlowStep` is one execution
of a use case:

| Field | What it says |
|---|---|
| `use_case`, `bus`, `level` | `payments.CommandPayMonthlyDues`, its bounded context, `feature` or `application_service` |
| `execution_id`, `causation_id`, `correlation_id` | Which execution, the one that called it, the request it belongs to |
| `context` | What the context held when it ended — who acted, as access resolved them, tenant, language, the project's own keys — or when it started, while it runs |
| `command`, `response` | What it was handed and what it answered, as JSON values |
| `outcome` | `completed`, `failed`, or `interrupted` (a failure inside went through it) |
| `failure_kind`, `failure`, `denied` | The `FailureKind`, the error, and whether access refused it |
| `cache`, `idempotency` | `(namespace, outcome)` of every cache call and idempotent run inside it |
| `measured` | Every other measurement taken inside it: `(instrument, labels, value)` |
| `statements` | Every SQL statement it ran on a database of the environment, with its rows and time; one the database refused, with the driver's error in `failure` |
| `logs` | Every line it logged through the framework's logger: level, event, fields |
| `calls` | Every call it made on a dependency its service watches: `FlowCall(dependency, method, arguments, answer, failure)` |

`flow.use_cases`, `flow.denied`, `flow.failed`, `flow.of(Command)`, `flow.correlation_ids` and
`flow.as_json()` read it.

The recorder builds this from what every bus already announces: the process's start, completion
and failure listeners and the process's metrics recorder, through which the cache's and the
idempotency's outcomes go. The SQL comes from the engines of the environment's databases, the
logs from the framework's structured logger, while the recorder runs. It needs no OpenTelemetry. While it records, the recorder that was in
place keeps receiving every measurement.

## Regression

`flow.for_snapshot()` is the flow without what changes on every run: identifiers, moments, versions
taken from the clock and tokens are masked, also inside a text; durations are left out, and each
step names its caller by position. A field the project fills with something new on every run is
named: `flow.for_snapshot(leaving_out=["temporary_code"])`. Compared with a snapshot committed next to the test, a change in behaviour fails with a difference that names the step
and the component: the cache that is no longer used, a use case that now runs twice, a refusal.

```python
def test_paying_a_month(testing, snapshot):          # syrupy's fixture
    ...
    assert testing.flow.for_snapshot() == snapshot
```

`pytest --snapshot-update` writes the snapshot again when the change is the intended one.

## A running server: browser tests, QA, AI agents

The project mounts the environment's routes where it wants them, and never in production:

```python
if settings.testing_routes:
    app.include_router(testing_routes(environment))     # refused without SINCPRO_TEST_TARGET
```

| Route | Does |
|---|---|
| `POST /testing/reset` | Every table and every store empty, no flow recorded |
| `GET /testing/seeds` | The seeds there are |
| `POST /testing/seeds/{name}` | Runs one; answers what it created |
| `GET /testing/flows/{correlation_id}` | What each use case of that request did |
| `GET /testing/invariants` | `{"broken": {…}}`: the rules that do not hold |
| `GET /testing/exposure` | What each bus exposes to tests, by name |
| `GET /testing/stores/{bus}/{section}` | What an exposed store holds: `contents()`, by key |
| `GET /testing/records/{bus}/{entity}/{id}` | An exposed record, as the bus's repository reads it |
| `POST /testing/probes/{name}` | An exposed probe, its arguments as the JSON body |

Building the routes starts recording the server's flows. A request that sends
`x-correlation-id` runs under it, so the caller names the flow it reads back. A web app whose
own server calls the API passes the header on with the request.

A Playwright test seeds through the API, drives the screens under one correlation id, and asserts
what the backend did behind them:

```ts
test("a member pays a month", async ({ page, request }) => {
  // on qa and staging, each /testing request sends the x-sincpro-test-token header
  await request.post("/testing/reset");
  const created = await (await request.post("/testing/seeds/three_members_with_dues")).json();
  await page.setExtraHTTPHeaders({ "x-correlation-id": "pays-a-month" });
  // … sign in as María, pay September …
  const flow = await (await request.get("/testing/flows/pays-a-month")).json();
  expect(flow.steps.filter((step) => step.denied)).toEqual([]);
});
```

A Python regression run against a QA environment uses `RemoteTestEnvironment`:

```python
qa = RemoteTestEnvironment("https://qa.example.bo", token=os.environ["SINCPRO_TEST_TOKEN"])
qa.reset()
created = qa.seed("three_members_with_dues")
httpx.post(f"{qa.base_url}/api/payments", json={...}, headers={"x-correlation-id": "qa-pay-1"})
assert qa.flow("qa-pay-1").denied == []
assert qa.broken_invariants() == {}
```

An AI agent that drives a browser and reads Redis or Postgres directly uses the same routes. A
seed answers the ids it created, and a flow names each use case's command, cache namespaces and
outcome. The agent knows what to look for and where.

## What a service exposes to its tests

A test that drives a service through its entrypoint has no bus: the service runs in another
process. What the test may see of it is declared by the service, in its **testing entrypoint**
— the app QA and CI run — and nowhere else. It is not part of the service's API and not a
method of the bus, so nobody reaches for it in production code:

```python
# billing/entrypoints/testing.py — production never imports this module
from billing.entrypoints.rest import production_app

app, billing = production_app()
exposure = TestExposure(billing)
exposure.watch("payment_gateway", "notifier")        # every call recorded on the step that made it
exposure.records([Account, Invoice])                 # readable by id through billing's repository
exposure.stores(StoreSection.CACHE)                  # the cache's contents readable


@exposure.probe
def receipts_uploaded(prefix: str) -> list[str]:
    """The receipts in the bucket under `prefix`."""
    return billing.deps.storage.keys(prefix)


environment = TestEnvironment(databases=[…], exposures=[exposure])
environment.prepare()
app.include_router(testing_routes(environment))
```

| Declared | A test reads |
|---|---|
| `watch(*dependencies)` | `step.calls` on each step of the flow: was it called, with what, what it answered or raised, by which use case |
| `watch("identity_provider", hide=["password"])` | The same, those arguments and fields as `<hidden>` |
| `records(entities, repository="repository")` | `service.record(bus, "Account", id)`: the record as the bus's repository reads it, without its relations |
| `stores(*sections)` | `service.store(bus, StoreSection.CACHE)` |
| `@exposure.probe` | `service.probe("receipts_uploaded", {"prefix": "2026/"})`: any question of the project's own |
| — | `service.exposure()`: all of it, by name, with each probe's docstring |

Nothing else is reachable: a record, store or probe the service did not name answers 404, naming
what it does expose; one that fails inside the service answers 500 with its error. A test, a
person or an AI agent reads `service.exposure()` and knows exactly what each service offers. A watched dependency is the same instance put back under its
name by a recorder of its calls (`add_dependency(..., replaces=)`); to the
features it is the dependency: its attributes, `isinstance`, `with`, `[]` answer as before. An
argument that cannot be written as JSON is recorded by its type; it never breaks the call.

Two `FlowCall`s are equal by what was called; `call.answer` and `call.failure` are read apart. A
flow shows every argument as it was sent: name in `hide` what QA must not read. A call made in a
thread belongs to its step when the thread carries the context, as `ContextExecutor` and
`ContextThread` do; one from a bare `threading.Thread` is on no step.

## A system of services, from outside

When the system is several services, each its own process and database, the test runs in its
own process and reaches each piece directly. `TestSystem.from_environment()` reads them from
the environment:

```
SINCPRO_TEST_TARGET=qa
SINCPRO_TEST_SERVICE__MEMBERS=https://members.qa.example.bo/testing    its testing routes
SINCPRO_TEST_SERVICE__BILLING=https://billing.qa.example.bo/testing
SINCPRO_TEST_DATABASE__MEMBERS=postgresql+psycopg://…/members           a SQLAlchemy URL
SINCPRO_TEST_DATABASE__BILLING=postgresql+psycopg://…/billing
SINCPRO_TEST_STORE__VALKEY=redis://valkey.qa:6379/0                     Redis or Valkey
SINCPRO_TEST_TOKEN=…                                                    what those routes ask for
```

```python
system = TestSystem.from_environment()
broker = RedisBroker(os.environ["BROKER_URL"])
system.listeners["events"] = BrokerListener(broker, ["billing.account.v1.opened"])
queue = FastStreamQueue(broker).start()

system.reset()                                          # every service, database, store, listener
system.services["members"].seed("one_member")
httpx.post(f"{MEMBERS_URL}/members/members", json={"name": "Ana"},
           headers={"x-correlation-id": "registering-ana"})

flow = system.flow("registering-ana")
assert flow.use_cases == ["members.CommandRegisterMember", "billing.CommandOpenAccount"]
assert flow.steps[1].causation_id == flow.steps[0].execution_id
(opened,) = system.stored_events("registering-ana")
assert opened.payload["member_name"] == "Ana"
heard = system.listeners["events"].wait_for("billing.account.v1.opened", "registering-ana")
assert system.stores["valkey"].contents() == {…}
assert system.broken_invariants() == {}
(opening,) = flow.of(CommandOpenAccount)
assert opening.calls == [FlowCall("notifier", "welcome", {"member_name": "Ana"})]
assert system.services["billing"].record("billing", "Account", account_id)["member_name"] == "Ana"
queue.stop()
system.close()                                          # or: with TestSystem.from_environment() as system
```

| Piece | What it is |
|---|---|
| `system.services[name]` | A `RemoteTestEnvironment` on that service's testing routes: reset, seeds, flows, invariants, stores |
| `system.databases[name]` | The framework's `Database` at that URL: `engine` for any query |
| `system.stores[name]` | A `TestStore` of a `KeyValueContexts` on the framework's `RedisKeyValue`: `contents()`, `empty()`, `store` |
| `system.listeners[name]` | A `BrokerListener`, added in code: it needs channels |
| `system.flow(correlation_id)` | Every service's steps under it, one `FlowRecord`, in the order they started |
| `system.stored_events(correlation_id)` | Every event every database stored under it — each event table found by its columns |

Nothing here is a connector of its own: a database is the framework's `Database`, a store its
`KeyValueContexts`, a broker FastStream's, built from the same URLs the services use, so a test
reads what the services wrote. A flow crosses services by its `correlation_id`, which the
framework hands on with every call and every message; a step another service called names that
step as its `causation_id`.

`BrokerListener(broker, channels, options)` subscribes to each channel on a FastStream broker
before the framework's `FastStreamQueue` starts it. `wait_for(name, correlation_id, timeout)`
returns the message the moment it arrives — a condition the subscriber wakes, not a loop that
asks again — or raises `TimeoutError` naming what was heard instead. Redis pub/sub and Kafka
without a group hand every listener every message; on a RabbitMQ or SQS queue the listener
competes with the service, so give it a queue of its own, bound to the exchange the service
publishes on:

```python
own_queue = RabbitQueue("tests", routing_key="payments.PaymentApproved")
BrokerListener(RabbitBroker(url), [own_queue], {"exchange": "payments"})
```

## Extend it

- A project's own measurements land in each step's `measured`: every instrument declared with
  `metrics` is attributed to the use case that took it.
- An invariant is any function that answers what breaks a rule; it runs as the system.
- The routes are a FastAPI `APIRouter`: a project mounts it under its own prefix
  (`testing_routes(environment, prefix="/qa")`) and guards it as it guards anything else.

## Why

- **Real database, data through the use cases.** A test on the real engine fails where
  production would, and data the use cases wrote holds only what production can hold.
  Laravel's `RefreshDatabase` and factories, and Ecto's SQL sandbox, are the model for the two
  isolation modes.
- **What every component did, from what the buses already announce.** Trace-based testing
  (Tracetest, Malabi) asserts on what each component did inside a request. Here that comes from
  the framework's own listeners and metrics, so it works with no tracing backend.
- **Snapshots for regression.** A snapshot (syrupy) makes a change in behaviour visible as a
  difference, with no assertion written per field.
- **No Gherkin layer.** Step definitions are a second copy of every test to maintain, and there
  is no evidence they repay it. A test calls the use cases, which are already the domain's
  language.

[Application components](README.md) · [Documentation home](../README.md)
