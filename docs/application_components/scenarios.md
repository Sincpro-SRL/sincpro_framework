# Scenarios

A scenario is one behaviour of a service written as a test: what is there, what is done, what must
hold. Sincpro runs it through every door its use cases are published on (the bus, REST, JSON-RPC
and MCP), in this process or against services already running, and lists each scenario as a test
case of a suite. Read this page to decide how a behaviour is specified, which surfaces prove it and
how a run is selected and reported.

## The problem

A college collects its members' dues at a counter. The use case `CollectDues` refuses to collect
more dues than are owed. The web calls it over REST, the college's assistant calls it as an MCP
tool, and another service calls it over JSON-RPC.

A test that calls the bus proves the rule and nothing about the wires. The REST route can answer a
404 outside the problem shape that the web reads. The MCP tool can run as a different caller. The
deployed service can answer differently from the one in the test process. Each of these is found
by whoever presses the button.

The specification has the same problem. The ticket says "the counter collects the oldest dues
first", and the test says something close to it. Nothing keeps the two in step, and nothing lists
which promises exist, which suite they belong to and on which surface they held.

## The engineering concept

**Behaviour-driven development** writes each requirement as a scenario in the business's language:
*Given* a state, *When* an action, *Then* an outcome. Martin Fowler describes the form in
[GivenWhenThen](https://martinfowler.com/bliki/GivenWhenThen.html). When the scenarios are
executable they are the documentation that stays true, which Gojko Adzic calls
[*Specification by Example*](https://gojko.net/books/specification-by-example/): if code and
specification diverge, a scenario fails. **Test-driven development**
([Fowler](https://martinfowler.com/bliki/TestDrivenDevelopment.html)) writes that failing scenario
before the code that makes it pass.

## How the industry solves it, and the alternatives

| Approach | Tools | Trade-off |
|---|---|---|
| Scenarios in a separate language, bound to code by step functions | [Gherkin](https://cucumber.io/docs/gherkin/reference/) with Cucumber, behave, pytest-bdd | People who do not program can read the scenarios. Every step needs a step function, and the steps drift from the code they call. |
| Plain test functions with Given/When/Then comments | pytest, JUnit, xUnit | No extra layer. Nothing lists the scenarios, and each wire needs its own copy of the test. |
| Requests against a running API | Postman, Hurl, REST Assured | Tests the real wire. Each wire is a different tool and a different suite, and nothing runs the same scenario on the bus. |
| Consumer-driven contracts | Pact, Spring Cloud Contract | Keeps a consumer and a provider compatible. It proves the shape of the messages, not the behaviour behind them. |

## How Sincpro does it, and why

- **The steps are the test's docstring.** A scenario is a pytest test with a `scenario` marker.
  Its `Given`/`When`/`Then` lines (or `Dado`/`Cuando`/`Entonces`) are read from its docstring.
  There is no second file and no step function, so the specification sits where the test is and
  cannot drift from it.
- **The doors are derived, not declared.** `doors(...)` returns the bus door and the door of each
  gateway that publishes every Command the scenario sends. A use case published nowhere runs on
  the bus alone. Publishing it on MCP adds the MCP door to its scenarios without touching them.
- **Each door goes through its wire.** REST and JSON-RPC send real HTTP requests to the gateway's
  ASGI app: method, path, query string, JSON, status and headers. MCP calls the tool through an
  MCP client of the gateway's server. Nothing calls the handler directly.
- **One caller, one answer, one refusal.** Every door acts as the same `Credentials`,
  authenticated by the bus's `AccessControl` as every wire does. A success is typed as the
  Response. A failure is `Refused`, carrying the `Problem` every wire tells, so a scenario asserts
  `FailureKind.DOMAIN` once for all of its doors.
- **Running services are a door too.** With `remote=`, the same scenario reaches REST, JSON-RPC
  and MCP at a base URL, for microservices or a staging deployment, and there is no bus door
  because the buses are not in this process. Starting the services stays with the project's
  Makefile or compose file.
- **Data is set up through the doors.** A scenario's *Given* sends Commands; it never inserts
  rows. The same scenario then runs in this process and against a deployed service.
- **The catalog is a pytest plugin that the project enables.** It is never loaded on its own. It
  selects by scenario, by suite and by door, and writes the catalog as Markdown or JSON for a
  person, a CI job or an agent.
- **Deterministic by construction.** Time comes from `ManualClock`, outbound HTTP from
  `ScriptedHttp` and broker delivery from `RecordingQueue`, all in
  `sincpro_framework.runtime.testing`.

```mermaid
flowchart LR
    Test["Scenario test"] --> Doors["doors(buses, gateways, sends)"]
    Doors --> Bus["Bus door"]
    Doors --> Rest["REST door: ASGI app or base URL"]
    Doors --> Rpc["JSON-RPC door"]
    Doors --> Mcp["MCP door: MCP client"]
    Bus --> UseCase["The use case, as the caller"]
    Rest --> UseCase
    Rpc --> UseCase
    Mcp --> UseCase
    UseCase --> Answer["Typed Response, or Refused with its Problem"]
    Test --> Plugin["pytest plugin"] --> Catalog["Catalog: steps, suite, outcome per door"]
```

## Executable example

The payments context publishes `CommandCollect` over REST and MCP. The bus is guarded, so each
door acts as the counter's credentials.

```python
from sincpro_framework import DataTransferObject, FailureKind, Feature, UseFramework
from sincpro_framework.auth import AccessControl, Credentials, Identity, Permission, security
from sincpro_framework.auth.server import StaticProvider
from sincpro_framework.ddd import exceptions
from sincpro_framework.entrypoints import FastApiGateway, McpBinding, McpGateway
from sincpro_framework.scenarios import DoorKind, Refused, StepKind, doors, steps_of


class PaymentsPermission(Permission):
    COLLECT = "payments.dues.collect"


class CommandCollect(DataTransferObject):
    member_id: str
    dues: int


class ResponseCollect(DataTransferObject):
    covered: int
    by: str


auth = AccessControl[PaymentsPermission](
    providers=StaticProvider(
        {
            "counter-token": Identity.user(
                "user:counter", permissions={PaymentsPermission.COLLECT}
            )
        }
    )
)
payments = UseFramework("payments", log_after_execution=False)


@payments.feature(CommandCollect)
@auth.requires(PaymentsPermission.COLLECT)
class Collect(Feature):
    def execute(self, dto: CommandCollect) -> ResponseCollect:
        if dto.dues > 3:
            raise exceptions.DomainError("only 3 dues are owed")
        return ResponseCollect(covered=dto.dues, by=security.identity.subject)


auth.on(payments)
api = FastApiGateway([payments]).route(CommandCollect, "POST /dues/collect")
mcp = McpGateway([payments]).bind(CommandCollect, McpBinding())
counter = Credentials(transport="http", headers={"authorization": "Bearer counter-token"})
```

`doors` derives where the scenario runs. Each door answers the same Response as the same caller,
and refuses with the same kind.

```python
COLLECTING = doors([payments], [api, mcp], sends=[CommandCollect])
assert [door.kind for door in COLLECTING] == [DoorKind.BUS, DoorKind.REST, DoorKind.MCP]

for door in COLLECTING:
    answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
    assert answer == ResponseCollect(covered=2, by="user:counter")
    try:
        door(CommandCollect(member_id="M-1", dues=4), ResponseCollect, counter)
    except Refused as refused:
        assert refused.problem.kind is FailureKind.DOMAIN
        assert refused.problem.detail == "only 3 dues are owed"
    else:
        raise AssertionError(f"{door} collected more dues than are owed")
```

The steps the catalog lists are the lines of the test's docstring.

```python
steps = steps_of(
    """The counter collects at the college.

    Given a member with 3 dues owed
    When the counter collects 2
    Then the 2 oldest are covered
    """
)
assert [step.kind for step in steps] == [StepKind.GIVEN, StepKind.WHEN, StepKind.THEN]
assert steps[2].text == "the 2 oldest are covered"
```

In a project, the scenario is a test that the doors parametrize:

```text
# conftest.py
pytest_plugins = ("sincpro_framework.scenarios.plugin",)

# tests/payments/test_counter.py
@pytest.mark.scenario("COB-01", suite="collections")
@pytest.mark.parametrize("door", COLLECTING, ids=str)
def test_the_counter_collects_the_oldest_dues_first(door: Door):
    """Given a member with 3 dues owed
    When the counter collects 2
    Then the 2 oldest are covered"""
    answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
    assert answer.covered == 2
```

```bash
pytest --scenario COB-01                    # one test case, on every door it runs through
pytest --suite collections                  # one suite
pytest --door rest                          # every test a door parametrizes, through REST only
pytest --scenarios-report scenarios.md      # the catalog as Markdown
pytest --scenarios-report scenarios.json    # the catalog as JSON
```

```text
| Id | Suite | Scenario | bus | mcp | rest |
|---|---|---|---|---|---|
| COB-01 | collections | The counter collects the oldest dues first | ✅ | ✅ | ❌ |
```

Against services already running, the same test runs through the deployed wires:

```text
COLLECTING = doors([], [api, rpc, mcp], sends=[CommandCollect], remote="https://staging.acme.bo")
->  [rest-remote, rpc-remote, mcp-remote]     MCP at https://staging.acme.bo/mcp
```

## Reference

### `doors` and the doors

| Name | What it does |
|---|---|
| `doors(buses, through=(), sends=(), remote=None)` | The doors a scenario runs through: the bus door (unless `remote`), then a door for each gateway or door in `through` that publishes every Command in `sends`. A Command none of `buses` answers raises `ProgrammingError`. |
| `BusDoor(buses)` | Sends the DTO to the bus that answers it, inside `security.authenticated_as(bus, credentials)`. |
| `RestDoor(gateway, app=None, base_url=None)` | REST for `FastApiGateway` or the catalog `RestGateway`. Uses the gateway's app, the project's own `app` (with its middleware) or the service at `base_url`. `GET` and `DELETE` carry the DTO in the query string, and other methods carry it as a JSON body. |
| `RpcDoor(gateway, app=None, base_url=None, path="/rpc")` | JSON-RPC 2.0 to the gateway's app or to `base_url`. |
| `McpDoor(gateway, url=None)` | An MCP client of the gateway's server in memory, or of the server at `url`. In memory, the call acts as the identity `credentials` authenticate on the tool's bus. |
| `door(dto, response=None, credentials=None)` | Sends `dto` and returns the answer typed as `response`. Raises `Refused` when the use case answers a failure, and `ProgrammingError` when the door does not publish the Command. |
| `door.kind`, `door.remote`, `door.publishes(command)`, `str(door)` | The door's surface, whether it reaches services elsewhere, whether it carries a Command, and its name in a test id (`rest`, `rest-remote`). |
| `Door` | The protocol every door follows, for type hints. |

### `DoorKind`

| Member | Surface |
|---|---|
| `DoorKind.BUS` | The bus, with no wire. |
| `DoorKind.REST` | REST over HTTP. |
| `DoorKind.RPC` | JSON-RPC 2.0 over HTTP. |
| `DoorKind.MCP` | An MCP tool. |

### `Refused`

| Attribute | What it holds |
|---|---|
| `door` | The `DoorKind` that answered. |
| `problem` | The `Problem` the wire told: `kind`, `reason`, `detail`, `next_step`, and what the error disclosed in `extensions`. |
| `told` | The failure as the wire sent it: a REST body, a JSON-RPC `data` or an MCP tool's structured content. |

### The catalog

| Name | What it is |
|---|---|
| `Scenario` | One test case: `id`, `title`, `suite`, `steps`, `location` (`file:line`) and `outcomes` by door name. A scenario that no door parametrizes is listed under `test`. |
| `Step` | One line of a scenario: `kind`, `keyword` as written, `text`. |
| `StepKind` | `GIVEN`, `WHEN`, `THEN`. `And`, `But`, `Y` and `Pero` take the kind of the step above. |
| `Outcome` | `PASSED`, `FAILED`, `SKIPPED`. |
| `steps_of(docstring)` | The steps a docstring states. A line with no keyword continues the step above it, and lines before the first step are prose. |

### The pytest plugin

Enable it with `pytest_plugins = ("sincpro_framework.scenarios.plugin",)` in the root `conftest.py`.

| Name | What it does |
|---|---|
| `@pytest.mark.scenario(id, suite=None, title=None)` | Marks a test as a scenario. Without a title, the test's name becomes the title. Two tests with the same id stop the collection with a usage error. |
| `--scenario ID` | Runs only that scenario. Repeatable. |
| `--suite NAME` | Runs only the scenarios of that suite. Repeatable. |
| `--door KIND` | Runs only the tests that a door of that kind parametrizes. Repeatable. |
| `--scenarios-report PATH` | Writes the catalog: JSON for a `.json` path, Markdown for any other. |
| `ScenarioWithoutSteps` | The warning for a scenario whose docstring states no step. The scenario still runs. |

## What it does not do

- There is no door for gRPC, a queue or a cron. A scenario over those wires runs on the bus.
- It does not drive a browser. Screens are proved in the web projects, with Storybook and
  Playwright.
- It does not start services or load data for `remote=`. The project starts them, and the
  scenario sets up its data through the doors.
- An MCP door in this process has no HTTP request. It acts as the identity the credentials
  authenticate, as a stdio server acts as the process's identity. Over `url`, the server
  authenticates the credentials' headers.
- It does not fail a run for a scenario without steps. It warns.

[Implementation](../../sincpro_framework/scenarios/) ·
[tests of the doors](../../tests/scenarios/test_doors.py) ·
[tests of the plugin](../../tests/scenarios/test_plugin.py)
