# Testing with sincpro_framework

A test here runs the real use cases on the real database, starts from empty, and is told what every
component did. Pick by what runs:

| What you test | Fixture | Where it runs |
|---|---|---|
| One service, its use cases | `testing` | in the test's process |
| Several services together | `system` | each service in a process of its own |
| A web with its services | Playwright, in TypeScript | the same, and a browser |

Every one refuses to run until `SINCPRO_TEST_TARGET` says where: `local`, `ci`, `qa` or `staging`.
Production is never one. Tests **empty the databases they are given**: give them their own.

---

## 1. One service

```python
# tests/environment.py — what the tests run on, declared once
from sincpro_framework.testing import Seeds, TestDatabase, TestEnvironment, TestExposure

seeds = Seeds()


@seeds.seed
def an_order_waiting(quantity: int = 2) -> ResponsePlaceOrder:
    """Data is made by the use cases that make it in production, never by inserts."""
    return shop(CommandPlaceOrder(product="mug", quantity=quantity), ResponsePlaceOrder)


def no_stock_is_negative() -> list[str]:
    """A rule that always holds: answers what breaks it. Checked after every test."""
    ...


exposure = TestExposure(shop)
exposure.watch("payment_gateway", failures=[GatewayClosed])  # its calls recorded, and simulable
exposure.watch("files", hide=["content"])  # values a flow does not show: secrets, bytes

environment = TestEnvironment(
    databases=[TestDatabase(database, migrations)],  # or its tables' MetaData, one or a list
    seeds=seeds,
    invariants=[no_stock_is_negative],
    exposures=[exposure],
    files=[storage],  # an object storage on disk or in memory, emptied too
)
```

```python
# tests/conftest.py
import os

import pytest

os.environ.setdefault("SINCPRO_TEST_TARGET", "local")  # before the project is imported
os.environ["SHOP_DATABASE"] = "sqlite:///…"            # a database of the tests' own

pytest_plugins = ("sincpro_framework.testing.plugin",)


@pytest.fixture(scope="session")
def test_environment():
    from tests.environment import environment

    return environment
```

```python
# tests/test_approving_an_order.py
@pytest.mark.seed("an_order_waiting")
def test_an_approved_order_is_charged_once(testing):
    order = testing.created["order_id"]  # what the seed answered, field by field

    with security.as_identity(MANAGER):
        shop(CommandApproveOrder(order_id=order))

    approving = testing.flow.only(CommandApproveOrder)
    assert approving.actor == "manager"
    assert approving.calls == [FlowCall("payment_gateway", "charge", {"amount": 100})]
    assert [event.name for event in testing.stored_events()] == ["shop.order.v1.approved"]
```

**Do not know what to assert yet?** `print(testing.flow)` and run with `-s`: it draws every use case
that ran, who acted, what it called and how it ended.

| To prove | Write |
|---|---|
| Somebody has no permission | `assert [(step.use_case, step.actor) for step in testing.flow.denied] == [("shop.CommandApproveOrder", "ana")]` — the use case too: one it calls may be what refused |
| What one action did, without the seeds and the reads around it | `with testing.recording() as approving: …` then `approving.use_cases` |
| A dependency fails, then recovers | `testing.simulate(shop, "payment_gateway", "charge", Simulation(failure=GatewayClosed("…"), times=1))` |
| Everything is written, or nothing | `with testing.nothing_changes(), testing.refusing_writes("stock"), pytest.raises(OperationalError): …` — every table and file as before. Refuse a table written LAST, or there was nothing to undo |
| What an action changed, without its reads | `assert approving.writes == ["shop.CommandApproveOrder"]` |
| What is stored | `testing.rows("orders")`, `testing.files()`, `testing.stored_events()` |
| Another bounded context fails | watch its bus as the dependency it is, and simulate `"call"`: `testing.simulate(shop, "accounts", "call", Simulation(failure=…))` |
| Nothing else changed since last time | `assert testing.flow.for_snapshot() == snapshot` |
| A rule is broken on purpose | `@pytest.mark.without_invariants("no_stock_is_negative")` |

A step also has `execution_id`, `causation_id` (its caller's), `command`, `response`, `failure`,
`failure_kind`, `context`, `statements` (its SQL), `cache`, `idempotency` and `logs`.

**The project already has a conftest.** Its fixture that empties the database can stay, but `testing`
empties it too, before that fixture ends: a check it makes afterwards passes on nothing. Move that
check to `invariants=`.

**SQLite is not the engine of production**: it checks no foreign key and keeps no time zone. A test
that depends on either runs on a Postgres of its own; the environment is the same.

---

## 2. Several services

Each service gets a testing entrypoint: the application production builds and, on a port of its own,
a `TestingProxy` — the door only tests use. Production never imports this file.

```python
# tests/services/shipping.py
app, shipping, database = shipping_production_app()

exposure = TestExposure(shipping)
exposure.watch("courier", failures=[CourierClosed])  # its calls recorded, and simulable
exposure.records([Shipment])  # readable, one or all

environment = TestEnvironment(
    databases=[TestDatabase(database, migrations)],  # or its tables' MetaData, one or a list
    seeds=seeds,
    exposures=[exposure],
)
proxy = TestingProxy(environment, "shipping")

if __name__ == "__main__":
    proxy.serve(app)  # both, each on the port the test run gives it
    # a worker, a gRPC server: proxy.start(), then run it as always
```

```python
# tests/system.py — how each process is started, declared once
processes = {  # each by the name its TestingProxy has
    "shipping": ServiceProcess(
        "tests.services.shipping",  # python -m …
        {"SHIPPING_DATABASE": "{database}"},
        database="sqlite:///{folder}/shipping.sqlite3",
    ),
    "shop": ServiceProcess(
        "tests.services.shop",
        {
            "SHOP_DATABASE": "{database}",
            "SHIPPING_ADDRESS": "{shipping}",  # where the process named shipping answers
        },
        database="sqlite:///{folder}/shop.sqlite3",
    ),
}
```

```python
# tests/conftest.py
os.environ.setdefault("SINCPRO_TEST_TARGET", "local")

pytest_plugins = ("sincpro_framework.testing.plugin",)


@pytest.fixture(scope="session")
def test_system():
    with TestSystem.start(processes, invariants=[every_shipment_has_its_order]) as system:
        yield system


def every_shipment_has_its_order(system) -> set[str]:
    """A rule across services: answers what breaks it. Checked after every test."""
    orders = {row["id"] for row in system.rows("shop", "orders")}
    return {row["order_id"] for row in system.rows("shipping", "shipment")} - orders
```

Free ports, waiting, the log of a process that does not start, and ending them all are done. A test
acts through the application, as its users do; `system` prepares and checks, and is reset before each
test:

```python
def test_a_paid_order_is_shipped(system):
    system.http("shop").post("/orders", json={"product": "mug"}).raise_for_status()

    flow = system.flow()  # everything this test's calls caused, in every service
    assert flow.outline == ["shop.CommandPlaceOrder", "  shipping.CommandShip"]  # who called whom
    assert flow.only("CommandShip").calls == [FlowCall("courier", "collect", {"weight": 2})]
    assert [row["product"] for row in system.rows("shop", "orders")] == ["mug"]
    assert [event.name for event in system.stored_events()] == ["shipping.shipment.v1.sent"]


@pytest.mark.seed("shop.a_customer")  # <service>.<seed>; what it created, in system.created
def test_what_is_left_when_the_courier_fails(system):
    system.services["shipping"].call("simulate.courier_collect", failure="CourierClosed", times=1)

    answer = system.http("shop").post("/orders", json={"product": "mug"})

    assert answer.status_code >= 500
    assert system.flow().only("CommandShip").calls[0].simulated
    assert system.rows("shop", "orders") == []
    assert system.rows("shipping", "shipment") == []
    # Read EVERY service: one may have committed before the other failed. If it did, that is a
    # defect to report, or a rule to state — not a line to leave out of the test.
```

`system.services[name].call(…)` runs what that service's seeds and exposure declare: `seeds.<name>`,
`simulate.<dependency>_<method>` (`failure`, `message`, `answer`, `times`, `delay_seconds`,
`call_through`), `records.<entity>` (`id`), `records.every_<entity>`, `probes.<name>`. A wrong name is answered with the ones
there are. Bytes travel as base64 text.

- Something that ends later — a queue, a cron: `system.services["shipping"].wait_for("CommandShip", system.correlation_id)`. Never `sleep`.
- What a process wrote: `system.log("shipping")`.
- The same tests on services already running, in QA: `TestSystem.from_environment()` instead of
  `start`, with `SINCPRO_TEST_ADDRESS__SHOP`, `SINCPRO_TEST_SERVICE__SHOP` (its proxy) and
  `SINCPRO_TEST_DATABASE__SHOP`.
- A typed client instead of `call`, for a suite that lives long:
  `python -m sincpro_framework.testing client tests.services.shipping:proxy tests/clients`, then
  `system.services["shipping"].client(ShippingTestingClient)`. The module is imported, so the
  variables it reads must be set; no database is touched.

---

## 3. A web with its services

Declare the web beside its services, in the same `tests/system.py`:

```python
    "web": ServiceProcess(
        ["npm", "run", "start", "--", "--port", "{port}"],
        {"API_ADDRESS": "{shop}"},
        folder="../frontend",
    ),
```

One command starts everything on free ports, runs the browser tests, and ends it all:

```bash
SINCPRO_TEST_TARGET=local python -m sincpro_framework.testing run tests.system:processes -- \
    npm --prefix ../frontend run test:e2e          # "test:e2e": "playwright test"
```

The command finds each application at `SINCPRO_TEST_ADDRESS__<NAME>` and each testing proxy at
`SINCPRO_TEST_SERVICE__<NAME>`.

```ts
// playwright.config.ts
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  workers: 1, // every test empties the same services
  use: { baseURL: process.env["SINCPRO_TEST_ADDRESS__WEB"], trace: "retain-on-failure" },
});
```

```ts
// e2e/system.ts — copy it as it is: nothing in it is of one project
import { randomUUID } from "node:crypto";
import { type BrowserContext, type Page, test as base, expect } from "@playwright/test";

const SERVICES = Object.keys(process.env)
  .filter((name) => name.startsWith("SINCPRO_TEST_SERVICE__"))
  .map((name) => name.replace("SINCPRO_TEST_SERVICE__", "").toLowerCase());

/** What a service lets its tests do, by name: `call("shop", "seeds.a_mug", { price: 10 })`. */
export async function call(service: string, operation: string, given: object = {}): Promise<any> {
  const proxy = process.env[`SINCPRO_TEST_SERVICE__${service.toUpperCase()}`];
  const response = await fetch(`${proxy}/${service}_testing/${operation.replace(".", "/")}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-sincpro-test-run": process.env["SINCPRO_TEST_RUN"] ?? "",
      "x-sincpro-test-token": process.env["SINCPRO_TEST_TOKEN"] ?? "", // qa and staging ask for it
    },
    body: JSON.stringify(given),
  });
  const answer = await response.text();
  if (!response.ok) throw new Error(`${service}.${operation}: ${answer}`);
  return answer === "" ? null : JSON.parse(answer);
}

const WRITING = /^(\s|--.*\n|\/\*[^]*?\*\/)*(with\b[^]*?[()]\s*)?(insert|update|delete|merge)\b/i;

/** One person at a browser of their own: what they see, and what they made each service do. */
export class Person {
  constructor(
    readonly page: Page,
    readonly correlationId: string,
  ) {}

  /** Every use case this browser ran in `service`, in order: its steps, whole. */
  async steps(service: string): Promise<any[]> {
    return (await call(service, "flow", { correlation_id: this.correlationId })).steps;
  }

  /** Those that wrote, by name — what the person changed, without the reads of the screens. */
  async writes(service: string): Promise<string[]> {
    return (await this.steps(service))
      .filter((step) => step.statements.some((one: any) => WRITING.test(one.sql) && !one.failure))
      .map((step) => step.use_case);
  }
}

export const test = base.extend<{ fromZero: void; person: () => Promise<Person> }>({
  /** Every service empty before the test, and its invariants held after it. */
  fromZero: [
    async ({}, use) => {
      for (const service of SERVICES) await call(service, "reset");
      await use();
      for (const service of SERVICES) expect(await call(service, "broken_invariants")).toEqual({});
    },
    { auto: true },
  ],

  /** Opens a person's browser. When the test fails, its report shows what each of them saw. */
  person: async ({ browser }, use, testInfo) => {
    const opened: BrowserContext[] = [];
    await use(async () => {
      const correlationId = randomUUID();
      const context = await browser.newContext({
        extraHTTPHeaders: { "x-correlation-id": correlationId },
      });
      opened.push(context);
      return new Person(await context.newPage(), correlationId);
    });
    for (const [index, context] of opened.entries()) {
      const [page] = context.pages();
      if (page && testInfo.status !== testInfo.expectedStatus) {
        const seen = { body: await page.screenshot(), contentType: "image/png" };
        await testInfo.attach(`person ${index + 1} at ${page.url()}`, seen);
      }
      await context.close();
    }
  },
});

export { expect };
```

```ts
// e2e/approving_an_order.spec.ts
import { call, expect, test } from "./system";

test("an order placed on the page is approved and shipped", async ({ person }) => {
  const mug = await call("shop", "seeds.a_mug"); // what the seed answered, as JSON
  const [ana, manager] = [await person(), await person()]; // each a browser of their own

  await ana.page.goto(`/products/${mug.product_id}`);
  await ana.page.getByRole("button", { name: "Buy", exact: true }).click();
  await expect(ana.page.getByText("Waiting for approval")).toBeVisible();

  await signIn(manager.page, "manager");
  await manager.page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(manager.page.getByText("Approved")).toBeVisible(); // what the person sees

  expect(await manager.writes("shop")).toEqual(["shop.CommandApproveOrder"]); // what they did
  const [order] = await call("shop", "records.every_order"); // what is left
  expect(order).toMatchObject({ product: "mug", status: "approved" });
});
```

Assert all three. The screen says what the person saw; `writes` catches what no screen shows — a
command sent twice, one nobody meant to run —; the record, what was really stored. Make a dependency
fail with `call("shipping", "simulate.courier_collect", { failure: "CourierClosed" })` before the
click.

- **Run the built web**, not its development server: that one compiles on the first visit and may
  reload the page under the test.
- **A web that writes down its API's address when it is built** — `rewrites()` in Next.js, a
  `NEXT_PUBLIC_…` variable — calls that address wherever its services run. Give the service that port,
  `ServiceProcess(…, port=8100)`, and build the web with `http://127.0.0.1:8100`.
- **A page the web renders on its server** does not carry the browser's `x-correlation-id` unless the
  web passes it on: `steps` holds what the browser itself called. One the web keeps (`revalidate`)
  may show the data of an earlier test.
- **Next.js built as `standalone`** runs with `["node", "server.js"]` and `{"PORT": "{port}"}`,
  once `.next/static` and `public` are copied beside it. The `HOSTNAME` it listens on is already
  `127.0.0.1`, in a container too.
- **`exact: true`** in a role's name: without it, "Buy" is also "Buy again".
- **A field by its role**, `getByRole("textbox", { name: "Full name" })`: `getByLabel` also finds the
  buttons that name it, as one that copies it. A state by `getByRole("status")`: its text may be
  there twice, once for a screen reader.
- **Dates**: SQLite keeps no time zone. A flow that shows or compares moments runs on the engine of
  production.
- **Migrations** written for Postgres may not run on SQLite: give `TestDatabase` the tables'
  `MetaData`, or a Postgres of the tests' own.
- **Types** for what `call` answers: `python -m sincpro_framework.testing export-contract <module>:proxy
  contracts`, then `npx sincpro-client generate contracts/<service>_testing.contract.json --out …`.
