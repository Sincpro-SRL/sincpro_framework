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

## Scenarios — one behaviour, every door it is published on

A requirement is a scenario: its Given/When/Then in the test's docstring, its id and suite in the
`scenario` marker, and the doors derived from the gateways that publish what it sends. The same test
then proves the rule on the bus, over REST (the path the web takes), JSON-RPC and MCP — the same
answer, the same caller, the same `Refused` problem on each:

```python
# conftest.py
pytest_plugins = ("sincpro_framework.scenarios.plugin",)

# tests/domains/payments/test_counter.py
from sincpro_framework.scenarios import Door, Refused, doors

COLLECTING = doors([payments], [api, mcp], sends=[CommandCollect])   # bus · rest · mcp


@pytest.mark.scenario("COB-01", suite="collections")
@pytest.mark.parametrize("door", COLLECTING, ids=str)
def test_the_counter_collects_the_oldest_dues_first(door: Door):
    """Given a member with 3 dues owed
    When the counter collects 2
    Then the 2 oldest are covered"""
    answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter_credentials)
    assert answer.covered == 2
    with pytest.raises(Refused) as refused:
        door(CommandCollect(member_id="M-1", dues=4), ResponseCollect, counter_credentials)
    assert refused.value.problem.kind is FailureKind.DOMAIN
```

- Write the scenario first, from the requirement, and see it fail; then the code.
- Set its data up through the doors (Commands in the Given), never by inserting rows — the same test
  then runs against deployed services with `doors([], [api, rpc, mcp], sends=[...], remote=URL)`.
- `pytest --scenario COB-01`, `--suite collections`, `--door rest` select; `--scenarios-report
  scenarios.md` (or `.json`) writes the catalog: steps, suite, test, outcome per door.

Specification: `docs/application_components/scenarios.md`.

## Other doubles in `sincpro_framework.runtime.testing`

`RecordingQueue` (events published, `sincpro-framework-domain-events`), `security.as_identity` /
`security.as_system` / `granting` / `RecordingProvider` (auth, `sincpro-framework-auth`), `ManualClock`
(crons, `sincpro-framework-operations`), and the `*Contract` suites an adapter proves itself
against (`KeyValueStoreContract`, `IdempotencyRecordsContract`, `AuthProviderContract`).

Layout: `tests/` mirroring the package closely enough to find a test
(`tests/domains/<context>/<layer>/test_*.py`). Runner: `make test`.
