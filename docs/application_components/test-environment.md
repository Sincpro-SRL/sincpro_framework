# Test environment: real flows, data from zero, what every component did

A test environment runs a project's flows on its real database, with data set up from zero
through its own use cases, and records what every use case did: its context, the cache, the
idempotency, an access refusal, its answer. The same environment serves a pytest test, a server a
browser test drives, a QA environment and an AI agent.

| You need | You use |
|---|---|
| Data from zero, by name | `Seeds`: functions that call the project's use cases |
| A clean real database in every test | `TestDatabase`: the schema once; emptied or rolled back after each test |
| What each use case did | `FlowRecorder` / `testing.flow`: a `FlowRecord` of `FlowStep`s |
| Rules that must always hold | Invariants, checked after every test |
| Regression | `flow.for_snapshot()` with a snapshot tool (syrupy) |
| All of it from a browser, a QA run or an agent | `testing_routes(environment)`, `RemoteTestEnvironment(base_url)` |

Everything lives in `sincpro_framework.testing`. `TestDatabase` and `Isolation` need the
`sqlalchemy` extra; `testing_routes` needs `fastapi`; `RemoteTestEnvironment` needs `httpx`.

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

1. **A clean database.** Every test starts empty; the schema was built once for the session.
2. **The seeds of its marker.** `@pytest.mark.seed("a", "b")` runs them in order before the test;
   what they created is `testing.created`. `testing.seed("c")` runs one more inside the test.
3. **The flow.** `testing.flow` is every use case the test set going, seeds included, in the
   order it started.
4. **The invariants checked after it.** A test that leaves data no rule allows fails, naming the
   invariant and what breaks it. A test that breaks one on purpose names it:
   `@pytest.mark.without_invariants("every_member_covers_their_dues")`.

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
| `context` | What the flow carried: user, tenant, language, the project's own keys |
| `command`, `response` | What it was handed and what it answered, as JSON values |
| `outcome` | `completed`, `failed`, or `interrupted` (a failure inside went through it) |
| `failure_kind`, `failure`, `denied` | The `FailureKind`, the error, and whether access refused it |
| `cache`, `idempotency` | `(namespace, outcome)` of every cache call and idempotent run inside it |
| `measured` | Every other measurement taken inside it: `(instrument, labels, value)` |

`flow.use_cases`, `flow.denied`, `flow.failed`, `flow.of(Command)`, `flow.correlation_ids` and
`flow.as_json()` read it.

The recorder builds this from what every bus already announces: the process's start, completion
and failure listeners and the process's metrics recorder, through which the cache's and the
idempotency's outcomes go. It needs no OpenTelemetry. While it records, the recorder that was in
place keeps receiving every measurement.

## Regression

`flow.for_snapshot()` is the flow without what changes on every run: identifiers and moments are
masked, durations left out, and each step names its caller by position. Compared with a snapshot
committed next to the test, a change in behaviour fails with a difference that names the step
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
    app.include_router(testing_routes(environment))
```

| Route | Does |
|---|---|
| `POST /testing/reset` | Every table empty, no flow recorded |
| `GET /testing/seeds` | The seeds there are |
| `POST /testing/seeds/{name}` | Runs one; answers what it created |
| `GET /testing/flows/{correlation_id}` | What each use case of that request did |
| `GET /testing/invariants` | `{"broken": {…}}`: the rules that do not hold |

Building the routes starts recording the server's flows. A request that sends
`x-correlation-id` runs under it, so the caller names the flow it reads back. A web app whose
own server calls the API passes the header on with the request.

A Playwright test seeds through the API, drives the screens under one correlation id, and asserts
what the backend did behind them:

```ts
test("a member pays a month", async ({ page, request }) => {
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
qa = RemoteTestEnvironment("https://qa.example.bo")
qa.reset()
created = qa.seed("three_members_with_dues")
httpx.post(f"{qa.base_url}/api/payments", json={...}, headers={"x-correlation-id": "qa-pay-1"})
assert qa.flow("qa-pay-1").denied == []
assert qa.broken_invariants() == {}
```

An AI agent that drives a browser and reads Redis or Postgres directly uses the same routes. A
seed answers the ids it created, and a flow names each use case's command, cache namespaces and
outcome. The agent knows what to look for and where.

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
