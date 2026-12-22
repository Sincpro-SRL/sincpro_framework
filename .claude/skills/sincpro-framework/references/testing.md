# Testing — through the bus, with doubled adapters

A test earns its place when its failure would be an incident: a duplicate created, a partial write
from an ApplicationService, an adapter error that becomes a generic 500, a Feature that cannot see
its dependency. A test that only proves Pydantic accepted a field or that `@bus.feature` registered
is noise.

## Exercise the use case the way production does

```python
# ✅ the same path every entrypoint uses: span, error report, context, interceptors, auth
result = billing(CommandIssueInvoice(customer_id="c-1", amount=100), ResponseIssueInvoice)

# ❌ skips the bus and has no injected dependencies
IssueInvoice().execute(CommandIssueInvoice(...))
```

## Prove a real flow: `sincpro_framework.test_environment`

New tests of a real flow — in the process, in a browser, over several services, on staging — use the
test environment: `python -m sincpro_framework.test_environment guide`.

```python
def test_a_payment_is_charged_once(environment):
    payment = environment.data.populate(PendingPaymentDataset(amount=150))       # Plan
    payments(CommandChargePayment(payment_id=payment.payment_id))                # Do
    executions = environment.proxy.executions.payments                           # Check
    assert executions.count_executions(CommandChargePayment) == 1
```

`Seeds`, `flow`, `TestExposure` and `TestingProxy`, further down, are its deprecated predecessors.

## Double an adapter for one test

`override_dependencies` swaps a registered dependency on every handler of the bus for the length of
the block, and refuses a name that was never registered (a typo would otherwise leave the real
adapter in place):

```python
from sincpro_framework.runtime.testing import override_dependencies


def test_issue_invoice_rejects_unknown_customer():
    with override_dependencies(billing, customer_lookup=FakeCustomerLookup(known=[])):
        with pytest.raises(CustomerNotFound):
            billing(CommandIssueInvoice(customer_id="c-404", amount=100), ResponseIssueInvoice)
```

Replace I/O at the adapter, never by subclassing the Feature.

## Checks every project keeps in its suite

```python
from sincpro_framework.runtime.testing import import_cycles, layer_violations, unregistered_dependencies


def test_wiring_is_whole():
    assert unregistered_dependencies(billing) == {}    # every DependencyContextType name registered


def test_layers():
    assert layer_violations("my_service") == []         # rules in context-boundaries.md


def test_no_import_cycles():
    assert import_cycles("my_service") == []
```

`layer_violations` reads the source without importing it. A project that does not follow one of its
rules passes that rule's name in `ignore=`.

## Real flows — data from zero, the real database, what every component did

A flow (sign up → confirm → sign in; pay → approve) is tested on the project's real database,
with data set up through its own use cases, and asserted on what each use case did. Spec:
`docs/application_components/test-environment.md`. Every file to write — one service, several, a web
with its services — comes with the installed package; read it first:

```sh
python -m sincpro_framework.testing guide
```

```python
# tests/environment.py — once
seeds = Seeds()

@seeds.seed
def three_members_with_dues() -> dict[str, Any]:       # through the use cases, never inserts
    maria = members(CommandRegisterMember(name="María"))
    return {"maria": maria.id}

environment = TestEnvironment(
    databases=[TestDatabase(database, migrations)],     # or the tables' MetaData
    seeds=seeds,
    invariants=[every_member_covers_their_dues],        # answers what breaks the rule
)

# tests/conftest.py
pytest_plugins = ("sincpro_framework.testing.plugin",)

@pytest.fixture(scope="session")
def test_environment():
    return environment

# a test — the buses called as production calls them
@pytest.mark.seed("three_members_with_dues")
def test_a_member_pays(testing, snapshot):
    with security.as_identity(MARIA):
        payments(CommandPayMonthlyDues(member_id=testing.created["maria"], months=["2026-09"]))
    assert testing.flow.denied == []
    assert testing.flow.for_snapshot() == snapshot      # regression (syrupy)
```

- `SINCPRO_TEST_TARGET` (`local`, `ci`, `qa`, `staging`) must be set: whatever
  empties and the proxy refuse without it, and no value names production. On `qa` and `staging`
  the proxy also needs `SINCPRO_TEST_TOKEN`, sent as `x-sincpro-test-token`
  (`RemoteTestEnvironment(url, token=…)`; `TestSystem.from_environment()` reads it).
- `for_snapshot()` masks ids, moments, clock versions and tokens. Name what else is new on every
  run: `for_snapshot(leaving_out=["temporary_code"])`; for a server's flow, `"statements"` too.
- Every test starts from an empty database (`Isolation.EMPTY_TABLES`, or `Isolation.ROLLBACK`
  when everything runs on one connection in the test's process) and empty stores of every bus, every
  `Cache` and in-memory store of the process (a shared Redis no bus stands on:
  `TestEnvironment(stores=[…])`);
  invariants are checked after it — `@pytest.mark.without_invariants("name")` for a test that
  breaks one on purpose.
- `testing.flow` / `FlowRecord`: each `FlowStep` carries the use case, its caller
  (`causation_id`), its context as it ended (who acted), command, response, `outcome`,
  `failure_kind`, `denied`, `cache` / `idempotency` outcomes as `(namespace, outcome)`, the SQL
  it ran (`statements`) and what it logged (`logs`). `flow.of(Command)`, `flow.denied`,
  `flow.failed`, `testing.flow_of(correlation_id)`.
- Every component is readable in a test: `bus.deps.repository` (the instance features get),
  `TestStore(bus.store(StoreSection.DRAFTS)).contents()` — same keys on every engine, filter by
  `ContextKey.ENTITY_DRAFT_CONTEXT` / `ContextKey.INTERACTION_CONTEXT`.
- Layout: `tests/e2e_backend/{environment.py, conftest.py, <context>/conftest.py,
  <context>/test_*.py, workflows/test_*.py}`; fixtures build on seeds, workflows build on
  their own steps.
- What a bounded context lets its tests touch: `TestExposure(bus)` with
  `watch("gateway", hide=["password"], failures=[GatewayClosed])` (calls on `step.calls`, and
  simulable), `records([Account])`, `stores(StoreSection.CACHE)`, `@exposure.probe`;
  `TestEnvironment(exposures=[…])`. Never add testing methods to the bus or the service's API.
- A dependency that fails or answers something else, until the test ends:
  `testing.simulate(payments, "gateway", "charge", Simulation(failure=TimeoutError(), times=2))`;
  also `answer=`, `delay=`, `call_through=True`.
- A test in another process (Playwright, QA, a worker or gRPC service, any language):
  `TestingProxy(environment, "payments", port=9900).start()` in the service's testing entrypoint,
  never imported by production. A thread and port of its own in the same process, JSON over HTTP
  whatever the application speaks. Typed clients are generated from its contract:
  `python -m sincpro_framework.testing export-contract module:proxy contracts`, then
  `python -m sincpro_framework.service_client …` or `sincpro-client generate …`. Then
  `client.seeds.<name>(…)`, `client.records.<entity>(id=…, relations=[…])`, `client.probes`,
  `client.stores`, `client.simulate.<dependency>_<method>(failure=…)`, `client.flow(…)`,
  `client.wait_for(…)`. The test acts on the application itself, sending `x-correlation-id`.
- Seeds take arguments with defaults and answer a DTO, so those clients know its fields.
- N services started by the tests: `TestSystem.start({name: ServiceProcess(...)})` behind the project's
  `test_system` fixture; tests take `system`: `system.http(name)`, `system.flow().outline`,
  `system.rows(name, table)`, `system.services[name].call("simulate.…")`. The same processes run a
  Playwright suite: `python -m sincpro_framework.testing run tests.system:processes -- <command>`.
- All or nothing: `with database.refusing_writes("stock"): …` on the `TestDatabase`. Files between
  tests: `TestEnvironment(files=[storage])`.
- `print(testing.flow)` draws what ran; `flow.only(Command).actor`, `testing.stored_events()`.
- N services already running: `TestSystem.from_environment()` reads `SINCPRO_TEST_SERVICE__<NAME>`,
  `SINCPRO_TEST_DATABASE__<NAME>`, `SINCPRO_TEST_STORE__<NAME>`; `system.hold("nightly")`,
  `system.reset()`, `system.services[name].client(PaymentsTestingClient)`,
  `system.services[name].wait_for(use_case, correlation_id)` (never `sleep`), `system.flow(correlation_id)` across services, `system.stored_events(correlation_id)`,
  `system.stores[name].contents()`. `BrokerListener(broker, channels)` before
  `FastStreamQueue(broker).start()`; `wait_for(name, correlation_id, timeout)` returns on arrival.
- No Gherkin layer and no wrapper around the buses.

## What to protect

1. The business rule the Feature exists to enforce (same input twice returns the existing record;
   an invalid value is refused before the external call).
2. ApplicationService atomicity: a failure before the first write leaves no partial state. Call the
   ApplicationService's Command, not the children.
3. Adapter error mapping: a provider's 4xx/5xx becomes the project's `DomainError` with the
   provider's message, not a traceback.
4. Dependency wiring (`unregistered_dependencies`).

## What not to test

- That a decorator registered the Command, or framework behaviour in general.
- Trivial getters, `model_dump()`, private helper call order.
- Transport (routes, tool lists) unless the change is the transport — then snapshot
  `gateway.manifest()` (`sincpro-framework-entrypoints`).

## Other doubles in `sincpro_framework.runtime.testing`

`RecordingQueue` (events published, `sincpro-framework-domain-events`), `security.as_identity` /
`security.as_system` / `granting` / `RecordingProvider` (auth, `sincpro-framework-auth`), `ManualClock`
(crons, `sincpro-framework-operations`), and the `*Contract` suites an adapter proves itself
against (`KeyValueStoreContract`, `IdempotencyRecordsContract`, `AuthProviderContract`).

Layout: `tests/` mirroring the package closely enough to find a test
(`tests/domains/<context>/<layer>/test_*.py`). Runner: `make test`.
