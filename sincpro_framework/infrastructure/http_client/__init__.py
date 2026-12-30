"""An HTTP client for each service this one depends on — `[httpx]`.

    from sincpro_framework.infrastructure.http_client import HttpClient

    bank = HttpClient("bank", "https://api.bank.example", circuit_breaker=CircuitBreaker("bank"))
    accounts.add_dependency("bank", BankClient(bank))

An `httpx.Client` whose calls always end, whose failures are the framework's, and that repeats a
call only when that cannot do it twice.

    http_client.py   HttpClient
    exceptions.py    HttpStatusError, HttpServiceUnavailable, HttpOutcomeUnknown
"""

from sincpro_framework.infrastructure.http_client.exceptions import (
    HttpOutcomeUnknown,
    HttpServiceUnavailable,
    HttpStatusError,
)
from sincpro_framework.infrastructure.http_client.http_client import HttpClient

__all__ = ["HttpClient", "HttpOutcomeUnknown", "HttpServiceUnavailable", "HttpStatusError"]
