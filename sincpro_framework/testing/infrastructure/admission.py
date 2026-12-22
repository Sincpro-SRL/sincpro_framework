"""`Admission`: who may call a testing proxy — decided once, before any operation.

1. The token of `SINCPRO_TEST_TOKEN`, when the service declares one     else 401
2. The run that holds the environment, when one does                    else 409
Each answer says which process gave it, so a client notices a second replica.
"""

import secrets
from typing import Any
from uuid import uuid4

from sincpro_framework.common.failures import Problem
from sincpro_framework.exceptions import FailureKind
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.holding import Hold
from sincpro_framework.testing.infrastructure.configuration import (
    INSTANCE_HEADER,
    TEST_RUN_HEADER,
    TEST_TOKEN_HEADER,
    TEST_TOKEN_VARIABLE,
)


class Admission:
    """An ASGI application in front of the proxy's."""

    def __init__(self, app: Any, token: str, hold: Hold) -> None:
        self.app = app
        self.token = token
        self.hold = hold
        self.instance = uuid4().hex

    def _refusal(self, headers: dict[bytes, bytes]) -> Problem | None:
        """Why a request with `headers` does not go through — `None` when it does."""
        presented = headers.get(TEST_TOKEN_HEADER.encode(), b"")
        if self.token and not secrets.compare_digest(presented, self.token.encode()):
            return Problem.for_kind(
                FailureKind.UNAUTHENTICATED,
                "TEST_TOKEN_REFUSED",
                f"this testing proxy asks for the service's {TEST_TOKEN_VARIABLE} in the "
                f"{TEST_TOKEN_HEADER} header",
            )
        try:
            self.hold.check(headers.get(TEST_RUN_HEADER.encode(), b"").decode("latin-1"))
        except exceptions.EnvironmentHeld as error:
            return Problem.for_kind(FailureKind.CONFLICT, "ENVIRONMENT_HELD", str(error))
        return None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        instance = (INSTANCE_HEADER.encode(), self.instance.encode())
        refusal = self._refusal(dict(scope["headers"]))
        if refusal is not None:
            started = {
                "type": "http.response.start",
                "status": refusal.status,
                "headers": [(b"content-type", b"application/problem+json"), instance],
            }
            await send(started)
            body = refusal.model_dump_json().encode()
            await send({"type": "http.response.body", "body": body})
            return

        async def saying_which(message: Any) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", ()), instance]
            await send(message)

        await self.app(scope, receive, saying_which)
