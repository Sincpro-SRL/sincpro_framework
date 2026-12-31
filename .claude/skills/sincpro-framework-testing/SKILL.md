---
name: sincpro-framework-testing
description: Test the real application built with sincpro_framework — TestEnvironment, datasets, executions by bounded context, monkey patches of a dependency for one test, data policies for local/CI/staging, and generated clients for Python, TypeScript and JavaScript. Use whenever a task writes or fixes an end-to-end, integration, regression or Playwright test, needs a dependency to fail or answer something else, asks how many times a use case ran, or tests several services, a worker or staging.
---

# sincpro-framework-testing

A test drives the application that really runs — its buses, its database, its queue — and has one place
to prepare data, read what ran and change what a dependency answers. This skill stands alone; the deep
docs it names live in the framework repository, not in the package.

## Context

- **What it answers**: what happens when the bank does not answer, whether a second click charges twice,
  whether the worker ran, who acted.
- **What it is not**: a unit test of one Feature — `override_dependencies` and a fake are enough
  (`sincpro-framework`, `references/testing.md`) — nor a load test.
- **Every test follows Plan, Do, Check, Act.** Act is done by the environment, even when the test fails:
  patches removed, business rules verified, data cleaned.
- **Production has none of it.** Only a testing entrypoint and `tests/` import
  `sincpro_framework.test_environment`.

## Abstractions

All from `sincpro_framework.test_environment`.

| Term | What it is |
|---|---|
| `TestEnvironmentConfiguration` | The declaration: `target`, `data_policy`, `bounded_contexts`, `databases`, `datasets`, `business_rules`, `storage`, `additional_dependencies`, `excluded_dependencies`, `allowed_hosts` |
| `EnvironmentTarget` | `LOCAL`, `CONTINUOUS_INTEGRATION`, `QUALITY_ASSURANCE`, `STAGING`; must match `SINCPRO_TEST_TARGET` |
| `DataPolicy` | `CLEAN_AFTER_EACH_TEST` — one test at a time — or `PRESERVE_EXISTING_DATA`, the only one staging takes |
| `Dataset[Result]` | Typed data a test starts from; `create` calls the application's use cases |
| `TestEnvironment` | The application in this process: `data`, `proxy`, `get_dependency`, `test_run`, `check_readiness` |
| `environment.proxy` | `dependencies.<bounded_context>.<name>`, `executions.<bounded_context>`, `context`, `cache`, `sessions`, `drafts`, `interactions`, `domain_events`, `apply_monkey_patch`, `get_dependency_calls` |
| `MonkeyPatch` | What one method does during one test, in every replica and worker |
| `TestEnvironmentServer` | The environment served to another process or language |

## Where each test goes

`python -m sincpro_framework.test_environment guide` prints the folders, every file to write and a feature
written test first. Read it before creating a suite.

| Folder | What it proves |
|---|---|
| `backend/tests/<bounded_context>/` | Its use cases: most tests go here |
| `backend/tests/flows/` | What crosses bounded contexts |
| `frontend/e2e/<bounded_context>/` | What a person can finish, in the browser: few, only what is critical |
| `frontend/e2e/clients/` | Generated; never edited |
| `tests/desktop/` | In a program for the customer's machine, the packed one and its real window: `sincpro-framework-desktop` |

## A feature, test first

1. Write the test from what must be true, run it, and read **why** it fails: the behaviour is missing — not
   a name or a fixture.
2. Write the least code that passes it.
3. Refactor with the test untouched. Never weaken a test to make it pass: say so and ask.
4. A bug starts with the test that shows it. Known and not fixed: `xfail(strict=True, reason=…)`.

## Recipe

**1. Declare it once.** `tests/declared_environment.py`:

```python
class PendingPaymentData(DataTransferObject):
    payment_id: str


class PendingPaymentDataset(Dataset[PendingPaymentData]):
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
    business_rules=[no_payment_is_negative],        # answers what breaks the rule
)
```

**2. Give it to pytest.** `tests/conftest.py`; run with `SINCPRO_TEST_TARGET=local`:

```python
pytest_plugins = ("sincpro_framework.test_environment.plugin",)


@pytest.fixture(scope="session")
def test_environment() -> TestEnvironment:
    return TestEnvironment(configuration)
```

**3. Write the test.**

```python
def test_a_payment_the_bank_does_not_answer_stays_pending(environment: TestEnvironment):
    # Plan
    payment = environment.data.populate(PendingPaymentDataset(amount=80))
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
```

`pytest --test-evidence=evidence` writes a JSON report of each failed test.

## Choose what a patch does

| Need | Use |
|---|---|
| A fixed answer, typed | `ReturnResponse(ChargeResponse(is_approved=False))` |
| A failure | `RaiseError(ErrorKind.TIMEOUT)`, or by name an error of the dependency's module |
| First one thing, then another | `SequentialBehaviors([...])`; the last one stays. `CallOriginal()` runs the method |
| Only the first call | `maximum_calls=1` |
| An answer that depends on the arguments, from any language | `PythonExpression('lambda request: {"is_approved": request.amount < 100}')` |
| Anything, in the test's own process | `replacement=function` |
| Two things at the same moment | `PauseCall("charging")`, then `proxy.wait_until_paused` and `proxy.resume_call` |
| Nothing stored by a refusal | `with environment.data.verify_unchanged(), pytest.raises(…):` |
| Everything written, or nothing | `with environment.data.verify_unchanged(), environment.data.reject_writes("stock"), pytest.raises(OperationalError):` |
| A service down | `environment.proxy.apply_outage(Outage(environment.proxy.dependencies.payments, error=ErrorKind.TIMEOUT))` |
| Another day or hour | `environment.clock.travel_to(datetime(2027, 1, 31, 23, 50, tzinfo=…))`, `environment.clock.advance(timedelta(days=2))`; needs `sincpro-framework[testing]` |
| No real call by mistake | `allowed_hosts=frozenset()` in the configuration: going to another machine fails the test |
| To see the calls | `LogCall()`, or `proxy.get_dependency_calls(gateway.charge_payment)` with no patch |

## Another process, a browser, a worker

```python
# payments/entrypoints/test_environment.py — production never imports it
server = TestEnvironmentServer(environment, "payments")

if __name__ == "__main__":
    server.serve(app)
```

```bash
python -m sincpro_framework.test_environment generate-client payments.entrypoints.test_environment:server \
    --language typescript --output ../frontend/e2e/clients      # or python, javascript; --check in CI
```

```typescript
await environment.runTest("a refused payment", async () => {
  const payment = await environment.data.populate(new PendingPaymentDataset({ amount: 150 }));
  await page.setExtraHTTPHeaders(environment.requestHeaders);   // makes the page part of the test
  ...
  await environment.proxy.executions.notifications.waitUntilCompleted("CommandNotifyMember");
});
```

- The processes and the suite, in one command:
  `python -m sincpro_framework.test_environment run tests.system:processes -- npm --prefix ../frontend run e2e`.
  In parallel, `run --systems 3`: a whole system for each worker, `{worker}` in the database's name, no
  fixed `port`. `--logs test-logs` keeps what each process wrote. In a web made with `@sincpro/web-framework`, write the tests with `browserTest` of its `/testing`.
- Several services: `TestSystem.start(processes)`, `system.open_environment(name, <its client>)`, and one
  `system.test_run()` for all of them.
- Replicas and workers share `storage=RedisKeyValue.from_url(...)`. A worker with only some of the
  contexts gives the `name` its service has, and calls `server.start()`.
- Staging: `EnvironmentTarget.STAGING`, `DataPolicy.PRESERVE_EXISTING_DATA`, `SINCPRO_TEST_TOKEN`, and
  `excluded_dependencies` for what no test may touch. A test checks only what it created.

## Mistakes an agent makes

| Mistake | Do this instead |
|---|---|
| Inserting rows for a test | A `Dataset` that calls the use cases; it runs as the system, `security.as_identity` to act as a person |
| A test-only endpoint, or a flag that makes the bank fail | A `MonkeyPatch` |
| `sleep` until the worker finishes | `executions.<bounded_context>.wait_until_completed(Command)` |
| A request without `request_headers` / `requestHeaders` | Send them: without them it is neither recorded nor patched |
| `must_be_used=False` to silence an unused patch | Fix the test: the method was never called |
| A dependency method without types | Type it: no client is generated otherwise |
| Editing a generated client | Generate it again |
| Counting every row on staging | Check the record the test created |
| Parallel tests on one cleaned environment | One environment for each parallel worker |

## References

- Framework repository: `docs/application_components/test-environment.md` (its example runs as a test)
