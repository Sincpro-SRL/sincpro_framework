# Call another service over HTTP

`HttpClient` is an `httpx.Client` for one service this one depends on. Its calls always end, its
failures are the framework's errors, and it repeats a call only when repeating it cannot do it twice.

Install the extra: `pip install sincpro-framework[httpx]`.

## The problem

A payment adapter calls the bank. The bank slows down. With no timeout, every worker ends up waiting
for it and the whole service stops. With a timeout and a retry, the bank may have charged the card
before the answer was lost, and the retry charges it again. And each adapter decides alone what a
timeout, a 503 or a 404 means, so the same outage is a crash in one use case and "try later" in
another.

## The engineering concepts

**A timeout bounds a wait, not an outcome.** A read that timed out changed nothing: it is
unavailable. A write that timed out may have run: its outcome is unknown, and the caller verifies
before it repeats it.

**Idempotence decides who may retry.** `GET`, `HEAD`, `OPTIONS`, `PUT` and `DELETE` leave the same
state sent once or twice
([RFC 9110 §9.2.2](https://www.rfc-editor.org/rfc/rfc9110#section-9.2.2)). A `POST` does not, unless
it carries an `Idempotency-Key` the service honours. A request that never left this process may
always be sent.

**Backoff with jitter.** Replicas that failed together would come back together and bring the service
down again. Each wait grows, and falls at random up to what it grew to
([Exponential backoff and jitter](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)).

**An outage is not a refusal.** A 503 says the service is not attending. A 404 says it is, and that
the answer is no. Only the first one is retried or opens a circuit.

## How the industry solves it, and the alternatives

- .NET pairs `HttpClientFactory` with Polly, and Spring pairs `RestClient` with Resilience4j: a
  client per dependency, with its timeout, retry and circuit breaker declared once.
- A service mesh retries and breaks circuits outside the process. It sees status codes, not whether
  a `POST` may be repeated, and the code still has to classify what failed.
- `httpx` or `requests` alone leave all of it to each adapter.

`HttpClient` follows the first group and stays an `httpx.Client`: authentication, certificates,
transports, streaming and event hooks are used as `httpx` documents them.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### One client per service

```python
import httpx

from sincpro_framework.infrastructure.http_client import HttpClient, HttpStatusError


def answers(request: httpx.Request) -> httpx.Response:      # stands for the bank
    if request.url.path == "/accounts/7":
        return httpx.Response(200, json={"balance": 120})
    return httpx.Response(404, json={"error": "no such account"})


class BankClient:                                           # the adapter: it speaks the bank's API
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def balance_of(self, account: str) -> int | None:
        try:
            return self.http.get(f"/accounts/{account}").json()["balance"]
        except HttpStatusError as refused:
            if refused.status == 404:                       # an answer this adapter understands
                return None
            raise


bank = BankClient(
    HttpClient("bank", "https://api.bank.example", transport=httpx.MockTransport(answers))
)
assert bank.balance_of("7") == 120
assert bank.balance_of("8") is None
```

The adapter handles what it understands. Every other failure goes on as it is: a use case that
catches nothing answers its caller `unavailable` when the bank is down.

### What is sent again, and what never is

```python
from sincpro_framework.infrastructure.retry import Retry
from sincpro_framework.exceptions import OutcomeUnknownError

received: list[str] = []


def slow_once(request: httpx.Request) -> httpx.Response:
    received.append(request.method)
    if received.count(request.method) == 1:
        raise httpx.ReadTimeout("the bank did not answer in time")
    return httpx.Response(200, json={"ok": True})


http = HttpClient(
    "bank",
    "https://api.bank.example",
    retry=Retry(attempts=3, backoff=1.0, jitter=True),
    transport=httpx.MockTransport(slow_once),
)
http.get("/accounts/7")
assert received == ["GET", "GET"]                           # a read: sent again

received.clear()
try:
    http.post("/charges", json={"amount": 10})
    raise AssertionError("nobody knows whether the bank charged it")
except OutcomeUnknownError:
    assert received == ["POST"]                             # a write: sent once

received.clear()
http.post("/charges", json={"amount": 10}, headers={"Idempotency-Key": "charge-1"})
assert received == ["POST", "POST"]                         # the bank runs one key once
```

### A service that is down

```python
from sincpro_framework.infrastructure.circuit_breaker import CircuitBreaker, CircuitOpen
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

guarded = HttpClient(
    "bank",
    "https://api.bank.example",
    retry=None,
    circuit_breaker=CircuitBreaker("bank-page", failures=2, store=InMemoryKeyValue()),
    limits=httpx.Limits(max_connections=20),                # at most 20 calls at once
    transport=httpx.MockTransport(lambda request: httpx.Response(503)),
)
raised = []
for _ in range(3):
    try:
        guarded.get("/accounts/7")
    except Exception as error:
        raised.append(type(error).__name__)
assert raised == ["HttpServiceUnavailable", "HttpServiceUnavailable", "CircuitOpen"]
```

## What each failure becomes

| What happened | Raised | Its kind |
|---|---|---|
| Never sent: no connection, or no free one in time | `ServiceUnavailableError` | `unavailable` |
| A read sent, and no answer | `ServiceUnavailableError` | `unavailable` |
| A write sent, and no answer | `OutcomeUnknownError` | `unknown_outcome` |
| 429, 503; 502 or 504 to a read | `HttpServiceUnavailable` | `unavailable` |
| 502 or 504 to a write | `HttpOutcomeUnknown` | `unknown_outcome` |
| Any other status from 400 | `HttpStatusError` | `internal` |
| A loop of redirects, a body badly encoded | `ExternalServiceError` | `internal` |
| The circuit is open | `CircuitOpen` | `unavailable` |
| A URL with no scheme | `ProgrammingError` | `internal` |

`HttpServiceUnavailable` and `HttpOutcomeUnknown` are both an `HttpStatusError`, with `status`,
`response` and the `retry_after` the service asked for, and the `ServiceUnavailableError` or
`OutcomeUnknownError` a use case already catches.

A refusal is `internal` to whoever called this process, whatever its status: the bank's 401 is this
service's credential, not a reason for its caller to sign in again. The use case that knows better
translates it.

## Reference

| `HttpClient(...)` | Default | What it does |
|---|---|---|
| `service` | required | The name its errors and its log lines say |
| `base_url` | `""` | As in `httpx` |
| `retry` | 3 attempts, no wait over 10 s, with jitter | A [`Retry`](../pipelines.md), or `None` for never |
| `circuit_breaker` | none | The [circuit](circuit-breaker.md) every attempt goes through |
| `raises_for_status` | `True` | `False` answers a refusal as `httpx` does; retries and circuit are the same |
| `timeout` | 10 s | To connect, send, wait for each part of the answer, and for a free connection |
| `limits`, `auth`, `headers`, `verify`, `transport`, … | `httpx`'s | Handed to `httpx.Client` as they are |

**How long a call may take.** By default, a service that never answers holds the worker for about half
a minute: three attempts of 10 seconds, and the waits between them. A call with less time says so, as in `httpx`: `bank.get("/accounts/7", timeout=2)`. Nobody waiting for the answer any
more (`use_context().cancelled`) ends the retries.

**A `Retry-After` is obeyed.** Its seconds, or its date, are waited in full. One longer than
`retry.max_wait` is not waited: the failure is raised at once and carries it.

**Credentials** are an `httpx` `auth=`: [`httpx_auth(source)`](../identity/oauth-client.md) renews a
token when the service answers 401.

**Traces.** With `opentelemetry-instrumentation-httpx` installed, `configure_process_logging()` traces
every call, one span per attempt, and sends its `traceparent`. Each retry is a `warning` line with
the service and the attempt.

**A generated client** of another Sincpro service takes it as its `http`, and still reads the
service's `Problem`:
`BillingClient(url, http=HttpClient("billing", raises_for_status=False))`.

## What it does not do

- It does not retry a 500: the service failed at this request, and would again. An adapter that knows
  better adds the kind: `Retry(on=RETRYABLE | {FailureKind.INTERNAL})`.
- A `DELETE` sent again after its answer was lost may find nothing left and answer 404. The adapter
  reads that as done.
- It repeats no `POST` or `PATCH` without an `Idempotency-Key`, nor a body given as a stream or a
  multipart upload, which can be read once.
- It bounds each wait, not the sum of them: a service that answers a byte every few seconds holds the
  call.
- A body read with `stream` after the answer started fails with `httpx`'s own errors.
- It is synchronous, as use cases are. Asynchronous code uses `httpx.AsyncClient`.
- It does not find services: the URL is configuration.

[Client](../../../sincpro_framework/infrastructure/http_client/http_client.py) ·
[Its errors](../../../sincpro_framework/infrastructure/http_client/exceptions.py) ·
[Tests](../../../tests/infrastructure/http_client/test_http_client.py)
