# Flow records — `sincpro_framework.testing`

For a project that already tests with `Seeds`, `testing.flow`, `TestExposure` or `TestingProxy`, and for
`TestSystem` and `BrokerListener`, which start and listen to services in both packages. A new suite starts
with the test environment ([SKILL.md](../SKILL.md)).

## Real flows — data from zero, the real database, what every component did

A flow (sign up → confirm → sign in; pay → approve) is tested on the project's real database,
with data set up through its own use cases, and asserted on what each use case did. Spec:
`docs/application_components/flow-records.md`. Every file to write — one service, several, a web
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
