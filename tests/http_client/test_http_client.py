"""One client per service this one depends on: a call always ends, says whose fault a failure is, and
is repeated only when repeating it cannot do it twice.

The incidents: an adapter with no timeout that tied up every worker; a payment charged twice by a
retry of a POST nobody made idempotent; each adapter with its own `except httpx.TimeoutException`,
so the same outage was `internal` in one and `unavailable` in the next.
"""

import json
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework, exceptions
from sincpro_framework.circuit_breaker import CircuitBreaker, CircuitOpen
from sincpro_framework.common.failures import RETRYABLE, Retry, refined_failure_kind
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.store import InMemoryKeyValue
from sincpro_framework.http_client import (
    HttpClient,
    HttpOutcomeUnknown,
    HttpServiceUnavailable,
    HttpStatusError,
)

type Answer = httpx.Response | Exception


class Bank:
    """The service at the other end: answers what it is told, in order, and says what it got."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.received: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.received.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def waited(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The seconds each retry waited — none of them waited for."""
    seconds: list[float] = []
    monkeypatch.setattr(
        "sincpro_framework.http_client.http_client.time.sleep", seconds.append
    )
    return seconds


@pytest.fixture
def client(waited: list[float]) -> Iterator[Callable[..., HttpClient]]:
    opened: list[HttpClient] = []

    def open_client(bank: Bank, **options: Any) -> HttpClient:
        client = HttpClient(
            "bank", "https://bank.test", transport=httpx.MockTransport(bank), **options
        )
        opened.append(client)
        return client

    yield open_client
    for one in opened:
        one.close()


def test_it_is_an_httpx_client_whose_calls_always_end(client: Any) -> None:
    bank = Bank(httpx.Response(200, json={"balance": 10}))

    with client(bank, headers={"x-api-key": "k"}) as opened:
        assert isinstance(opened, httpx.Client)
        assert opened.get("/accounts/7", params={"currency": "BOB"}).json() == {"balance": 10}

    assert opened.timeout == httpx.Timeout(10)
    assert str(bank.received[0].url) == "https://bank.test/accounts/7?currency=BOB"
    assert bank.received[0].headers["x-api-key"] == "k"


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "PUT", "DELETE"])
def test_a_call_that_may_be_repeated_is_until_it_answers(
    client: Any, waited: list[float], method: str
) -> None:
    bank = Bank(httpx.ReadTimeout("slow"), httpx.Response(503), httpx.Response(200))

    assert client(bank).request(method, "/accounts/7").status_code == 200

    assert len(bank.received) == 3
    assert len(waited) == 2


def test_a_write_is_never_sent_twice_unless_it_carries_an_idempotency_key(
    client: Any,
) -> None:
    """The acceptance of #193: a retried POST never repeats without an idempotency key."""
    unsure = Bank(httpx.ReadTimeout("slow"))
    with pytest.raises(exceptions.OutcomeUnknownError):
        client(unsure).post("/charges", json={"amount": 10})
    assert len(unsure.received) == 1

    refused = Bank(httpx.Response(503))
    with pytest.raises(HttpServiceUnavailable):
        client(refused).post("/charges", json={"amount": 10})
    assert len(refused.received) == 1

    keyed = Bank(httpx.ReadTimeout("slow"), httpx.Response(201))
    charged = client(keyed).post(
        "/charges", json={"amount": 10}, headers={"Idempotency-Key": "k-1"}
    )
    assert charged.status_code == 201
    assert [json.loads(one.content) for one in keyed.received] == [{"amount": 10}] * 2
    assert {one.headers["idempotency-key"] for one in keyed.received} == {"k-1"}


@pytest.mark.parametrize(
    "never_sent", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
)
def test_a_write_that_never_left_is_sent_again(
    client: Any, never_sent: type[httpx.TransportError]
) -> None:
    bank = Bank(never_sent("no connection"), httpx.Response(201))

    assert client(bank).post("/charges", json={"amount": 10}).status_code == 201


def test_a_body_read_from_a_stream_is_sent_once(client: Any) -> None:
    bank = Bank(httpx.Response(503))

    with pytest.raises(HttpServiceUnavailable):
        client(bank).put("/files/1", content=iter([b"a", b"b"]))

    assert len(bank.received) == 1


@pytest.mark.parametrize(
    ("method", "answer", "raised", "kind"),
    [
        (
            "GET",
            httpx.ConnectError("refused"),
            exceptions.ServiceUnavailableError,
            "unavailable",
        ),
        ("GET", httpx.ReadTimeout("slow"), exceptions.ServiceUnavailableError, "unavailable"),
        (
            "POST",
            httpx.ConnectTimeout("slow"),
            exceptions.ServiceUnavailableError,
            "unavailable",
        ),
        (
            "POST",
            httpx.ReadTimeout("slow"),
            exceptions.OutcomeUnknownError,
            "unknown_outcome",
        ),
        (
            "POST",
            httpx.RemoteProtocolError("cut"),
            exceptions.OutcomeUnknownError,
            "unknown_outcome",
        ),
        ("GET", httpx.Response(429), HttpServiceUnavailable, "unavailable"),
        ("GET", httpx.Response(502), HttpServiceUnavailable, "unavailable"),
        ("GET", httpx.Response(504), HttpServiceUnavailable, "unavailable"),
        ("POST", httpx.Response(503), HttpServiceUnavailable, "unavailable"),
        ("POST", httpx.Response(502), HttpOutcomeUnknown, "unknown_outcome"),
        ("POST", httpx.Response(504), HttpOutcomeUnknown, "unknown_outcome"),
        ("GET", httpx.Response(404), HttpStatusError, "internal"),
        ("GET", httpx.Response(401), HttpStatusError, "internal"),
        ("POST", httpx.Response(422), HttpStatusError, "internal"),
        ("GET", httpx.Response(500), HttpStatusError, "internal"),
    ],
)
def test_every_failure_says_what_to_do_about_it(
    client: Any, method: str, answer: Answer, raised: type[Exception], kind: str
) -> None:
    """What `httpx` and a status say, in the framework's own errors: retry later, verify first, or
    this service's to fix — never told to whoever called it."""
    with pytest.raises(raised) as failed:
        client(Bank(answer), retry=None).request(method, "/accounts/7?token=secret")

    assert refined_failure_kind(failed.value) == kind
    assert "bank" in str(failed.value)
    assert f"{method} /accounts/7" in str(failed.value)
    assert "secret" not in str(failed.value)


def test_a_refusal_carries_what_the_service_answered(client: Any) -> None:
    bank = Bank(httpx.Response(404, json={"error": "no account 7"}))

    with pytest.raises(HttpStatusError) as refused:
        client(bank).get("/accounts/7")

    assert refused.value.status == 404
    assert refused.value.response.json() == {"error": "no account 7"}
    assert "no account 7" in str(refused.value)
    assert len(bank.received) == 1


def test_the_answers_are_httpx_s_own_when_the_adapter_reads_the_status(client: Any) -> None:
    bank = Bank(httpx.Response(404), httpx.Response(503), httpx.Response(503))
    opened = client(bank, raises_for_status=False, retry=Retry(attempts=2))

    assert opened.get("/accounts/7").status_code == 404
    assert opened.get("/accounts/7").status_code == 503
    assert len(bank.received) == 3


def test_it_waits_what_the_service_asks_for(client: Any, waited: list[float]) -> None:
    in_five_seconds = format_datetime(datetime.now(UTC) + timedelta(seconds=5), usegmt=True)
    bank = Bank(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(503, headers={"Retry-After": in_five_seconds}),
        httpx.Response(200),
    )

    client(bank, retry=Retry(attempts=3)).get("/accounts/7")

    assert waited[0] == 8  # the 7 asked for, and the first second of its own
    assert 5 <= waited[1] <= 7


def test_a_wait_longer_than_the_longest_is_the_caller_s_to_decide(
    client: Any, waited: list[float]
) -> None:
    bank = Bank(httpx.Response(429, headers={"Retry-After": "3600"}))

    with pytest.raises(HttpServiceUnavailable) as refused:
        client(bank).get("/accounts/7")

    assert refused.value.retry_after == timedelta(hours=1)
    assert waited == []


def test_a_500_is_sent_again_only_when_the_adapter_says_so(client: Any) -> None:
    once = Bank(httpx.Response(500))
    with pytest.raises(HttpStatusError):
        client(once).get("/accounts/7")
    assert len(once.received) == 1

    again = Bank(httpx.Response(500), httpx.Response(200))
    retry = Retry(on=RETRYABLE | {exceptions.FailureKind.INTERNAL})
    assert client(again, retry=retry).get("/accounts/7").status_code == 200


def test_retries_end_and_the_last_failure_is_raised(client: Any, waited: list[float]) -> None:
    bank = Bank(httpx.Response(503), httpx.ReadTimeout("slow"), httpx.Response(502))

    with pytest.raises(HttpServiceUnavailable) as failed:
        client(bank).get("/accounts/7")

    assert failed.value.status == 502
    assert len(bank.received) == 3


def test_an_open_circuit_answers_at_once_and_a_refusal_is_an_answer(
    client: Any, waited: list[float]
) -> None:
    bank = Bank(
        *[httpx.Response(404) for _ in range(3)],
        httpx.Response(503),
        httpx.ReadTimeout("slow"),
    )
    circuit = CircuitBreaker("bank", failures=2, store=InMemoryKeyValue())
    opened = client(bank, circuit_breaker=circuit, retry=Retry(attempts=5))

    for _ in range(3):
        with pytest.raises(HttpStatusError):
            opened.get("/accounts/7")
    with pytest.raises(CircuitOpen):
        opened.get("/accounts/7")

    assert len(bank.received) == 5  # the third try of the last call was never made


def test_a_call_never_outlives_the_deadline_of_the_one_it_is_made_in(
    client: Any, waited: list[float]
) -> None:
    bank = Bank(httpx.Response(503, headers={"Retry-After": "5"}), httpx.Response(200))
    opened = client(bank)

    with use_context().scoped({ContextKey.DEADLINE: time.time() + 2}):
        with pytest.raises(HttpServiceUnavailable):
            opened.get("/accounts/7")
    assert max(bank.received[0].extensions["timeout"].values()) <= 2
    assert waited == []

    with use_context().scoped({ContextKey.DEADLINE: time.time() - 1}):
        with pytest.raises(exceptions.ServiceUnavailableError):
            opened.get("/accounts/7")
    assert len(bank.received) == 1

    opened.get("/accounts/7")
    assert bank.received[1].extensions["timeout"]["read"] == 10


def test_a_url_without_a_scheme_is_the_developer_s() -> None:
    with HttpClient("bank") as opened:
        with pytest.raises(exceptions.ProgrammingError):
            opened.get("/accounts/7")


def test_a_loop_of_redirects_is_the_service_s_failure(client: Any) -> None:
    around = [httpx.Response(302, headers={"location": "/accounts/7"}) for _ in range(4)]
    opened = client(Bank(*around), follow_redirects=True, max_redirects=3)

    with pytest.raises(exceptions.ExternalServiceError) as failed:
        opened.get("/accounts/7")

    assert refined_failure_kind(failed.value) == "internal"


def test_a_refusal_is_read_whole_when_the_answer_is_streamed(client: Any) -> None:
    opened = client(
        Bank(httpx.Response(200, content=b"abc"), httpx.Response(404, text="gone"))
    )

    with opened.stream("GET", "/files/1") as answer:
        assert b"".join(answer.iter_bytes()) == b"abc"
    with pytest.raises(HttpStatusError, match="gone"):
        with opened.stream("GET", "/files/1"):
            raise AssertionError("a refusal opens no stream")


def test_a_dependency_down_is_the_use_case_s_unavailable(client: Any) -> None:
    """End to end: the adapter catches nothing, and the use case answers `unavailable`."""

    class QueryBalance(DataTransferObject):
        account: str

    accounts = UseFramework("http-client-accounts", log_after_execution=False)
    accounts.add_dependency("bank", client(Bank(httpx.ConnectError("refused")), retry=None))

    @accounts.feature(QueryBalance)
    class Balance(Feature):
        bank: HttpClient

        def execute(self, dto: QueryBalance) -> None:
            self.bank.get(f"/accounts/{dto.account}")

    with pytest.raises(exceptions.ServiceUnavailableError):
        accounts(QueryBalance(account="7"))
