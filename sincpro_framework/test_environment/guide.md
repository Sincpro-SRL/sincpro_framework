# Test environment: Plan, Do, Check, Act

A test environment gives a test the real application — its database, its queue, its bank — and one place to
prepare it, watch it and change what a dependency answers. A test follows four steps:

| Step | What happens | With |
|---|---|---|
| **Plan** | The environment is ready, the data exists, the bank answers what the test needs | `check_readiness`, `data.populate`, `proxy.apply_monkey_patch` |
| **Do** | The application is used as its users do: a Command, HTTP, a browser, a mobile app | your application |
| **Check** | What ran, who ran it, what it asked of each dependency, what it left | `proxy.executions`, `proxy.get_dependency_calls`, `proxy.context` |
| **Act** | Patches removed, business rules verified, report made, data cleaned — even when the test failed | done by itself |

## Declare it once

```python
# tests/test_environment.py
class PendingPaymentData(DataTransferObject):
    payment_id: str


class PendingPaymentDataset(Dataset[PendingPaymentData]):
    """A payment that waits to be charged."""

    amount: int = 150

    def create(self) -> PendingPaymentData:
        created = payments(CommandCreatePayment(amount=self.amount), ResponsePayment)
        return PendingPaymentData(payment_id=created.payment_id)


configuration = TestEnvironmentConfiguration(
    target=EnvironmentTarget.LOCAL,
    data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
    bounded_contexts=[payments, notifications],
    databases=[TestDatabase(database, migrations)],
    datasets=[PendingPaymentDataset],
    business_rules=[receipts_have_no_gaps],
)
```

The process must be told it is a test target: `SINCPRO_TEST_TARGET=local`, `ci`, `qa` or `staging`,
the same the configuration says. Production is never one.

```python
# tests/conftest.py
pytest_plugins = ("sincpro_framework.test_environment.plugin",)


@pytest.fixture(scope="session")
def test_environment() -> TestEnvironment:
    return TestEnvironment(configuration)
```

## A test in Python

```python
def test_a_payment_the_bank_does_not_answer_stays_pending(environment: TestEnvironment):
    # Plan
    payment = environment.data.populate(PendingPaymentDataset(amount=150))
    gateway = environment.get_dependency(PaymentGateway)
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT))
    )

    # Do
    with pytest.raises(TimeoutError):
        payments(CommandChargePayment(payment_id=payment.payment_id))

    # Check
    executions = environment.proxy.executions
    assert executions.payments.count_executions(CommandChargePayment) == 1
    assert executions.notifications.get_executions() == []
    assert environment.proxy.count_dependency_calls(gateway.charge_payment) == 1
```

## What the proxy shows

`environment.proxy` is one facade over the application:

| Attribute | What it is |
|---|---|
| `dependencies.<name>` | Everything registered with `add_dependency`, with its own methods. A name two contexts use is prefixed: `payments_repository` |
| `executions.<bounded_context>` | `count_executions`, `was_executed`, `get_last_execution`, `get_executions`, `get_execution_order`, `wait_until_completed` |
| `executions` | The same, over every bounded context: the order across all of them |
| `context` | `get_last_context()`, `get_value("tenant_id")` |
| `cache`, `sessions`, `drafts` | `get_values()`, `clear()` |
| `domain_events` | `get_events("payments.paid")`, `count_events(...)` |

An `Execution` has its `command`, `response`, `error`, `context`, `sql_statements`, `log_entries`,
`dependency_calls`, `cache_operations` and times. `wait_until_completed` is for what runs in a queue
or in another service.

What no context registers — a connection, a query of the tests' own — is declared in
`additional_dependencies={"payment_queries": PaymentQueries(repository)}` and read the same way. A
dependency that cannot be wrapped is left out with `excluded_dependencies`.

## What a patch does

| Behavior | What the method does |
|---|---|
| `ReturnResponse(response)` | Answers it, as the type the method declares |
| `RaiseError(ErrorKind.TIMEOUT)` | Raises it: `TIMEOUT`, `CONNECTION_ERROR`, `UNEXPECTED_ERROR`, or the name of an error of the dependency's own module — `RaiseError("InsufficientFunds")` |
| `DelayResponse(seconds)` | Waits, then runs |
| `LogCall()` | Runs, and logs its arguments, response and duration |
| `PauseCall("charging")` | Stops until `proxy.resume_call("charging")`; `proxy.wait_until_paused` says when it got there |
| `SequentialBehaviors([...])` | One for each call; the last one stays. `CallOriginal()` runs the method |
| `PythonExpression("lambda request: …")` | Answers what a lambda answers. It is read, never executed: it reaches its arguments, plain values, `raise_error`, `write_log` and `call_original` |
| `PythonFunction("def replacement(request): …")` | A whole function. Only with `allows_python_functions=True`, on `local` or `ci` |
| `MonkeyPatch(method=…, replacement=function)` | Any function of the test's own process, with no limits |

A response of another type is refused when the patch is applied, naming the field. `maximum_calls`
bounds how many calls it stands for. A patch nobody used fails the test, unless it says
`must_be_used=False`. An error that takes more than a message is built by a function in
`dependency_errors`.

## A test in another process or language

```python
# payments/entrypoints/test_environment.py — production never imports it
server = TestEnvironmentServer(environment, "payments")

if __name__ == "__main__":
    server.serve(app)
```

```bash
python -m sincpro_framework.test_environment describe payments.entrypoints.test_environment:server
python -m sincpro_framework.test_environment generate-client payments.entrypoints.test_environment:server \
    --language python --output tests/clients           # payments_test_environment.py
python -m sincpro_framework.test_environment generate-client payments.entrypoints.test_environment:server \
    --language typescript --output e2e/clients          # payments_test_environment.js and .d.ts
```

`--language javascript` writes the same two files: JavaScript runs the module, TypeScript reads its
types. Add `--check` in CI: it fails when the client is not what the application publishes today.
Generation stops, naming them, when methods of the project do not say their types; what no JSON can
carry is kept as a name to patch and to count, and `describe` says why.

```typescript
const environment = new PaymentsTestEnvironment({ address: "http://127.0.0.1:9900" });

test("a payment the bank refuses is rejected", async ({ page }) => {
  await environment.runTest("a refused payment", async () => {
    const payment = await environment.data.populate(new PendingPaymentDataset({ amount: 150 }));
    await environment.proxy.applyMonkeyPatch({
      method: environment.proxy.dependencies.paymentGateway.chargePayment,
      behavior: new ReturnResponse({ is_approved: false }),
      maximumCalls: 1,
    });

    await page.setExtraHTTPHeaders(environment.requestHeaders);
    await page.goto(`/payments/${payment.payment_id}`);
    await page.getByRole("button", { name: "Charge" }).click();

    await expect(page.getByText("Rejected")).toBeVisible();
    expect(await environment.proxy.executions.payments.countExecutions("CommandChargePayment")).toBe(1);
  });
});
```

The Python client reads as the environment in the process does. A request is part of the test when it
sends `test_run.request_headers` (`environment.requestHeaders`): without them it is nobody's, and
neither recorded nor patched.

A test over several services opens the same run in each:
`with payments.test_run() as run, store.test_run(test_run_id=run.test_run_id):`.

## Several replicas, workers and queues

The identity of a test travels as the correlation of its executions, over HTTP, in a queue and in an
event. Give every process the Redis they share, and a patch applied through one holds in all:

```python
TestEnvironmentConfiguration(…, storage=RedisKeyValue.from_url(redis_url))
```

A worker that declares only some of the contexts gives the `name` its service has.

## Staging, which is never restarted

```python
TestEnvironmentConfiguration(
    target=EnvironmentTarget.STAGING,
    data_policy=DataPolicy.PRESERVE_EXISTING_DATA,
    …
)
```

- Nothing is emptied nor migrated: `data.clean()` is refused, and what a test created stays.
- Several tests run at once. Each patch reaches its own test and nobody else who uses staging.
- A business rule already broken when the test began is not the test's.
- The identity of a test run is what gives it its patches: treat it as a secret of the test too.
- `SINCPRO_TEST_TOKEN` is required. Whoever has it can call the published methods, so keep it as a
  secret, and `excluded_dependencies` for what a test must not touch.

## What it costs

Production imports nothing of this package: no wrapper, no recording, no memory. Where tests run, only the
executions of an open test run are kept, `maximum_executions` of them, and everything is forgotten
when the run ends — or after `test_run_duration` when nobody ended it. Its report alone can be asked
for again during five minutes, in case the answer was lost on its way.

`pytest --test-evidence=evidence` writes the report of each failed test: executions, SQL, logs,
patches and who applied them.
