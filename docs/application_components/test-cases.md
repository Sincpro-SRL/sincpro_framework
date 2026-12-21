# Test cases

A test case is one behaviour of a service written as a test: what is there, what is done, what
must hold. Sincpro runs it through every entrypoint its use cases are published on (the bus, REST,
JSON-RPC and MCP), in this process or against a service already running, and groups test cases in
test suites that pytest selects and reports. Read this page to decide how a behaviour is specified,
at which test level it runs, what infrastructure each level needs, and which files a project
keeps, whether it is an SDK, one service, several services or a backend with its frontend.

## The problem

A college collects its members' dues at a counter. The use case `CollectDues` refuses to collect
more dues than are owed. The web calls it over REST, the college's assistant calls it as an MCP
tool, and another service calls it over JSON-RPC.

A test that calls the bus proves the rule and nothing about the wires. The REST route can answer a
404 outside the problem shape that the web reads. The MCP tool can run as a different caller. The
deployed service can answer differently from the one in the test process. Each of these is found
by whoever presses the button.

The tests that touch the outside world have a problem of their own. An SDK for the tax
authority's SOAP services tests against the authority's pilot environment with a token written in
the test configuration. The token expires, the pilot is down on a Sunday, the codes the test
hard-coded are a day old, and the tests end up commented out: they stop proving anything, and the
CI never could run them.

## The engineering concept

**Behaviour-driven development** writes each requirement as a scenario in the business's language:
*Given* a state, *When* an action, *Then* an outcome. Martin Fowler describes the form in
[GivenWhenThen](https://martinfowler.com/bliki/GivenWhenThen.html). When the scenarios are
executable they are the documentation that stays true, which Gojko Adzic calls
[*Specification by Example*](https://gojko.net/books/specification-by-example/): if code and
specification diverge, a test fails. **Test-driven development**
([Fowler](https://martinfowler.com/bliki/TestDrivenDevelopment.html)) writes that failing test
before the code that makes it pass.

A **test case** is one such executable scenario with an identifier, and a **test suite** is a named
group of test cases (the ISTQB vocabulary that test management tools use). Test cases run at
different **test levels**, the [test pyramid](https://martinfowler.com/articles/practical-test-pyramid.html):
many fast tests with [test doubles](https://martinfowler.com/bliki/TestDouble.html) for what is
outside, fewer against real infrastructure, and a handful against the deployed system.

## How the industry solves it, and the alternatives

| Need | Mature tools | What Sincpro takes |
|---|---|---|
| Write scenarios | [Gherkin](https://cucumber.io/docs/gherkin/reference/) with Cucumber, behave or pytest-bdd: a `.feature` file bound to step functions | Gherkin's keywords, in the test's docstring. No second file and no step functions that drift from the code. |
| Run, select and group tests | [pytest](https://docs.pytest.org/): markers, `-m` (which matches marker arguments), `-k`, parametrize | All of it. A test case is a marker; a suite is the marker's `suite`; an entrypoint is a parametrized client. |
| Report | JUnit XML (`pytest --junitxml`), [Allure](https://allurereport.org/) | JUnit XML, the format CI systems and test management tools import, with the test case's id, suite and steps as properties. |
| Call an HTTP or MCP service in a test | Starlette's `TestClient`, httpx, the FastMCP client | Each of them, inside the test clients. |
| Replace an outside HTTP or SOAP service | [VCR.py](https://vcrpy.readthedocs.io/) with [pytest-recording](https://github.com/kiwicom/pytest-recording) (record once, replay), [respx](https://lundberg.github.io/respx/) for httpx, `ScriptedHttp` for the framework's HTTP port | Recommended per project. |
| Real infrastructure in a test | Docker Compose, [Testcontainers](https://testcontainers-python.readthedocs.io/) | Docker Compose behind a Makefile target. |
| Contracts between services | [Pact](https://docs.pact.io/), [Schemathesis](https://schemathesis.readthedocs.io/) over the OpenAPI document, the framework's [contract snapshots](../entrypoints/contracts.md) | Snapshots in each service; Schemathesis against a running REST service. |
| The browser | [Playwright](https://playwright.dev/) (end to end), [Mock Service Worker](https://mswjs.io/) and Storybook (components) | In the web projects. |

## How Sincpro does it, and why

- **The framework adds only what no library can.** A library cannot know which entrypoints publish
  a use case; the framework's gateways do. `clients(...)` turns them into test clients, one per
  entrypoint. Selecting, grouping, reporting, recording, containers and the browser are the tools
  above.
- **The steps are the test's docstring.** A test case is a pytest test with
  `@pytest.mark.test_case(id=..., suite=...)`, and its `Given`/`When`/`Then` lines (or
  `Dado`/`Cuando`/`Entonces`) are read from its docstring. The specification sits where the test
  is and cannot drift from it.
- **The entrypoints are derived, not declared.** `clients(...)` returns the direct client of the
  buses and the client of each gateway that publishes every Command the test case sends. A use case
  published nowhere runs on the bus alone; publishing it on MCP adds the MCP client to its test
  cases without touching them.
- **Each client goes through its wire.** REST and JSON-RPC send real HTTP requests to the gateway's
  ASGI app: method, path, query string, JSON, status and headers. MCP calls the tool through an
  MCP client of the gateway's server. Nothing calls the handler directly.
- **One caller, one answer, one failure.** Every client acts as the same `Credentials`,
  authenticated by the bus's `AccessControl` as every wire does. A success is typed as the
  Response. A failure is a `ProblemError` carrying the RFC 9457 `Problem` every wire tells, so a
  test asserts `FailureKind.DOMAIN` once for all of its clients.
- **A running service is reached the same way.** With `base_url=`, the same test case reaches
  REST, JSON-RPC and MCP of a service deployed elsewhere, and there is no direct client because
  its buses are not in this process.
- **Data is set up through the clients.** A test case's *Given* sends Commands; it never inserts
  rows and never hard-codes a code another system issued. The same test case then runs in this
  process and against a deployed service.
- **The test level is a marker, the infrastructure a Makefile target.** A test that needs a
  database, a pilot environment or a deployed service is marked `integration` or `acceptance`,
  is left out of the default run, and is skipped with its reason when what it needs is missing.
  The CI runs `make test`, which needs nothing outside the process.

```mermaid
flowchart LR
    Test["Test case"] --> Clients["clients(buses, gateways, sends)"]
    Clients --> Direct["direct: the bus"]
    Clients --> Rest["rest: ASGI app or base URL"]
    Clients --> Rpc["rpc: ASGI app or base URL"]
    Clients --> Mcp["mcp: MCP client"]
    Direct --> UseCase["The use case, as the caller"]
    Rest --> UseCase
    Rpc --> UseCase
    Mcp --> UseCase
    UseCase --> Answer["Typed Response, or ProblemError with its Problem"]
    Test --> Report["JUnit XML: test_case, test_suite, test_steps"]
```

## Executable example

The payments context publishes `CommandCollect` over REST and MCP. The bus is guarded, so each
client acts as the counter's credentials.

```python
from sincpro_framework import DataTransferObject, FailureKind, Feature, UseFramework
from sincpro_framework.auth import AccessControl, Credentials, Identity, Permission, security
from sincpro_framework.auth.server import StaticProvider
from sincpro_framework.context import EntrypointKind
from sincpro_framework.ddd import exceptions
from sincpro_framework.entrypoints import FastApiGateway, McpBinding, McpGateway
from sincpro_framework.test_cases import ProblemError, StepKind, clients, steps_of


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

`clients` derives where the test case runs. Each client answers the same Response as the same
caller, and raises the same failure.

```python
COLLECTING = clients([payments], [api, mcp], sends=[CommandCollect])
assert [client.kind for client in COLLECTING] == [
    EntrypointKind.DIRECT,
    EntrypointKind.REST,
    EntrypointKind.MCP,
]
assert [str(client) for client in COLLECTING] == ["direct", "rest", "mcp"]

for client in COLLECTING:
    answer = client(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
    assert answer == ResponseCollect(covered=2, by="user:counter")
    try:
        client(CommandCollect(member_id="M-1", dues=4), ResponseCollect, counter)
    except ProblemError as raised:
        assert raised.entrypoint is client.kind
        assert raised.problem.kind is FailureKind.DOMAIN
        assert raised.problem.detail == "only 3 dues are owed"
    else:
        raise AssertionError(f"{client} collected more dues than are owed")
```

The steps the report carries are the lines of the test's docstring.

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

In a project, the test case is a test that the clients parametrize:

```text
# tests/conftest.py
pytest_plugins = ("sincpro_framework.test_cases.plugin",)

# tests/payments/test_counter.py
COLLECTING = clients([payments], [api, mcp], sends=[CommandCollect])


@pytest.mark.test_case(id="COB-01", suite="collections")
@pytest.mark.parametrize("client", COLLECTING, ids=str)
def test_the_counter_collects_the_oldest_dues_first(client: Client):
    """Given a member with 3 dues owed
    When the counter collects 2
    Then the 2 oldest are covered"""
    answer = client(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
    assert answer.covered == 2
```

```bash
pytest -m "test_case(suite='collections')"     # one test suite
pytest -m "test_case(id='COB-01')"              # one test case, through every client
pytest -k rest                                  # every test case, through REST only
pytest --junitxml=reports/junit.xml             # the report
```

```text
<testcase classname="tests.payments.test_counter" name="test_the_counter_collects_the_oldest_dues_first[rest]">
  <properties>
    <property name="test_case" value="COB-01"/>
    <property name="test_suite" value="collections"/>
    <property name="test_steps" value="Given a member with 3 dues owed&#10;When the counter collects 2&#10;Then the 2 oldest are covered"/>
  </properties>
</testcase>
```

The TDD cycle is the same test case three times. **Red**: write it from the requirement and see
it fail on every client. **Green**: write the Feature until it passes on every client.
**Refactor**: change the inside while it stays green; the test case speaks of behaviour, so it does
not change. A run that is green on `direct` and red on `rest` means the rule holds and the wire
answers differently.

## What becomes a test case

A test case is written for a behaviour whose failure would be an incident: money charged twice, an
invoice the tax authority rejects, a caller who reaches what they may not, a record left half
written. A rule that only restates a validation the DTO already enforces, or a registration the
framework already guarantees, is not one. Few test cases over the critical paths, each through
every entrypoint, are worth more than many tests that each mock a library.

| Practice | Why |
|---|---|
| One id per behaviour, stable for its life: `<SUITE>-<NN>`, as `COB-01` | Tickets, pull requests and reports name it; renaming the test does not change it. |
| The suite is the bounded context or the business capability: `collections`, `emission` | A run of one suite is a run of one part of the business. |
| The ticket that asked for the behaviour in the docstring's prose, above the steps | The report carries the steps; the prose says where the requirement came from. |
| Doubles at the adapter: `ScriptedHttp`, a cassette, an in-memory store, never `unittest.mock.patch` of `requests` or `httpx` | A patched library proves the call the code made, not that the code reads what the provider really answers. |
| Data through the clients | The same test case runs in process, against Postgres and against a deployment. |

## Test levels and where each runs

| Level | What it proves | What is outside | Marker | Runs |
|---|---|---|---|---|
| **Unit** | One function or class: an XML built, a signature, a code computed | Nothing | none | `make test`, locally and in CI |
| **Test case** | A use case through its entrypoints | Test doubles: `ScriptedHttp`, `ManualClock`, `RecordingQueue`, in-memory stores | `test_case` | `make test`, locally and in CI |
| **Recorded contract** | That an adapter reads what an outside service really answers | Answers recorded once from the real service (pytest-recording) | `test_case`, `vcr` | `make test`, locally and in CI; re-recorded with `make test-record` |
| **Integration** | The same test case against real infrastructure or an outside pilot environment | A database, a broker, the outside service, its credentials | `integration` | `make test-integration`, locally or on request |
| **Acceptance** | The test cases against a deployed service | The service, at `BASE_URL` | `acceptance` | `make test-acceptance BASE_URL=…`, after a deployment |

The default run leaves out what needs infrastructure, and a test whose infrastructure is missing
is skipped with the reason, which the JUnit report records:

```text
# pyproject.toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = ["-m", "not integration and not acceptance"]
markers = [
    "integration: needs infrastructure or an outside service (make test-integration)",
    "acceptance: needs a deployed service at BASE_URL (make test-acceptance)",
]
junit_family = "xunit1"
```

`junit_family = "xunit1"` is the JUnit schema that allows
properties on a test, for tools that validate the schema strictly.

`--block-network` and `--record-mode` come from pytest-recording, a development dependency of
the project. `make test` blocks every socket, so a test that reaches the network without a
cassette fails instead of depending on it; the other targets reach a database, a pilot or a
deployed service, so they do not block. A cassette replays without the network, because
pytest-recording's default record mode never records.

```text
# Makefile — the CI calls `make test` only
test:
	poetry run pytest --block-network --junitxml=reports/junit.xml

test-record:
	poetry run pytest -m "vcr" --record-mode=rewrite

test-integration:
	docker compose -f docker-compose.test.yml up -d --wait
	poetry run pytest -m integration --junitxml=reports/junit-integration.xml; \
	  status=$$?; docker compose -f docker-compose.test.yml down; exit $$status

test-acceptance:
	BASE_URL=$(BASE_URL) poetry run pytest -m acceptance --junitxml=reports/junit-acceptance.xml
```

## Patterns by kind of project

### An SDK, no entrypoints: the SIAT SOAP SDK

An SDK is a bus that other projects import. Its only client is the direct one, and its outside
service (the tax authority's SOAP web services) is replaced by recordings in CI and reached for
real only on request.

```text
sincpro_siat_soap/
  tests/
    conftest.py              pytest_plugins; the `siat` client; the token from the environment
    unit/                    XML, signature, CUF, compression — no marker
    billing/
      test_emission.py       test cases: @test_case + @pytest.mark.vcr
      cassettes/
        test_emission/       the SOAP answers recorded from the pilot, one file per test
  .env.example               SIAT_TOKEN, SIAT_NIT, SIAT_SYSTEM_CODE — never real values
  Makefile                   test · test-record
```

```text
# tests/conftest.py
pytest_plugins = ("sincpro_framework.test_cases.plugin",)

@pytest.fixture
def siat():
    return clients([siat_soap_sdk])[0]          # direct: the SDK has no gateways

@pytest.fixture
def token():
    return os.environ.get("SIAT_TOKEN", "replayed")   # a replay matches method and URL, not the token

@pytest.fixture(scope="module")
def vcr_config():
    return {"filter_headers": ["authorization", "apikey"]}    # the token never reaches a cassette

# tests/billing/test_emission.py
@pytest.mark.vcr
@pytest.mark.test_case(id="SIAT-01", suite="emission")
def test_an_online_invoice_is_received(siat, token):
    """Given a CUIS and a CUFD in force for branch 0
    When an invoice is sent online
    Then the SIAT receives it and answers a reception code"""
    cuis = siat(CommandObtainCuis(token=token, ...), ResponseCuis)       # Given: through the SDK
    cufd = siat(CommandObtainCufd(token=token, cuis=cuis.code, ...), ResponseCufd)
    received = siat(CommandSendInvoice(token=token, cufd=cufd.code, ...), ResponseReception)
    assert received.reception_code
```

```text
# Makefile
test:            # CI: the cassettes answer; no token, no network
	poetry run pytest --block-network --junitxml=reports/junit.xml

test-record:     # locally, with .env: the pilot for real, the cassettes rewritten
	poetry run pytest -m vcr --record-mode=rewrite
```

`make test-record` is the integration run of an SDK: it reaches the pilot with the `.env` token,
and a failure there is the pilot answering differently. When it passes, the cassettes are rewritten
and their diff shows what the tax authority changed. The codes a test case needs (CUIS, CUFD) come
from the SDK's own Commands in its *Given*, so a recording never holds a code that expired before
it was taken. SOAP sends every operation of a service as a `POST` to the same URL, and a cassette
answers requests that match in the order they were recorded, so a test case sends its operations
in a fixed order.

### An SDK's notebooks: payments and SIAT

An SDK's Jupyter notebooks (`examples/*.ipynb`) are where an engineer explores a provider and where
a consumer learns the SDK: every cell sends a Command to the SDK's bus against the provider's
sandbox or pilot. They are executable documentation, and they run at the integration level:

| Rule | Tool |
|---|---|
| A notebook reads its credentials from the environment (`.env`, `load_dotenv()` in its first cell); no cell holds a token, a key or an account | python-dotenv |
| A notebook is committed without outputs, so no answer of a provider, token or personal data reaches git | [nbstripout](https://github.com/kynan/nbstripout) as a pre-commit hook |
| Every notebook runs top to bottom on request, and a cell that raises fails the run | [nbmake](https://github.com/treebeardtech/nbmake): `pytest --nbmake examples/` |
| What a notebook settles becomes a test case under `tests/`, with its assertion and a cassette | pytest, pytest-recording |

```text
sincpro_payments_sdk/
  examples/
    use_cases/bnb.ipynb      explores BNB QR against the sandbox; credentials from .env
  tests/
    qr/
      test_bnb_qr.py         the test cases a notebook settled: @test_case + @pytest.mark.vcr
      cassettes/test_bnb_qr/ the sandbox's answers, recorded
  .env.example               BNB_ACCOUNT_ID, BNB_AUTH_ID, … — never real values
  .pre-commit-config.yaml    nbstripout
  Makefile                   test · test-record · test-notebooks
```

```text
# Makefile
test-notebooks:  # locally, with .env: every example against the sandbox, top to bottom
	poetry run pytest --nbmake --nbmake-timeout=300 examples/
```

A notebook shows how the SDK is used and proves that the provider still answers; the test case
proves the rule, in CI, without the provider. Neither replaces the other.

### One service with entrypoints: CAUOR

The service publishes its use cases over REST for the web and MCP for the assistant. Its test
cases run in process through every client, with in-memory stores, in `make test`. The same test
cases run against its Postgres in `make test-integration` and against staging in
`make test-acceptance`.

```text
customer_cauor/
  tests/
    conftest.py              pytest_plugins; `clients` per bounded context; credentials per role
    domains/payments/
      test_counter.py        test cases, parametrized by clients
    acceptance/
      conftest.py            clients(..., base_url=os.environ["BASE_URL"]) — skipped without it
  docker-compose.test.yml    postgres, redis
  Makefile                   test · test-integration · test-acceptance
```

```text
# tests/conftest.py
COUNTER = Credentials(transport="http", headers={"authorization": "Bearer counter-token"})

def through(*sends):
    return clients([payments, members], [api, mcp], sends=sends)

# tests/acceptance/conftest.py
@pytest.fixture
def deployed():
    base_url = os.environ.get("BASE_URL")
    if not base_url:
        pytest.skip("BASE_URL is not set: make test-acceptance BASE_URL=https://…")
    return clients([], [api, mcp], base_url=base_url)
```

### N services

Each service proves its own test cases in its own repository, in process. What crosses a service
boundary is proven at that boundary:

| What | How | Where |
|---|---|---|
| A service's behaviour | Its test cases, in process | Its repository, `make test` |
| The shape another service relies on | The published contract snapshot of its gateways ([contracts](../entrypoints/contracts.md)), or Pact for consumer-driven contracts | The provider's repository, `make test` |
| A remote bounded context | `HostedContextContract` ([remote bounded contexts](../entrypoints/remote-contexts.md)) | The host's repository |
| The flow across services | The test cases of the service that owns the flow, with `base_url=` at the composed system | `make test-acceptance` after `docker compose up` of every service |

```text
platform/
  docker-compose.yml           every service, as deployed
  Makefile                     up · down · test-acceptance (runs each service's acceptance suite)
```

Starting the services is the composition's job (Compose or the cluster); the test cases only need
a base URL and credentials. Their data comes through the services' own Commands, so a suite can run
twice against the same environment.

### Backend and frontend

The backend proves the requests the web makes: `RestClient` sends them to the same app, with the
same path, query string and problem body. The frontend proves the screens:

| Level | Tool | What it needs |
|---|---|---|
| Component | Vitest and Storybook, with Mock Service Worker answering the API | Nothing |
| The API's shape | The OpenAPI document of `FastApiGateway`, types generated from it; Schemathesis against the running backend | The backend running, for Schemathesis |
| End to end | Playwright, its `webServer` starting the backend with in-memory stores | `make serve-e2e` in the backend |

```text
// playwright.config.ts
webServer: {
  command: "make -C ../backend serve-e2e",
  url: "http://localhost:8000/health",
  reuseExistingServer: !process.env.CI,
}
```

The E2E tests set their data through the API, as the backend's test cases do through the
clients. The backend's test cases are where a business rule is proven; Playwright proves that the
screen reaches it.

## Adopt it in a project

The same steps for an SDK, a service, each of N services and the backend of a web project:

1. **Development dependencies**: `pytest`, `pytest-recording` (an outside HTTP or SOAP service),
   `nbmake` and `nbstripout` (an SDK with notebooks), and the framework's extras of the
   entrypoints the project publishes (`fastapi`, `mcp`).
2. **`tests/conftest.py`**: `pytest_plugins = ("sincpro_framework.test_cases.plugin",)`, the
   credentials per role, and a `clients(...)` per bounded context.
3. **`pyproject.toml`**: the `integration` and `acceptance` markers, `addopts` leaving them out, and
   `junit_family = "xunit1"`.
4. **`Makefile`**: `test` (the CI's, `--block-network`), `test-record`, `test-integration`,
   `test-acceptance`, and `test-notebooks` when there are notebooks; the CI workflow calls
   `make test` only.
5. **`.env.example`** with every variable a level needs and no real value; `.env` in `.gitignore`.
6. **`docker-compose.test.yml`** when a level needs a database or a broker.
7. **The test cases** of the critical behaviours, each with its id, suite and steps, red before the
   code that makes it green.

## Reference

### `clients` and the test clients

| Name | What it does |
|---|---|
| `clients(buses, gateways=(), sends=(), base_url=None)` | The clients a test case runs through: the direct client (unless `base_url`), then one for each gateway, or client, in `gateways` that publishes every Command in `sends`. A Command none of `buses` answers raises `ProgrammingError`. |
| `BusClient(buses)` | Sends the DTO to the bus that answers it, inside `security.authenticated_as(bus, credentials)`. |
| `RestClient(gateway, app=None, base_url=None)` | REST for `FastApiGateway` or the catalog `RestGateway`. Uses the gateway's app, the project's own `app` (with its middleware) or the service at `base_url`. `GET` and `DELETE` carry the DTO in the query string, and other methods carry it as a JSON body. |
| `RpcClient(gateway, app=None, base_url=None, path="/rpc")` | JSON-RPC 2.0 to the gateway's app or to `base_url`. |
| `McpClient(gateway, url=None)` | An MCP client of the gateway's server in memory, or of the server at `url`. In memory, the call acts as the identity `credentials` authenticate on the tool's bus. `clients(..., base_url=…)` points it at `{base_url}/mcp`. |
| `client(dto, response=None, credentials=None)` | Sends `dto` and returns the answer typed as `response`. Raises `ProblemError` when the use case answers a failure, and `ProgrammingError` when the client's gateway does not publish the Command. |
| `client.kind`, `client.publishes(command)`, `str(client)` | The client's `EntrypointKind`, whether it carries a Command, and its name in a test id (`direct`, `rest`, `rpc`, `mcp`). |
| `Client` | The protocol every client follows, for type hints. |

`client.kind` is the framework's `EntrypointKind` (`sincpro_framework.context`): `DIRECT` for the
bus, `REST`, `RPC`, `MCP`.

### `ProblemError`

| Attribute | What it holds |
|---|---|
| `entrypoint` | The `EntrypointKind` of the client that sent the call. |
| `problem` | The `Problem` the wire told: `kind`, `reason`, `detail`, `next_step`, and what the error disclosed in `extensions`. |
| `told` | The failure as the wire sent it: a REST body, a JSON-RPC `data` or an MCP tool's structured content. |

### Steps

| Name | What it is |
|---|---|
| `Step` | One step of a test case: `kind`, `keyword` as written, `text`. |
| `StepKind` | `GIVEN`, `WHEN`, `THEN`. `And`, `But`, `Y` and `Pero` take the kind of the step above. |
| `steps_of(docstring)` | The steps a docstring states. A line with no keyword continues the step above it, and lines before the first step are prose. |

### The pytest plugin

Enable it with `pytest_plugins = ("sincpro_framework.test_cases.plugin",)` in the root `conftest.py`.

| Name | What it does |
|---|---|
| `@pytest.mark.test_case(id=..., suite=None)` | Marks a test as a test case of a test suite. The id is a keyword argument so `-m` selects it; a positional id is a usage error, and so is one id on two tests. |
| Properties `test_case`, `test_suite`, `test_steps` | Written on each of the test case's tests; `--junitxml` reports them. |
| `TestCaseWithoutSteps` | The warning for a test case whose docstring states no step. It still runs. |

Selection is pytest's own: `-m "test_case(id='COB-01')"`, `-m "test_case(suite='collections')"`,
`-m "not test_case"`, and `-k rest` for a client.

## What it does not do

- There is no client for gRPC, a queue or a cron. A test case over those wires runs on the bus.
- It does not drive a browser, start services, start containers or load data. Playwright, Docker
  Compose and the project's Makefile do; the test case sets its data up through the clients.
- It does not record or replay outside services. pytest-recording, respx or `ScriptedHttp` do.
- It writes no report format of its own: JUnit XML is the report.
- An MCP client in this process has no HTTP request. It acts as the identity the credentials
  authenticate, as a stdio server acts as the process's identity. Over `url`, the server
  authenticates the credentials' headers.
- A REST path field whose value holds a `/` is sent escaped (`%2F`), and the routing of a
  `FastApiGateway` decodes it before matching, so such a call answers 404.

[Implementation](../../sincpro_framework/test_cases/) ·
[tests of the clients](../../tests/test_cases/test_clients.py) ·
[tests of the plugin](../../tests/test_cases/test_plugin.py)
