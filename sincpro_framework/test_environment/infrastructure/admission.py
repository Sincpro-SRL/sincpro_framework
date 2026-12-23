"""`Admission`: who may call a test environment — decided once, before any operation: whoever presents
the token of `SINCPRO_TEST_TOKEN`, when the service declares one; anybody else is answered 401.
"""

import secrets
from typing import Any

from sincpro_framework.common.failures import Problem
from sincpro_framework.exceptions import FailureKind
from sincpro_framework.test_environment.infrastructure.configuration import (
    TEST_TOKEN_HEADER,
    TEST_TOKEN_VARIABLE,
)


class Admission:
    """An ASGI application in front of the environment's."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and self.token:
            presented = dict(scope["headers"]).get(TEST_TOKEN_HEADER.encode(), b"")
            if not secrets.compare_digest(presented, self.token.encode()):
                await self._refuse(send)
                return
        await self.app(scope, receive, send)

    async def _refuse(self, send: Any) -> None:
        refusal = Problem.for_kind(
            FailureKind.UNAUTHENTICATED,
            "TEST_TOKEN_REFUSED",
            f"this test environment asks for the service's {TEST_TOKEN_VARIABLE} in the "
            f"{TEST_TOKEN_HEADER} header",
        )
        await send(
            {
                "type": "http.response.start",
                "status": refusal.status,
                "headers": [(b"content-type", b"application/problem+json")],
            }
        )
        await send({"type": "http.response.body", "body": refusal.model_dump_json().encode()})
