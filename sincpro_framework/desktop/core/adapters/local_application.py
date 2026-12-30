"""What the backend answers: the project's API behind the key of this start, and its screens.

    GET /start/{key}    the browser gets the key in a cookie, and goes to the screens
    /api/…              the project's own application, for who brings the cookie
    /…                  the files of the screens

Context: any program of the machine, and any page open in the person's browser, can reach a port of
127.0.0.1. The key is what they do not have. The screens are files with no data and ask for nothing.
"""

import hashlib
import secrets
from pathlib import Path

from sincpro_framework.observability.http import http_middleware

try:
    from starlette.exceptions import HTTPException
    from starlette.middleware.trustedhost import TrustedHostMiddleware
    from starlette.requests import HTTPConnection
    from starlette.responses import (
        JSONResponse,
        PlainTextResponse,
        RedirectResponse,
        Response,
    )
    from starlette.staticfiles import StaticFiles
    from starlette.types import ASGIApp, Receive, Scope, Send
    from starlette.websockets import WebSocketClose
except ImportError as error:
    raise ImportError(
        "Starlette is not installed. Install with: pip install sincpro-framework[desktop]"
    ) from error

API, START = "/api", "/start/"
EMBEDDED = "frame-src 'self' blob: data:"
"""What a screen may show inside of itself: its own pages, and a document it made.

Context: macOS and Linux ask the window about every frame as if the whole page went there, and what is
of outside opens in the person's browser: a map inside of a screen would open it by itself."""


def _cookie_of(key: str | None) -> str:
    """The name of the cookie that carries `key`.

    Context: a cookie belongs to 127.0.0.1 whatever the port, so another product must not replace
    this one. It comes from the key because a backend that ended by itself is started again with the
    same one, and the screens that are open go on.
    """
    return f"desktop_{hashlib.sha256((key or '').encode()).hexdigest()[:8]}"


class Screens(StaticFiles):
    """The files the frontend's build made, and its first page for every address that is a screen.

    Context: `no-cache` makes the browser ask for each file again, which costs nothing on the same
    machine. Without it, a page of the version before could be shown after an update.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        """The file at `path`; `/sales/7` is no file, it is a screen, and the first page draws it."""
        try:
            answer = await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or Path(path).suffix:
                return PlainTextResponse(error.detail, error.status_code)
            answer = await super().get_response("index.html", scope)
        answer.headers["Cache-Control"] = "no-cache"
        answer.headers["Content-Security-Policy"] = EMBEDDED
        return answer


class LocalApplication:
    """The ASGI application of a product on one machine."""

    def __init__(self, api: ASGIApp, screens: Path | str | None, key: str | None) -> None:
        """`screens` is the folder of the built ones, or the address of the server that serves them
        while they are developed. With no `key` it answers to anybody, by any name."""
        self.api = api
        self.key = key
        self.first_page: str = screens if isinstance(screens, str) else "/"
        self.cookie: str = _cookie_of(key)
        self._screens: ASGIApp | None = (
            Screens(directory=screens, html=True) if isinstance(screens, Path) else None
        )
        self._logged_api = http_middleware(self._guarded_api)
        # A page of the internet can make its name resolve to 127.0.0.1, but not change the `Host`.
        hosts = ["*"] if key is None else ["127.0.0.1", "localhost"]
        self._answer_here = TrustedHostMiddleware(self._answer, hosts)

    async def _guarded_api(self, scope: Scope, receive: Receive, send: Send) -> None:
        """The project's application, for who brings the key; it reads its own addresses."""
        brought = HTTPConnection(scope).cookies.get(self.cookie, "")
        if self.key is None or secrets.compare_digest(brought.encode(), self.key.encode()):
            await self.api({**scope, "root_path": API}, receive, send)
            return
        refusal = JSONResponse(
            {
                "type": "about:blank",
                "title": "Only the window of this program can ask for this",
                "status": 403,
            },
            status_code=403,
            media_type="application/problem+json",
        )
        answer = WebSocketClose(1008) if scope["type"] == "websocket" else refusal
        await answer(scope, receive, send)

    def _first_answer(self, given: str) -> Response:
        """The first address the window opens: the cookie, and the way to the screens."""
        if self.key is None or not secrets.compare_digest(given.encode(), self.key.encode()):
            return PlainTextResponse("This address was of another start.", 403)
        answer = RedirectResponse(self.first_page, 303)
        answer.set_cookie(self.cookie, self.key, path="/", httponly=True, samesite="strict")
        return answer

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope["path"]
        if path == API or path.startswith(f"{API}/"):
            await self._logged_api(scope, receive, send)
        elif scope["type"] == "websocket":
            await WebSocketClose(1008)(scope, receive, send)
        elif path.startswith(START):
            await self._first_answer(path.removeprefix(START))(scope, receive, send)
        elif self._screens is not None:
            await self._screens(scope, receive, send)
        else:
            await PlainTextResponse("There are no screens here.", 404)(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer one request. The start and the end of the server are the project's."""
        answer = self.api if scope["type"] == "lifespan" else self._answer_here
        await answer(scope, receive, send)
