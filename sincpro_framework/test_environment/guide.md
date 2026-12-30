# Testing an application built with sincpro_framework

A test drives the application that really runs — its use cases, its database — and has one object to
prepare data, make a dependency fail and read what happened: the **test environment**.

| What you prove | Where the test lives | It runs on |
|---|---|---|
| One use case, or several of one bounded context | `backend/tests/<bounded_context>/` | the test's process |
| A flow that crosses bounded contexts | `backend/tests/flows/` | the test's process |
| What a person sees and does | `frontend/e2e/<bounded_context>/` | the built web, the backend, a browser |
| Several services together | `backend/tests/system/` | each service in a process of its own |

Write most tests in the first two rows: they take milliseconds and say exactly what broke. Keep the
browser for what only a browser proves — that a person can finish what matters most.

Nothing runs until `SINCPRO_TEST_TARGET` says where: `local`, `ci`, `qa` or `staging`. Tests **empty the
databases they are given**: give them their own.

---

## 1. The folders

```text
backend/tests/
  environment.py            what the tests run on: databases, datasets, business rules
  conftest.py               the `environment` fixture
  entrypoint.py             the application and its test environment, served to a browser test
  system.py                 the processes a browser test needs
  payments/                 one folder for each bounded context
  flows/                    what crosses them
frontend/
  playwright.config.ts
  e2e/
    payments/*.spec.ts      the same names as the backend's
    support/                the people of the tests, how they sign in
    clients/                generated from the backend; never edited
```

The browser tests are part of the web project: its `package.json`, its TypeScript, its formatter. There
is no third project at the root.

---

## 2. Declare the environment once

```python
# backend/tests/environment.py
from sincpro_framework.test_environment import (
    DataPolicy,
    Dataset,
    EnvironmentTarget,
    TestEnvironment,
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.adapters.database import TestDatabase


class PendingPaymentData(DataTransferObject):
    payment_id: str


class PendingPaymentDataset(Dataset[PendingPaymentData]):
    """Data is made by the use cases that make it in production, never by inserts."""

    amount: int = 150

    def create(self) -> PendingPaymentData:
        created = payments(CommandCreatePayment(amount=self.amount), ResponsePayment)
        return PendingPaymentData(payment_id=created.payment_id)


def no_payment_is_negative() -> list[str]:
    """A rule that always holds: answers what breaks it. Checked after every test."""
    ...


def declare_environment() -> TestEnvironment:
    return TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[payments, notifications],
            databases=[TestDatabase(database, migrations)],
            datasets=[PendingPaymentDataset],
            business_rules=[no_payment_is_negative],
        )
    )
```

```python
# backend/tests/conftest.py
os.environ.setdefault("SINCPRO_TEST_TARGET", "local")  # before the project is imported

pytest_plugins = ("sincpro_framework.test_environment.plugin",)


@pytest.fixture(scope="session")
def test_environment() -> TestEnvironment:
    from tests.environment import declare_environment

    return declare_environment()
```

---

## 3. A feature, test first

**Red.** Write what must be true, before the code. Three parts, always in this order:

```python
# backend/tests/payments/test_charging_a_payment.py
def test_a_payment_the_bank_does_not_answer_stays_pending(environment: TestEnvironment):
    payment = environment.data.populate(PendingPaymentDataset())  # what there is
    gateway = environment.get_dependency(PaymentGateway)
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT))
    )

    with environment.data.verify_unchanged(), pytest.raises(TimeoutError):  # what is done
        payments(CommandChargePayment(payment_id=payment.payment_id))

    assert environment.proxy.executions.notifications.get_executions() == []  # what it left
```

Run it, and read **why** it fails: the use case is missing, or does the wrong thing. A test that fails for
another reason — a name, a fixture — proves nothing yet.

**Green.** Write the least code that passes it.

**Refactor.** Change the code with the test as it is. A test that must change with every refactor looks at
how the code works: make it look at the answer, at what is stored, at which use cases ran.

A bug starts the same way: first the test that shows it. One known and not fixed yet stays written, as
`@pytest.mark.xfail(strict=True, reason="…")`: the day it is fixed, the test says so.

| To prove | Write |
|---|---|
| It ran once, or never | `environment.proxy.executions.payments.count_executions(CommandChargePayment)` |
| Nothing was stored | `with environment.data.verify_unchanged(): …` |
| Everything is written, or nothing | `with environment.data.reject_writes("stock"): …` inside `verify_unchanged()` |
| A service is down | `environment.proxy.apply_outage(Outage(environment.proxy.dependencies.payments, error=ErrorKind.TIMEOUT))` |
| The second call works | `SequentialBehaviors([RaiseError(…), CallOriginal()])` |
| Two people at the same moment | `PauseCall("charging")`, `proxy.wait_until_paused`, `proxy.resume_call` |
| Something that ends later | `executions.notifications.wait_until_completed(CommandNotifyMember)` — never `sleep` |
| What happens on a date, or once time passes | `environment.clock.travel_to(moment)`, `environment.clock.advance(timedelta(days=30))` — never `sleep`, never a date near today |
| Nothing real is called | `allowed_hosts=frozenset()` in the configuration: a test that goes to another machine fails, and says which |
| Who may do it | `with security.as_identity(ana), pytest.raises(PermissionDenied): …` |

---

## 4. The browser

**The backend serves its environment** to the browser test. Production never imports this module:

```python
# backend/tests/entrypoint.py
server = TestEnvironmentServer(declare_environment(), "payments")

if __name__ == "__main__":
    server.serve(app)
```

```python
# backend/tests/system.py
processes = {
    "payments": ServiceProcess("tests.entrypoint", {"DATABASE_URL": "{database}"}, database="…"),
    "web": ServiceProcess(
        ["npm", "run", "start", "--", "--port", "{port}"],
        {"API_ADDRESS": "{payments}"},
        folder="../frontend",
    ),
}
```

**The client is generated** from it, typed — again after a dataset or a use case changes; `--check` in CI:

```bash
python -m sincpro_framework.test_environment generate-client tests.entrypoint:server \
    --language typescript --output ../frontend/e2e/clients
```

**One command** starts everything on free ports, runs Playwright and ends it all:

```bash
SINCPRO_TEST_TARGET=local python -m sincpro_framework.test_environment run tests.system:processes -- \
    npm --prefix ../frontend run e2e          # "e2e": "playwright test"
```

```ts
// frontend/playwright.config.ts
export default defineConfig({
  testDir: "./e2e",
  workers: 1, // every test empties the same backend
  reporter: [["list"], ["html", { open: "never" }]],
  use: { baseURL: process.env["SINCPRO_TEST_ADDRESS__WEB"], trace: "retain-on-failure" },
});
```

```ts
// frontend/e2e/support/test.ts
type Fixtures = { environment: PaymentsTestEnvironment };

export const test = base.extend<Fixtures>({
  environment: async ({ context, baseURL }, use, testInfo) => {
    const environment = new PaymentsTestEnvironment({
      address: process.env["SINCPRO_TEST_SERVICE__PAYMENTS"] ?? "",
    });
    await environment.startTestRun({ holder: testInfo.titlePath.join(" › ") });
    await context.route(`${baseURL}/**`, (route) =>
      route.fallback({ headers: { ...route.request().headers(), ...environment.requestHeaders } }),
    );
    await use(environment);
    const report = await environment.finishTestRun();
    await testInfo.attach("what the backend did", { body: summarizeReport(report) });
    if (testInfo.status !== testInfo.expectedStatus) return;
    expect([...report.problems, ...report.business_rule_violations]).toEqual([]);
  },
});
```

```ts
// frontend/e2e/payments/charging_a_payment.spec.ts
test("a charged payment shows its receipt", async ({ page, environment }) => {
  const payment = await environment.data.populate(new PendingPaymentDataset());

  await page.goto(`/payments/${payment.payment_id}`);
  await page.getByRole("button", { name: "Charge", exact: true }).click();
  await expect(page.getByText("Paid")).toBeVisible(); // what the person sees

  const { executions } = environment.proxy;
  expect(await executions.payments.countExecutions("CommandChargePayment")).toBe(1); // what they did
});
```

**With `@sincpro/web-framework`**, `browserTest` of `@sincpro/web-framework/testing` is `support/test.ts`
already written, and its people operate a record by the words on screen:
`await payment.runAction("Reject", { Reason: "…" })`. Its page is `docs/browser-testing.md`, there.

**In parallel.** A test empties the backend it runs on, so two at a time need two. `--systems 3` starts three
whole systems, each on its own ports, folder and database, and `SINCPRO_TEST_SYSTEMS` tells the suite where
each one is: a JSON list, in which a worker takes the one of its number (`TEST_PARALLEL_INDEX` in Playwright;
`browserTest` does it alone).

```bash
python -m sincpro_framework.test_environment run --systems 3 tests.system:processes -- …
```

- A process takes any free port and is told the others' addresses by name, `{payments}`: one with a `port` of
  its own cannot be started twice.
- `{worker}` in the name of a PostgreSQL database — `database="postgresql+psycopg://…/shop_{worker}"` — gives
  each system its own: it is created before the processes start, and dropped after them. One that was
  already there is used and not dropped.
- Files too: `{"STORAGE_FOLDER": "{folder}/storage"}`.

**When it fails**, `run --logs test-logs …` keeps what each process wrote: `test-logs/0/payments.log`, live while it runs.

- **Run the built web**, not its development server: that one compiles on the first visit.
- **A web that writes its API's address when it is built** — `rewrites()` in Next.js — calls that address
  wherever its services run: give the service that port, `ServiceProcess(…, port=8100)`. In parallel, start
  each web from a copy of its build with that address replaced.
- **Next.js built as `standalone`** runs with `["node", "server.js"]` and `{"PORT": "{port}"}`, once
  `.next/static` and `public` are copied beside it. The `HOSTNAME` it listens on is already `127.0.0.1`.
- **`exact: true`** in a role's name: without it, "Buy" is also "Buy again". A required field's name may
  carry its mark: find that one without `exact`.
- **A page the web keeps** (`revalidate`) may show the data of an earlier test.

---

## 5. Several services

Each service has its `entrypoint.py` and its generated Python client. One run covers them all:

```python
# backend/tests/system/conftest.py
@pytest.fixture(scope="session")
def system():
    with TestSystem.start(processes) as system:
        yield system


# backend/tests/system/test_shipping.py
def test_a_paid_order_is_shipped(system: TestSystem):
    shop = system.open_environment("shop", ShopTestEnvironment)
    shipping = system.open_environment("shipping", ShippingTestEnvironment)

    with system.test_run("a paid order is shipped"):
        order = shop.data.populate(PaidOrderDataset())
        system.http("shop").post(f"/orders/{order.order_id}/ship").raise_for_status()

        shipping.proxy.executions.shipping.wait_until_completed("CommandShip")
```

What `system.http` calls is part of the run. The run ends in every service, whatever happens; what a process
wrote is `system.log("shipping")`.

---

## 6. The databases

- **SQLite is not the engine of production**: it checks no foreign key and keeps no time zone. Run the same
  suite on PostgreSQL in CI.
- **Migrations** written for PostgreSQL may not run on SQLite: give `TestDatabase` the tables' `MetaData`.
- **Staging keeps its data**: `DataPolicy.PRESERVE_EXISTING_DATA`, `SINCPRO_TEST_TOKEN`, and
  `excluded_dependencies` for what no test may touch.
