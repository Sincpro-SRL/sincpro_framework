"""The web server of a product, for this machine alone."""

import socket
import sys
from threading import Thread
from typing import Any

from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.contract import Failed, FailureCode

try:
    import uvicorn
except ImportError as error:
    raise ImportError(
        "uvicorn is not installed. Install with: pip install sincpro-framework[desktop]"
    ) from error

ADDRESS = "127.0.0.1"
TIME_TO_FINISH = 5
"""Seconds that what is being answered has, once the server is asked to end."""
A_CONNECTION_IS_KEPT = 900
"""Seconds that one nobody uses stays open: longer than a window keeps it. Whoever closes first decides,
and the server does it with the next request already in its hands, unread: a save was lost."""


def _bound(port: int) -> socket.socket:
    """A socket that owns `port` of this machine; 0 is any free one."""
    bound = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # On Windows the option of POSIX lets two programs own one port; this one lets only the first.
    if sys.platform == "win32":
        bound.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        bound.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        bound.bind((ADDRESS, port))
    except OSError:
        bound.close()
        raise
    return bound


def free_port() -> int:
    """A port nobody has now, for a program that will open it itself."""
    with _bound(0) as reserved:
        return reserved.getsockname()[1]


class LocalServer:
    """One ASGI application on `127.0.0.1`, answered from a thread of its own.

    server = LocalServer(app, port=57195)
    server.open()
    server.port     ->  57195, or another when somebody has that one
    server.close()
    """

    def __init__(self, app: Any, port: int | None = None) -> None:
        """The port is owned from here on, so nobody takes it before `open`."""
        try:
            self._socket = _bound(port or 0)
        except OSError:
            self._socket = _bound(0)
        self.port: int = self._socket.getsockname()[1]
        self._server = uvicorn.Server(
            uvicorn.Config(
                app,
                log_config=None,
                access_log=False,
                server_header=False,
                timeout_graceful_shutdown=TIME_TO_FINISH,
                timeout_keep_alive=A_CONNECTION_IS_KEPT,
            )
        )
        self._thread = Thread(
            target=self._server.run, args=([self._socket],), name="server", daemon=True
        )

    def open(self) -> None:
        """Return once it answers; refused when the application did not start."""
        self._thread.start()
        while not self._server.started:
            self._thread.join(0.01)
            if not self._thread.is_alive():
                raise exceptions.StartRefused(
                    Failed(
                        code=FailureCode.COULD_NOT_START,
                        message="the API did not start: the log says why",
                    )
                )

    def close(self) -> None:
        """Answer nothing new, let what is in course finish, and return."""
        self._server.should_exit = True
        self._thread.join()
