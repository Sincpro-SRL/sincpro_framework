"""`HttpClient`: an `httpx.Client` for one service this one depends on, that never waits forever,
never does a write twice, and fails with the framework's own errors.

    bank = HttpClient("bank", "https://api.bank.example")
    bank.get("/accounts/7").json()
    bank.post("/charges", json=charge, headers={"Idempotency-Key": charge.id})

Context: everything `httpx` has is here — `auth=`, `headers=`, `verify=`, `transport=`, `stream` —
because it is one; every call goes through `send`, and that is all it changes:

    a call ends          10 seconds unless `timeout=` says; never past the deadline of the call it
                         is made in (`ContextKey.DEADLINE`)
    a failure is one     `ServiceUnavailableError` — not reached, or no answer to a read;
    of the framework's   `OutcomeUnknownError` — a write sent, and no answer; `HttpStatusError` —
                         it answered a failure
    it is run again      as `retry` says, only when repeating cannot do it twice: a method that is
                         idempotent, a request with an `Idempotency-Key`, one that never left
    an outage is told    `circuit_breaker`, when given, stops the calls of a service that is down;
    apart                a refusal — a 404, a 422 — is an answer, and never opens it

At most `limits=httpx.Limits(max_connections=20)` calls run at once, and one that waits for its turn
longer than the timeout is unavailable: a slow service never takes every worker.
"""

import time
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from types import MappingProxyType
from typing import Any

from sincpro_framework.circuit_breaker import CircuitBreaker, CircuitOpen
from sincpro_framework.common.failures import (
    Retry,
    declared_retry_after,
    refined_failure_kind,
)
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.exceptions import FailureKind
from sincpro_framework.http_client import exceptions
from sincpro_framework.sincpro_logger import logger

HTTPX_MISSING = "httpx is not installed. Install with: pip install sincpro-framework[httpx]"

try:
    import httpx  # pyright: ignore[reportMissingImports]
except ImportError as error:  # pragma: no cover - depends on the installed extra
    raise ImportError(HTTPX_MISSING) from error

DEFAULT_TIMEOUT = 10.0
"""Seconds to connect, to send, to wait for each part of an answer and for a free connection."""
DEFAULT_RETRY = Retry(max_wait=timedelta(seconds=10), jitter=True)
"""3 attempts, none waiting over 10 seconds, spread so the replicas do not come back together."""

SAFE = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
"""The methods that change nothing (RFC 9110 §9.2.1): with no answer, there is nothing to verify."""
IDEMPOTENT = SAFE | {"PUT", "DELETE"}
"""The methods that leave the same state sent once or twice (RFC 9110 §9.2.2)."""
IDEMPOTENCY_KEY = "idempotency-key"
"""The header that makes any request safe to repeat: the service runs one key once."""

NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
"""The failures of a request that did not leave this process."""
NOT_ATTENDING: Mapping[int, type[exceptions.HttpStatusError]] = MappingProxyType(
    {
        429: exceptions.HttpServiceUnavailable,
        502: exceptions.HttpOutcomeUnknown,
        503: exceptions.HttpServiceUnavailable,
        504: exceptions.HttpOutcomeUnknown,
    }
)
"""The statuses that say the service is not attending, by what a write is left as — a gateway's 502
or 504 does not say whether the service got it. To a read they are all unavailable."""
SAID = 500
"""How many characters of a refusal's body its error tells."""


def _asked_to_wait(response: httpx.Response) -> timedelta | None:
    """What a `Retry-After` header asks: seconds, or the moment to come back at; `None` when there is
    none, or it reads as neither."""
    asked = response.headers.get("retry-after", "").strip()
    if asked.isdigit():
        return timedelta(seconds=int(asked))
    try:
        moment = parsedate_to_datetime(asked)
    except ValueError:
        return None
    moment = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return max(moment - datetime.now(UTC), timedelta(0))


class HttpClient(httpx.Client):
    """One service this one depends on, called over HTTP — see the module."""

    def __init__(
        self,
        service: str,
        base_url: str = "",
        retry: Retry | None = DEFAULT_RETRY,
        circuit_breaker: CircuitBreaker | None = None,
        raises_for_status: bool = True,
        **options: Any,
    ) -> None:
        """`service` is the name its failures say. `retry=None` never repeats a call.
        `raises_for_status=False` answers a refusal as `httpx` does, for an adapter that reads the
        status itself; the retries and the circuit are the same. `options` are `httpx.Client`'s own:
        `timeout`, `limits`, `auth`, `headers`, `verify`, `transport`, …"""
        super().__init__(base_url=base_url, **{"timeout": DEFAULT_TIMEOUT, **options})
        self.service = service
        self.retry = retry
        self.circuit_breaker = circuit_breaker
        self.raises_for_status = raises_for_status

    def _told(self, request: httpx.Request, what: str) -> str:
        """What an error says: the service, the call — never its query string, where a credential
        may ride — and what happened."""
        return f"{self.service}: {request.method} {request.url.path} {what}"

    def _refused(
        self, request: httpx.Request, response: httpx.Response
    ) -> exceptions.HttpStatusError | None:
        """The error an answer is, with the start of what it said; `None` for one that is no
        failure."""
        if response.status_code < 400:
            return None
        response.read()
        kind = NOT_ATTENDING.get(response.status_code, exceptions.HttpStatusError)
        if kind is exceptions.HttpOutcomeUnknown and request.method in SAFE:
            kind = exceptions.HttpServiceUnavailable
        message = self._told(
            request, f"answered {response.status_code}: {response.text[:SAID]}"
        )
        return kind(message, response, _asked_to_wait(response))

    def _try_once(self, request: httpx.Request, options: Mapping[str, Any]) -> httpx.Response:
        """One attempt, through the circuit: the answer, or what the framework calls its failure.

        1. Never sent, or a read nobody answered: `ServiceUnavailableError`.
        2. A write sent and not answered: `OutcomeUnknownError`.
        3. An answer nobody can follow — a loop of redirects, a body badly encoded —:
           `ExternalServiceError`.
        4. An answer that is a failure: `HttpStatusError` — inside the circuit when the service is
           the one that failed (429, or 500 and up), after it when it refused the request.
        Final: the answer.
        """
        with self.circuit_breaker or nullcontext():
            try:
                response = super().send(request, **options)
                refused = self._refused(request, response)
            except httpx.UnsupportedProtocol as error:
                raise exceptions.ProgrammingError(f"{self.service}: {error}") from error
            except httpx.TransportError as error:
                what = f"was not answered: {type(error).__name__}: {error}"
                if isinstance(error, NEVER_SENT) or request.method in SAFE:
                    raise exceptions.ServiceUnavailableError(
                        self._told(request, what)
                    ) from error
                raise exceptions.OutcomeUnknownError(self._told(request, what)) from error
            except httpx.RequestError as error:
                what = f"answered what cannot be followed: {type(error).__name__}: {error}"
                raise exceptions.ExternalServiceError(self._told(request, what)) from error
            if refused is not None and (refused.status == 429 or refused.status >= 500):
                raise refused
        if refused is not None:
            raise refused
        return response

    def _wait_before_retry(
        self,
        retry: Retry | None,
        request: httpx.Request,
        error: Exception,
        attempt: int,
        deadline: float | None,
    ) -> timedelta | None:
        """How long to wait before sending `request` again after `error`; `None` to give up.

        1. No retry left, an open circuit, or a caller that stopped waiting.
        2. A request that cannot be repeated: it left this process, its method is not idempotent
           and it carries no `Idempotency-Key`.
        3. A failure of a kind that is not retried — an outcome nobody knows is, for a request
           that may be repeated.
        4. A wait longer than `retry.max_wait` was asked for, or one that passes the deadline: the
           caller is told now, with what the service asked.
        Final: the wait.
        """
        if retry is None or attempt >= retry.attempts or isinstance(error, CircuitOpen):
            return None
        if use_context().cancelled:
            return None
        never_sent = isinstance(error.__cause__, NEVER_SENT)
        repeatable = request.method in IDEMPOTENT or IDEMPOTENCY_KEY in request.headers
        if not never_sent and not repeatable:
            return None
        kind = refined_failure_kind(error)
        if kind not in retry.on and kind != FailureKind.UNKNOWN_OUTCOME:
            return None
        asked = declared_retry_after(error)
        if asked is not None and asked > retry.max_wait:
            return None
        wait = retry.wait_before(attempt, asked)
        if deadline is not None and time.time() + wait.total_seconds() >= deadline:
            return None
        return wait

    def _until(self, request: httpx.Request, deadline: float) -> dict[str, Any]:
        """The request's extensions with every timeout cut to the time left — or
        `ServiceUnavailableError`, and nothing is sent, when none is."""
        left = deadline - time.time()
        if left <= 0:
            raise exceptions.ServiceUnavailableError(
                self._told(request, "was not sent: whoever asked stopped waiting")
            )
        limits = request.extensions.get("timeout") or {}
        bounded = {
            phase: left if limits.get(phase) is None else min(limits[phase], left)
            for phase in ("connect", "read", "write", "pool")
        }
        return {**request.extensions, "timeout": bounded}

    def send(self, request: httpx.Request, **options: Any) -> httpx.Response:
        """Every call of the client, whatever method made it (`httpx.Client.send`).

        1. A body that is a stream is read once, so it is sent once.
        2. Its timeouts cut to the deadline of the call it is made in, when there is one.
        3. One attempt, through the circuit (`_try_once`).
        4. A failure worth it is run again after its wait (`_wait_before_retry`), logged.
        Final: the answer — or the last failure, raised; a refusal answered as it is with
        `raises_for_status=False`.
        """
        deadline = use_context().get(ContextKey.DEADLINE)
        extensions = request.extensions
        retry = self.retry if isinstance(request.stream, httpx.ByteStream) else None
        attempt = 1
        while True:
            if deadline is not None:
                request.extensions = extensions
                request.extensions = self._until(request, deadline)
            try:
                return self._try_once(request, options)
            except exceptions.ExternalServiceError as error:
                wait = self._wait_before_retry(retry, request, error, attempt, deadline)
                if wait is None:
                    if isinstance(error, exceptions.HttpStatusError) and (
                        not self.raises_for_status
                    ):
                        return error.response
                    raise
                logger.warning(
                    f"{error} — attempt {attempt + 1} in {wait.total_seconds():.1f}s",
                    dependency=self.service,
                    attempt=attempt,
                )
            time.sleep(wait.total_seconds())
            attempt += 1
