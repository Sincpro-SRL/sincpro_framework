# Test environment: real flows, data from zero, what every component did

A test environment runs a project's flows on its real database, with data set up from zero
through its own use cases, and records what every use case did: its context, the SQL it ran,
what it logged, the cache, the idempotency, an access refusal, its answer. Every component a
use case touches — the database, the stores of the context, a broker — can be read and emptied
from the test. The same environment serves a pytest test, a server a browser test drives, a QA
environment, an AI agent, and a test that drives a system of several services from outside.

> **New tests use `sincpro_framework.test_environment`**: Plan, Do, Check, Act, with typed
> datasets, executions by bounded context, monkey patches that reach one test alone, staging that
> keeps its data, and clients for Python, TypeScript and JavaScript. Its guide is
> [guide.md](../../sincpro_framework/test_environment/guide.md), or `python -m
> sincpro_framework.test_environment guide`. What this page describes — `Seeds`, `TestExposure`,
> `flow`, `TestingProxy` — goes on working and is deprecated; `TestDatabase`, `TestSystem` and
> `BrokerListener` serve both.

| Before | Now |
|---|---|
| `Seeds`, `testing.seed("a_payment")` | `Dataset`, `environment.data.populate(PaymentDataset())` |
| `testing.flow`, `recording()`, `flow.only(...)` | `environment.proxy.executions.<bounded_context>` |
| `testing.simulate(...)`, `Simulation` | `environment.proxy.apply_monkey_patch(MonkeyPatch(...))` |
| `TestExposure.watch`, `.records`, `.probe` | `environment.proxy.dependencies`, `additional_dependencies` |
| `invariants` | `business_rules` |
| `TestingProxy`, `RemoteTestEnvironment` | `TestEnvironmentServer` and the generated client |

To write tests with the deprecated names, start with the guide that comes with the package: `python -m
sincpro_framework.testing guide` ([guide.md](../../sincpro_framework/testing/guide.md)) has the files
of one service, of several, and of a web with its services. This page is the specification.

| You need | You use |
|---|---|
| Data from zero, by name | `Seeds`: functions that call the project's use cases |
| A clean real database in every test | `TestDatabase`: the schema once; emptied or rolled back after each test |
| What each use case did | `FlowRecorder` / `testing.flow`: a `FlowRecord` of `FlowStep`s |
| Rules that must always hold | Invariants, checked after every test |
| What a component holds | `bus.deps.<name>` for a dependency, `TestStore(bus.store(StoreSection.X)).contents()` for a store |
| Regression | `flow.for_snapshot()` with a snapshot tool (syrupy) |
| A dependency that refuses, does not answer, or answers late | `testing.simulate(...)` with a `Simulation` |
| All of it from another process: a browser test, a QA run, an agent | `TestingProxy(environment, service, port)`, and the Python or TypeScript client generated from its contract |
| N services in processes of their own, started and ended by the tests | `TestSystem.start({...})` with `ServiceProcess`, and the `system` fixture |
| N services already running, their databases, stores and broker | `TestSystem.from_environment()`, `BrokerListener` |
| A browser suite in any language on those services | `python -m sincpro_framework.testing run module:processes -- <command>` |
| A use case that writes everything or nothing | `TestDatabase.refusing_writes("stock")` |
| What a bounded context lets its tests see and simulate | `TestExposure(bus)` |
| Never production | `SINCPRO_TEST_TARGET`: `local`, `ci`, `qa` or `staging` |

Everything lives in `sincpro_framework.testing`. `TestDatabase` and `Isolation` need the
`sqlalchemy` extra; `TestingProxy` needs `fastapi`, in the testing environment only;
`RemoteTestEnvironment` and `TestSystem` need `httpx`; `BrokerListener` needs `faststream`.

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
`TestSystem.reset()` — and `TestingProxy` refuse, naming the variable, when it is not set or names anything else. No value names production. The variable says what a process was told: a
deployment that copies a whole QA manifest copies it too, so the app production runs is the one
that never imports the testing entrypoint. A project sets it where its tests start — its `Makefile`, its CI, or its conftest
for a developer's machine:

```python
# tests/conftest.py
os.environ.setdefault("SINCPRO_TEST_TARGET", "local")
```

On `qa` and `staging`, where others reach the server, `TestingProxy` also refuses to start without
`SINCPRO_TEST_TOKEN`. Every request to it presents the token in the `x-sincpro-test-token` header,
or answers 401. On `local` and `ci` the token is optional, and the proxy listens on this machine
only.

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
    """Three members, each owing three months."""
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

A seed takes arguments with defaults, and answers a mapping or a DTO. With a DTO, the clients
generated for a test in another process know its fields:

```python
class APaymentWaiting(DataTransferObject):
    payment: str
    treasurer: str


@seeds.seed
def a_payment_waiting(member_name: str = "María") -> APaymentWaiting:
    """A payment a treasurer has to approve."""
    ...


testing.seed("a_payment_waiting", member_name="Juan")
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

`database.refusing_writes("stock")` is a block in which every write to that table fails, after
what the use case wrote before it: with `OperationalError`, or the `failure` given.

Files are emptied too when the environment is told of them: `TestEnvironment(files=[storage])`, an
`ObjectStorage` in memory or on this machine's disk. One on a bucket is refused.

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
| `outcome` | `completed`, `failed`, or `interrupted`: a failure inside went through it, or an error handler of the bus answered its error |
| `failure_kind`, `failure`, `denied` | The `FailureKind`, the error, and whether access refused it |
| `cache`, `idempotency` | `(namespace, outcome)` of every cache call and idempotent run inside it |
| `measured` | Every other measurement taken inside it: `(instrument, labels, value)` |
| `statements` | Every SQL statement it ran on a database of the environment, with its rows and time; one the database refused, with the driver's error in `failure` |
| `logs` | Every line it logged through the framework's logger: level, event, fields |
| `calls` | Every call it made on a dependency its service watches: `FlowCall(dependency, method, arguments, answer, failure)` |

`flow.use_cases`, `flow.denied`, `flow.failed`, `flow.of(Command)`, `flow.correlation_ids` and
`flow.as_json()` read it. `flow.only(Command)` is its one step, refused with the whole flow when there
is not exactly one; `step.actor` who acted; `flow.outline` who called whom:
`["shop.CommandPlaceOrder", "  shipping.CommandShip"]`. `flow.writes` are the use cases that wrote. `print(flow)` draws all of it.
`testing.stored_events()` are the domain events the databases hold and `testing.rows(table)` its rows.
`with testing.recording() as flow:` is the flow of that block alone. `with testing.nothing_changes():`
fails, naming the tables and the files, when the block changed any.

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

## What a bounded context exposes

`TestExposure` declares what a test may see of a bounded context beyond its flows, and which of its
dependencies a test may simulate. It is a testing component: the bus has no method for it, and
production code never finds one.

```python
exposure = TestExposure(billing)
exposure.watch("payment_gateway", "notifier", failures=[GatewayClosed])
exposure.records([Account, Invoice])                 # readable by id through billing's repository
exposure.stores(StoreSection.CACHE)                  # the cache's contents readable


@exposure.probe
def receipts_uploaded(prefix: str = "") -> list[str]:
    """The receipts in the bucket under `prefix`."""
    return billing.deps.storage.keys(prefix)


environment = TestEnvironment(databases=[…], seeds=seeds, exposures=[exposure])
```

| Declared | A test gets |
|---|---|
| `watch(*dependencies)` | `step.calls` on each step of the flow: was it called, with what, what it answered or raised, by which use case. And `simulate` on each of its methods |
| `watch("identity_provider", hide=["password"])` | The same, those arguments and fields as `<hidden>` |
| `watch("payment_gateway", failures=[GatewayClosed])` | The errors of its own the dependency raises, named by a test in another process |
| `records(entities, repository="repository")` | A record as the bus's repository reads it, with the relations asked for |
| `stores(*sections)` | What each store holds, by key |
| `@exposure.probe` | Any question of the project's own |

A watched dependency is the same instance put back under its name by a recorder of its calls
(`add_dependency(..., replaces=)`); to the features it is the dependency: its attributes,
`isinstance`, `with`, `[]` answer as before. An argument that cannot be written as JSON is recorded
by its type; it never breaks the call.

Two `FlowCall`s are equal by what was called; `call.answer`, `call.failure` and `call.simulated` are
read apart. A flow shows every argument as it was sent: name in `hide` what QA must not read. A call
made in a thread belongs to its step when the thread carries the context, as `ContextExecutor` and
`ContextThread` do; one from a bare `threading.Thread` is on no step.

## Simulate a dependency

The other side of a flow — a payment gateway, a mail server — cannot be asked to fail. A
`Simulation` stands in for one method of a watched dependency until the test ends:

```python
testing.simulate(payments, "payment_gateway", "charge", Simulation(failure=TimeoutError(), times=2))
```

| Simulation | The method |
|---|---|
| `Simulation(answer=Receipt(number="1"))` | Answers this; the real one is not reached |
| `Simulation(failure=GatewayClosed("until monday"))` | Raises it |
| `Simulation(failure=TimeoutError(), times=2)` | Fails twice, then works as always |
| `Simulation(delay=timedelta(seconds=3), call_through=True)` | Runs, three seconds late |

The service runs its own code up to that method, so its retries, its circuit breaker and its
compensations are what the test proves. Simulations with `times` run first, in the order they were
added; then the one without, if there is one; then the dependency itself. A reset and the end of the
test clear them.

## A test in another process: `TestingProxy`

A browser test, a mobile test, a QA run or an AI agent runs outside the service, in any language. It
**acts** through the application, as a user does. It **prepares and checks** through the
`TestingProxy`: a second server in the same process, on a thread and a port of its own.

```
┌──────────── payments service: one process ────────────┐
│  The application              TestingProxy            │
│  REST, RPC, gRPC,             its own thread          │
│  queue, cron                  its own port (9900)     │
│        └───> buses, dependencies, stores <───┘        │
└───────▲──────────────────────────▲────────────────────┘
        │ acts                     │ prepares and checks
   browser, app, client        test in Python or TypeScript
```

The service starts it in its **testing entrypoint**, which production never imports:

```python
# payments/entrypoints/testing.py
proxy = TestingProxy(environment, "payments", port=9900)

if __name__ == "__main__":
    proxy.start()          # returns once it answers; raises OSError when the port is taken
    run_worker()           # the application as always: REST, RPC, gRPC, a queue, a cron
```

It publishes what the environment declares and nothing else, as operations with typed arguments and
answers:

| Operation | Does |
|---|---|
| `reset()` | Every table and every store empty, no flow recorded, nothing simulated |
| `seeds.<name>(...)` | Runs a seed with its arguments; answers what it created |
| `flow(correlation_id)` | What each use case did under that `x-correlation-id` |
| `wait_for(use_case, correlation_id)` | The step, the moment it ends: a message handled, a cron's tick |
| `records.<entity>(id, relations)` | A record, or nothing; a relation that is not named is not on it |
| `stores.<section>()` | What an exposed store holds |
| `probes.<name>(...)` | An exposed probe |
| `simulate.<dependency>_<method>(...)` | A `Simulation`, its answer typed as the method's |
| `records.every_<entity>()` | Every record of that entity |
| `stored_events(correlation_id)` | The domain events its databases hold |
| `broken_invariants()` | The rules that do not hold |
| `hold(...)`, `release(...)` | One run at a time |

A record, store or dependency two bounded contexts of the service name alike is qualified by each:
`records.billing_account`, `records.members_account`. A probe goes by its function's name, so two of
one name are refused.

### Its clients are generated

```sh
python -m sincpro_framework.testing export-contract payments.entrypoints.testing:proxy contracts
python -m sincpro_framework.service_client contracts/payments_testing.contract.json --out clients
npx sincpro-client generate contracts/payments_testing.contract.json --out src/payments_testing
```

For the Python client one command does both: `python -m sincpro_framework.testing client
payments.entrypoints.testing:proxy clients`. None of them touches a database. With no client
generated, `RemoteTestEnvironment.call("seeds.a_payment_waiting", member_name="Juan")` runs anything
the proxy publishes by its name. `bytes`, in an argument or an answer, travel as base64 text.

A running proxy serves the same contract at `/client-contract.json`. The editor completes seeds,
arguments and answers, and a wrong name is an error before the test runs:

```python
payments = RemoteTestEnvironment("http://127.0.0.1:9900").client(PaymentsTestingClient)

created = payments.seeds.a_payment_waiting(member_name="Juan")
payments.simulate.payment_gateway_charge(failure=PaymentGatewayFailure.GATEWAY_CLOSED, times=1)
# … the test approves the payment through the application …
payment = payments.records.payment(id=created.payment, relations=[PaymentRelation.MONTHS])
```

```ts
const payments = clientOf(restOperations(restTransport({ base: "http://127.0.0.1:9900" })));

const created = await payments.seeds.aPaymentWaiting({ member_name: "Juan" });
await payments.simulate.paymentGatewayCharge({ failure: "GatewayClosed", times: 1 });
// … the browser approves the payment …
const payment = await payments.records.payment({ id: created.payment, relations: ["months"] });
```

`RemoteTestEnvironment` has what every service offers — `reset`, `flow`, `wait_for`,
`broken_invariants`, `hold` — and gives the service's own client. It refuses a client generated from
another contract than the one the service publishes.

A flow is found by its correlation: the test sends `x-correlation-id` with what it does on the
application, and a web app whose own server calls the API passes the header on. An agent reads
`/client-contract.json` and knows what each service offers; `curl` is enough to use it.

### Why JSON over HTTP

- **Every language speaks it already.** Python, TypeScript, a CI job, a browser and `curl` need no
  library to reach it. gRPC needs a compiler and does not run in a browser; a message queue needs a
  broker, and a test needs the answer now.
- **It is not the application's protocol.** A gRPC service, a worker with no web application and a
  cron are tested the same way, and what the application serves does not change.
- **Its own thread and port, in the same process.** The buses, the wrapped dependencies and the
  stores in memory exist only there: a proxy in another process would see only the database and the
  broker. On a port of its own it can be closed to everyone, and is never mixed with the API.
- **Nothing new to maintain.** It is a bounded context published by the framework's own REST
  gateway, so the contract and both client generators are those of any service.

Toxiproxy and WireMock are controlled this way — an HTTP API on a port apart from the traffic, with
a reset —, and Spring Boot Actuator serves its management endpoints from the application's process on
a port of their own.

### Its limits

- **One replica per service.** Flows and simulations are of one process. When a second one answers
  at the same address, the Python client says so instead of mixing them.
- **A server that forks** (gunicorn) starts the proxy in its worker: a thread is not carried into a
  forked process. `CronProcess` runs its jobs in a process of its own, and the proxy starts inside it.
- **A command or a one-off job** ends, and its proxy with it. What it left is checked in the database.
- **A dependency bound to the application's event loop** cannot be called by a probe, which runs on
  the proxy's thread.
- **A reset does not empty a broker's queue.** A message still waiting can write into the clean
  database: end a test with `wait_for`.
- **A simulation is of the process, not of a request.** Two tests on one service at the same time
  see each other's: `hold` it.

## A system of services

When the system is several services, each its own process and database, the test runs in its
own process and reaches each piece directly. `TestSystem.start` runs them itself:

```python
with TestSystem.start({
    "billing": ServiceProcess(
        "tests.services.billing",
        {"BILLING_DATABASE": "{database}"},
        database="sqlite:///{folder}/billing.sqlite3",
    ),
    "web": ServiceProcess(["npm", "run", "start", "--", "--port", "{port}"], folder="../web"),
}) as system:
    system.http("billing").post("/accounts", json={"name": "Ana"})
    system.flow()
```

A `ServiceProcess` is a Python module or any command line, and what it is told. `{port}`,
`{testing_port}`, `{database}`, `{folder}` (temporary, of this run), `{billing}` (where that process
answers) and `{billing.testing}` (its proxy) are replaced in its command, its environment and its
database. A module is a testing entrypoint: `TestingProxy(environment, "billing").serve(app)` takes its
two ports by itself. The system waits for the ports each process was given. One that does not start is an error
with the end of its log. Every process, and those it started, end with the system.

`system.http(name)` is an `httpx.Client` at that application whose calls carry the correlation of
the test in play, so `system.flow()` and `system.stored_events()` need none; `reset()` begins
another. `system.rows(name, table)` is what a table holds and `system.log(name)` what a process
wrote. `invariants=[rule]` are the rules
across services: each is asked with the system and answers what breaks it. In pytest, the project's `test_system` fixture answers the system and `system` is reset for each
test, with the seeds its marker names (`@pytest.mark.seed("billing.an_account")`) already run.

`python -m sincpro_framework.testing run tests.system:processes -- npx playwright test` starts the
same system for a command in any language, which finds each application at
`SINCPRO_TEST_ADDRESS__<NAME>`, and ends with that command's exit code.

`TestSystem.from_environment()` reads services already running from the environment:

```
SINCPRO_TEST_ADDRESS__MEMBERS=https://members.qa                        the application, for system.http
SINCPRO_TEST_TARGET=qa
SINCPRO_TEST_SERVICE__MEMBERS=http://members-testing:9900               its testing proxy
SINCPRO_TEST_SERVICE__BILLING=http://billing-testing:9900
SINCPRO_TEST_DATABASE__MEMBERS=postgresql+psycopg://…/members           a SQLAlchemy URL
SINCPRO_TEST_DATABASE__BILLING=postgresql+psycopg://…/billing
SINCPRO_TEST_STORE__VALKEY=redis://valkey.qa:6379/0                     Redis or Valkey
SINCPRO_TEST_TOKEN=…                                                    what those proxies ask for
SINCPRO_TEST_RUN=…                                                      the run, shared by its processes
```

```python
system = TestSystem.from_environment()
broker = RedisBroker(os.environ["BROKER_URL"])
system.listeners["events"] = BrokerListener(broker, ["billing.account.v1.opened"])
queue = FastStreamQueue(broker).start()

system.hold("nightly regression")                       # no other run on these services meanwhile
system.reset()                                          # every service, database, store, listener
members = system.services["members"].client(MembersTestingClient)
billing = system.services["billing"].client(BillingTestingClient)

members.seeds.a_member(name="Juan")
billing.simulate.notifier_welcome(delay_seconds=0.5, call_through=True)
httpx.post(f"{MEMBERS_URL}/members/members", json={"name": "Ana"},
           headers={"x-correlation-id": "registering-ana"})

system.services["billing"].wait_for("CommandOpenAccount", "registering-ana")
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
assert billing.records.account(id=account_id).member_name == "Ana"
queue.stop()
system.close()                                          # releases the hold; or: with TestSystem.from_environment() as system
```

| Piece | What it is |
|---|---|
| `system.services[name]` | A `RemoteTestEnvironment` on that service's proxy; `.client(BillingTestingClient)` is its generated client |
| `system.hold(holder)` | This run alone on every service, until `release`, `close`, or five minutes without a call. Another run is refused with 409, naming who has it |
| `system.databases[name]` | The framework's `Database` at that URL: `engine` for any query |
| `system.stores[name]` | A `TestStore` of a `KeyValueContexts` on the framework's `RedisKeyValue`: `contents()`, `empty()`, `store` |
| `system.listeners[name]` | A `BrokerListener`, added in code: it needs channels |
| `system.flow(correlation_id)` | Every service's steps under it, one `FlowRecord`, in the order they started |
| `system.stored_events(correlation_id)` | Every event every database stored under it — each event table found by its columns |

Each service has a proxy of its own; there is none in the middle to keep up to date. Data across
services is seeded in the test's order: what one seed answered is an argument of the next one, on
another service. In Kubernetes the proxy is a second container port and a `Service` for it, only in
the testing manifests. The token travels with every request, so from outside the cluster the proxy is
reached over HTTPS or a tunnel (`kubectl port-forward`), never over plain HTTP. Test processes in several languages that share a hold declare the same
`SINCPRO_TEST_RUN`, sent as `x-sincpro-test-run`.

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
- `proxy.app()` is the ASGI application the proxy serves: a test in the same process calls it with a
  Starlette `TestClient` (`RemoteTestEnvironment("", http=TestClient(proxy.app()))`), and a project
  that needs another server gives it that.
- An error of a dependency that needs more than a message is a function that builds it:
  `watch("payment_gateway", failures=[insufficient_funds])`.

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
