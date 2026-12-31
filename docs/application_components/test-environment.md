# Test environment

A test environment gives a test the real application — its use cases, its database, its queues — with
one place to prepare data, read what ran and change what a dependency answers. The same test reads the
same way inside the process, from another service, or from a browser suite in TypeScript.

## The problem

A payment is charged by a bank, stored in PostgreSQL and announced through a queue to a worker that
writes to the member. Three questions matter before a release: what happens when the bank does not
answer, whether a second click charges twice, and whether the worker really ran.

A unit test with a fake bank answers none of them: it proves the fake. A browser test on the deployed
system sees the page and nothing behind it, and cannot make the bank fail. A team then adds a test-only
endpoint, a global flag that makes the bank fail for everybody, and a script that empties the database
— and staging, which other people use, stops being usable.

## The engineering concept

- **Plan, Do, Check, Act** ([ASQ](https://asq.org/quality-resources/pdca-cycle)) is the cycle of each
  test: prepare, use the application, compare what happened, leave the environment as it was.
- A **test double** ([Fowler](https://martinfowler.com/bliki/TestDouble.html)) stands for a dependency.
  Here it stands for one method, during one test, on the application that really runs.
- **Correlation** ([Hohpe and Woolf](https://www.enterpriseintegrationpatterns.com/patterns/messaging/CorrelationIdentifier.html))
  tells which work belongs to which request. It is what separates one test from everything else on a
  shared environment.

## How the industry solves it, and the alternatives

| Approach | What it gives | What it leaves out |
|---|---|---|
| `unittest.mock`, pytest `monkeypatch` | Any function replaced in this process | Another process, another language, the type of the answer |
| WireMock, MockServer | A stand-in HTTP server for a partner | Dependencies that are not HTTP; the partner is replaced for every caller |
| Toxiproxy | Real network failures | Answers with a business meaning, such as a refused card |
| Testcontainers | Real databases and brokers | What the application did with them |
| Trace-based testing | What ran, across services | Changing what a dependency answers; it needs a tracing backend |

They combine with this one: Testcontainers can start the database it tests on.

## How Sincpro does it, and why

- **One facade, `environment.proxy`.** Dependencies, executions, context and stores are read in one
  place, by the names the application registered. No component is exposed by hand.
- **A patch belongs to a test run.** The identity of the run is the correlation id the framework already
  carries over HTTP, queues and services. A patch reaches every replica and worker that shares the
  storage, and nobody whose request is not part of that test.
- **An answer has the type the method declares.** It is checked when the patch is applied, and named by
  its field when it does not fit, so a double cannot drift from the real contract in silence.
- **A patch nobody used fails the test.** Otherwise a renamed method leaves a test that proves nothing.
- **The data policy is declared, never guessed.** `CLEAN_AFTER_EACH_TEST` empties the environment around
  each test, one at a time. `PRESERVE_EXISTING_DATA` never empties nor migrates; staging accepts no
  other.
- **Clients are generated.** Datasets, dependencies, their errors and the names of the use cases are
  read from the application, and `--check` fails in CI when they changed.
- **Production has none of it.** No production module imports the package, and the process says it is
  a test target through `SINCPRO_TEST_TARGET`.

```mermaid
sequenceDiagram
    participant T as Test
    participant E as Test environment
    participant S as Shared storage
    participant A as Web replica
    participant W as Worker
    T->>E: start_test_run, populate, apply_monkey_patch
    E->>S: run, patch
    T->>A: request with the identity of the run
    A->>S: is this method patched for this run?
    A->>W: message, same correlation
    W->>S: what ran, recorded for this run
    T->>E: executions, dependency calls
    T->>E: finish_test_run
    E->>S: report kept, patches removed
    E->>A: data cleaned, or preserved
```

## Executable example

The blocks run in order as one module, in a process where `SINCPRO_TEST_TARGET=local`.

### The application

It imports nothing of the test environment.

```python
from sqlalchemy import Column, Integer, MetaData, Table, Text, func, insert, select, update

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.data_layer.orm import Database

metadata = MetaData()
payment_table = Table(
    "payment",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("amount", Integer),
    Column("status", Text),
)
database = Database("sqlite:///payments.db")


class ChargeResponse(DataTransferObject):
    is_approved: bool
    authorization_code: str = ""


class PaymentGateway:
    def charge_payment(self, payment_id: int, amount: int) -> ChargeResponse:
        return ChargeResponse(is_approved=True, authorization_code="from-the-bank")


class CommandCreatePayment(DataTransferObject):
    amount: int


class CommandChargePayment(DataTransferObject):
    payment_id: int


class ResponsePayment(DataTransferObject):
    payment_id: int
    status: str


payments = BoundedContext("payments", log_after_execution=False)
payments.add_dependency("payment_gateway", PaymentGateway())


@payments.feature(CommandCreatePayment)
class CreatePayment(Feature):
    def execute(self, dto: CommandCreatePayment) -> ResponsePayment:
        with database.engine.begin() as connection:
            created = connection.execute(
                insert(payment_table).values(amount=dto.amount, status="pending")
            )
        return ResponsePayment(payment_id=created.inserted_primary_key[0], status="pending")


@payments.feature(CommandChargePayment)
class ChargePayment(Feature):
    payment_gateway: PaymentGateway

    def execute(self, dto: CommandChargePayment) -> ResponsePayment:
        with database.engine.begin() as connection:
            this_payment = payment_table.c.id == dto.payment_id
            amount = connection.scalar(select(payment_table.c.amount).where(this_payment))
            answered = self.payment_gateway.charge_payment(dto.payment_id, amount)
            status = "paid" if answered.is_approved else "rejected"
            connection.execute(update(payment_table).where(this_payment).values(status=status))
        return ResponsePayment(payment_id=dto.payment_id, status=status)
```

### The declaration

A dataset creates data through the use cases that create it in production. A business rule answers what
breaks it, and holds after every test. Both run as the system, so no permission refuses the data nor
hides a row; a dataset that acts as a person says so with `security.as_identity`.

```python
from sincpro_framework.test_environment import (
    DataPolicy,
    Dataset,
    EnvironmentTarget,
    TestEnvironment,
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.adapters.database import TestDatabase


class PendingPaymentData(DataTransferObject):
    payment_id: int


class PendingPaymentDataset(Dataset[PendingPaymentData]):
    """A payment that waits to be charged."""

    amount: int = 150

    def create(self) -> PendingPaymentData:
        created = payments(CommandCreatePayment(amount=self.amount), ResponsePayment)
        return PendingPaymentData(payment_id=created.payment_id)


def count_payments() -> int:
    with database.engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(payment_table)) or 0


def no_payment_is_negative() -> list[int]:
    with database.engine.connect() as connection:
        negative = select(payment_table.c.id).where(payment_table.c.amount < 0)
        return list(connection.scalars(negative))


environment = TestEnvironment(
    TestEnvironmentConfiguration(
        target=EnvironmentTarget.LOCAL,
        data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
        bounded_contexts=[payments],
        databases=[TestDatabase(database, metadata)],
        datasets=[PendingPaymentDataset],
        business_rules=[no_payment_is_negative],
    )
)
assert environment.check_readiness().is_ready
```

### One test: Plan, Do, Check, Act

```python
from sincpro_framework.test_environment import ErrorKind, MonkeyPatch, RaiseError

gateway = environment.get_dependency(PaymentGateway)

with environment.test_run("the bank does not answer"):
    # Plan
    pending = environment.data.populate(PendingPaymentDataset(amount=80))
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(
            method=gateway.charge_payment,
            behavior=RaiseError(ErrorKind.TIMEOUT),
            maximum_calls=1,
        )
    )

    # Do
    try:
        payments(CommandChargePayment(payment_id=pending.payment_id))
    except TimeoutError:
        pass
    second = payments(CommandChargePayment(payment_id=pending.payment_id), ResponsePayment)

    # Check
    executions = environment.proxy.executions.payments
    assert second.status == "paid"
    assert executions.count_executions(CommandChargePayment) == 2
    assert executions.get_execution_order() == [
        "CommandCreatePayment",
        "CommandChargePayment",
        "CommandChargePayment",
    ]
    refused, accepted = environment.proxy.get_dependency_calls(gateway.charge_payment)
    assert refused.was_monkey_patched and not accepted.was_monkey_patched
    assert accepted.arguments == {"payment_id": pending.payment_id, "amount": 80}

# Act: the patch removed, the rules verified, the data cleaned — also when the block fails
assert count_payments() == 0
```

### Nothing changed

A use case that is refused, or that fails half way, leaves every table and every file as they were:

```python
with environment.test_run("the bank does not answer, and nothing is stored"):
    pending = environment.data.populate(PendingPaymentDataset())
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT))
    )
    with environment.data.verify_unchanged():
        try:
            payments(CommandChargePayment(payment_id=pending.payment_id))
        except TimeoutError:
            pass
```

From TypeScript, `await environment.data.verifyUnchanged(async () => { … })`. It reads the whole
database, so it is refused where existing data is preserved.

### What a patch answers

```python
from sincpro_framework.test_environment import (
    InvalidMonkeyPatch,
    PythonExpression,
    ReturnResponse,
    SequentialBehaviors,
    TestRunFailed,
)


def charge(amount: int) -> str:
    created = environment.data.populate(PendingPaymentDataset(amount=amount))
    command = CommandChargePayment(payment_id=created.payment_id)
    return payments(command, ResponsePayment).status


with environment.test_run("answers of the bank"):
    refused_card = ReturnResponse(ChargeResponse(is_approved=False))
    accepted_card = ReturnResponse(ChargeResponse(is_approved=True))
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(
            method=gateway.charge_payment,
            behavior=SequentialBehaviors([refused_card, accepted_card]),
        )
    )
    assert [charge(10), charge(10), charge(10)] == ["rejected", "paid", "paid"]

    only_small_ones = PythonExpression('lambda payment_id, amount: {"is_approved": amount < 100}')
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(method=gateway.charge_payment, behavior=only_small_ones)
    )
    assert [charge(99), charge(100)] == ["paid", "rejected"]

    try:
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=gateway.charge_payment,
                behavior=ReturnResponse({"is_approved": "no idea"}),
            )
        )
        raise AssertionError("an answer of another type is refused")
    except InvalidMonkeyPatch as error:
        assert "is_approved" in str(error)
```

### What day it is

A due date, a session that ends, the close of a month: a test that waits for the day passes today and fails on
the 31st. It says what time it is instead:

```text
environment.clock.travel_to(datetime(2027, 1, 31, 23, 50, tzinfo=ZoneInfo("America/La_Paz")))
invoices(CommandCloseMonth())
environment.clock.advance(timedelta(hours=8))      # the session is over
```

`datetime.now`, `date.today` and `time.time` go on from there in every process of the application, which reads it as
each request and each use case begins; the real time is back when the test ends. `time.monotonic` is never moved, so
no timeout is met by it. Two clocks are not the application's: the database server's — SQL that asks for `now()` —
and the browser's, which Playwright moves with `page.clock`.

### What fails a test that passed

```python
try:
    with environment.test_run("a negative payment"):
        environment.data.populate(PendingPaymentDataset(amount=-5))
    raise AssertionError("a broken business rule fails the test")
except TestRunFailed as error:
    assert "no_payment_is_negative" in str(error)

try:
    with environment.test_run("a patch nobody used"):
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(method=gateway.charge_payment, behavior=refused_card)
        )
    raise AssertionError("an unused patch fails the test")
except TestRunFailed as error:
    assert "never used" in str(error)

environment.close()
database.engine.dispose()
```

**Where each test goes** — by bounded context, across them, in the browser — and a feature written test
first: `python -m sincpro_framework.test_environment guide`, which comes with the package.

<a id="with-pytest"></a>

## With pytest

The plugin gives each test the fixture `environment`, already inside a test run. No test starts when the
environment is not ready, and pytest says what is missing.

```text
# tests/conftest.py
pytest_plugins = ("sincpro_framework.test_environment.plugin",)

@pytest.fixture(scope="session")
def test_environment() -> TestEnvironment:
    return TestEnvironment(configuration)

# tests/test_payments.py
def test_a_payment_is_charged_once(environment: TestEnvironment): ...
```

`pytest --test-evidence=evidence` writes one JSON file for each failed test: what ran, its SQL, its
logs, its patches and who applied them.

<a id="tests-in-another-process-or-language"></a>

## Tests in another process or language

A module of the service that production never imports serves the environment beside the application:

```text
# payments/entrypoints/test_environment.py
server = TestEnvironmentServer(environment, "payments")

if __name__ == "__main__":
    server.serve(app)
```

```bash
python -m sincpro_framework.test_environment describe payments.entrypoints.test_environment:server
python -m sincpro_framework.test_environment generate-client payments.entrypoints.test_environment:server \
    --language typescript --output e2e/clients
```

| `--language` | Writes |
|---|---|
| `python` | `payments_test_environment.py` |
| `typescript`, `javascript` | `payments_test_environment.js` and its types, `payments_test_environment.d.ts` |

Generation stops, naming them, when methods of the project do not say their types. A method whose
arguments no JSON carries stays in the client as a name to patch and count; `describe` says why.
`--check` writes nothing and fails when a file is not what the application publishes today. Every
version of Python writes the same client.

```typescript
const environment = new PaymentsTestEnvironment({ address: "http://127.0.0.1:9900" });

test("a payment the bank refuses is rejected", async ({ page }) => {
  await environment.runTest("a refused payment", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset({ amount: 150 }));
    await environment.proxy.applyMonkeyPatch({
      method: environment.proxy.dependencies.payments.paymentGateway.chargePayment,
      behavior: new ReturnResponse({ is_approved: false, authorization_code: "" }),
    });

    await page.setExtraHTTPHeaders(environment.requestHeaders);
    await page.goto(`/payments/${payment.payment_id}`);
    await page.getByRole("button", { name: "Charge" }).click();

    await expect(page.getByText("Rejected")).toBeVisible();
    expect(await environment.proxy.executions.payments.countExecutions("CommandChargePayment")).toBe(1);
  });
});
```

A request is part of a test when it carries `test_run.request_headers` (`environment.requestHeaders`).

A test over several services starts them with `TestSystem`, and one run covers them all — with what
`system.http` calls:

```text
with TestSystem.start(processes) as system:
    shop = system.open_environment("shop", ShopTestEnvironment)
    shipping = system.open_environment("shipping", ShippingTestEnvironment)
    with system.test_run("a paid order is shipped"):
        order = shop.data.populate(PaidOrderDataset())
        system.http("shop").post(f"/orders/{order.order_id}/ship")
        shipping.proxy.executions.shipping.wait_until_completed("CommandShip")
```

`python -m sincpro_framework.test_environment run tests.system:processes -- npm run e2e` starts the same
processes, runs a command on them — a Playwright suite — and ends them.

`run --systems 3` starts three whole systems, for a suite of three workers: a test empties the backend it runs
on, so two at a time need two. Each system has its own ports, folder and database — `{worker}` in the name of a
PostgreSQL database creates it before and drops it after —, and `SINCPRO_TEST_SYSTEMS` lists what each one
declares, as JSON, in the order of its number. The `SINCPRO_TEST_ADDRESS__…` variables are the first one's.

`run --logs test-logs` keeps what each process writes, live and after the run: `test-logs/0/shop.log`, by the number
of its system.

`summarizeReport(await environment.finishTestRun())` is the evidence in a few lines: attached to a
Playwright test (`testInfo.attach`), its report shows what the backend did beside what the screen showed.

When several contexts register the same class — a `repository` each —, a client writes its type once,
`RepositoryDependency`. When they differ, each has its own, `PaymentsStoreDependency`.

When the application does not answer the end of a run, the client keeps it open: finishing it again, or
starting the next one, completes it and reads the same report.

<a id="replicas-and-staging"></a>

## Replicas, workers and staging

Processes that share an application share a storage: `storage=RedisKeyValue.from_url(redis_url)`. A
worker that declares only some of the bounded contexts gives the `name` its service has.

On staging, `DataPolicy.PRESERVE_EXISTING_DATA` leaves every row where it is, several tests run at
once, and a business rule that was already broken when the test began is not blamed on it.
`SINCPRO_TEST_TOKEN` is required there: whoever holds it can call the published methods, so
`excluded_dependencies` names what no test may touch. The identity of a run selects its patches: it is
a secret of the test.

## Reference

### `TestEnvironmentConfiguration`

| Option | Meaning |
|---|---|
| `target` | `EnvironmentTarget`: `LOCAL`, `CONTINUOUS_INTEGRATION`, `QUALITY_ASSURANCE`, `STAGING`; the same `SINCPRO_TEST_TARGET` says |
| `data_policy` | `DataPolicy`: `CLEAN_AFTER_EACH_TEST` or `PRESERVE_EXISTING_DATA` |
| `bounded_contexts` | The buses under test |
| `databases`, `object_storages` | What is cleaned, a `TestDatabase` each |
| `datasets`, `business_rules` | The data a test starts from, and what always holds |
| `additional_dependencies` | By name, what no context registers and a test reads: a query of its own, a connection |
| `excluded_dependencies` | Registered names left as they are, neither recorded nor patched |
| `dependency_errors` | Functions that build an error that takes more than a message |
| `sensitive_fields` | Fields whose value is hidden in recorded calls |
| `storage`, `name` | Where runs are kept, and what tells this application's apart |
| `test_run_duration`, `maximum_executions` | One hour and 5000 executions unless given |
| `allowed_hosts` | The machines a test may reach beside this one; going to any other is refused and fails the test. `frozenset()` allows none, `None` — unless given — all. What does not connect through Python's `socket` (libpq, gRPC) is not seen |
| `allows_python_functions` | Whether a client may send whole functions; `LOCAL` and `CONTINUOUS_INTEGRATION` only |

### `TestEnvironment`

| Member | Answers |
|---|---|
| `check_readiness()` | `ReadinessReport`: databases, migrations, contexts, storage |
| `test_run(holder, evidence_folder)` | The context manager of one test; `TestRunFailed` when it passed and something is wrong |
| `start_test_run()`, `finish_test_run()` | The same in two calls; `finish_test_run` answers a `TestReport` |
| `data.populate(dataset)`, `data.clean()` | What the dataset creates; everything empty |
| `data.verify_unchanged()` | A context manager: `StoredDataChanged` when a row or a file is not as it was before the block |
| `data.reject_writes(table)` | A context manager: every write of the test to the table raises `OperationalError`, in every process; a table nothing was written to fails the test |
| `clock.travel_to(moment)`, `clock.advance(duration)` | What time the application believes it is, in every process, until the test ends; the moment says its time zone. Needs `sincpro-framework[testing]` |
| `get_dependency(type)` | The dependency of that type, typed |
| `verify_business_rules()`, `create_report()` | The rules broken, the evidence so far |

### `TestSystem`

`TestSystem.start(processes)` starts the services; `TestSystem.from_environment()` reaches those already running,
by the variables that `declared` has for the ones started here:

| Variable | Says |
|---|---|
| `SINCPRO_TEST_ADDRESS__<NAME>` | Where the application answers its users |
| `SINCPRO_TEST_SERVICE__<NAME>` | Where its test environment answers |
| `SINCPRO_TEST_DATABASE__<NAME>`, `SINCPRO_TEST_STORE__<NAME>` | A SQLAlchemy URL; a Redis or Valkey one |
| `SINCPRO_TEST_TOKEN` | What those test environments ask for |

| Member | Answers |
|---|---|
| `open_environment(name, client_type)` | The test environment of a service, as its generated client types it |
| `test_run(holder)` | The context manager of one test over every environment opened |
| `http(name)` | An `httpx.Client` at the application; what it calls is part of the test |
| `rows(name, table)`, `stored_events()` | What a database holds; the domain events every one stored for this test |
| `stores`, `databases`, `listeners` | Read straight: `stores["valkey"].contents()`; a `BrokerListener` is added in code |
| `log(name)`, `declared` | What a process started here wrote; the variables another process finds it by |

### `environment.proxy`

| Member | Answers |
|---|---|
| `dependencies.<bounded_context>.<name>` | A dependency with its own methods; the context is named as in `executions`. An additional one is `dependencies.<name>` |
| `executions.<bounded_context>`, `executions` | `count_executions`, `was_executed`, `get_executions`, `get_last_execution`, `get_execution_order`, `wait_until_completed` |
| `context` | `get_last_context()`, `get_value(name)` |
| `cache`, `sessions`, `drafts`, `interactions` | `get_values()`, `clear()` |
| `domain_events` | `get_events(name)`, `count_events(name)` |
| `apply_monkey_patch(patch)` | Nothing; `remove_monkey_patches()` and `get_monkey_patches()` beside it |
| `apply_outage(Outage(dependencies, error=…))` | Nothing: every method of a bounded context, or of one dependency, raises until `remove_monkey_patches()`; an outage nothing met fails the test |
| `get_dependency_calls(method)`, `count_dependency_calls(method)` | The calls the use cases made, with arguments, answer or error |
| `wait_until_paused(name)`, `resume_call(name)` | The two ends of a `PauseCall` |

An `Execution` has its `dataset` — empty for what the test did, a name for what created its data —, `command`, `response`, `error`, `context`, `sql_statements`, `log_entries`,
`dependency_calls`, `cache_operations`, `status` and times.

### `MonkeyPatch`

`method`, one of `behavior` and `replacement`, `maximum_calls`, and `must_be_used` — `True` unless given.

| Behavior | What the method does |
|---|---|
| `ReturnResponse(response)` | Answers it, as the declared type |
| `RaiseError(error, message)` | Raises an `ErrorKind` — `TIMEOUT`, `CONNECTION_ERROR`, `UNEXPECTED_ERROR` — or an error of the dependency's module, by name |
| `DelayResponse(seconds)` | Waits, then runs |
| `CallOriginal()`, `LogCall(level)` | Runs; `LogCall` logs arguments, answer and duration |
| `PauseCall(pause_name, maximum_seconds)` | Stops until the test resumes it |
| `SequentialBehaviors(behaviors)` | One for each call; the last one stays |
| `PythonExpression(source)` | What a lambda computes from its arguments, plain values, `raise_error`, `write_log` and `call_original`; it is read node by node, never executed |
| `PythonFunction(source)` | What a whole function, `def replacement(…)`, answers |
| `replacement=function` | What a function of the test's own process answers |

### Errors

| Error | When |
|---|---|
| `InvalidConfiguration` | The declaration contradicts itself or the process |
| `InvalidMonkeyPatch` | The patch could not work; raised when it is applied |
| `MonkeyPatchResponseMismatch` | A computed answer is not of the declared type |
| `EnvironmentInUse` | Another test is open where the data is cleaned |
| `ExistingDataIsPreserved` | A cleaning was asked for where data is preserved |
| `TestRunNotOpen`, `TestRunFailed` | There is no test run; the run ended with a problem |
| `ExecutionNotFound`, `PauseExpired` | What was waited for did not come |
| `StoredDataChanged` | Something was stored where nothing had to; the text names the tables and files |

## Extend it

| To add | Do |
|---|---|
| A question no use case answers | A class in `additional_dependencies` |
| Another language | A module in `adapters/generated_clients/` that reads the same contract |

## What it does not do

- It patches registered dependencies. A function a module imports by itself is not one.
- Where data is cleaned, one test runs at a time. Parallel suites need an environment each.
- What a test creates on staging stays there.
- A `replacement=` function runs in the test's process only; a behavior runs in every one.
- Each call to a wrapped dependency during a test run reads the storage, so its times are not those of
  production: it is no load test.
- It holds no mobile client. A mobile suite uses the Python or JavaScript one beside its own driver.

Implementation: [`sincpro_framework/test_environment`](../../sincpro_framework/test_environment) ·
Tests: [`tests/test_environment`](../../tests/test_environment) · See also
[verify a composed service](operate.md).
