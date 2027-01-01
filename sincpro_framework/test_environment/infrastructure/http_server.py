"""An ASGI application served from a thread of this process, on a port of its own.

    server = ThreadedHttpServer(app, "127.0.0.1", 9900)
    server.start()       returns once it answers; OSError when the port is taken
    server.address       "http://127.0.0.1:9900"
    server.stop()

Context: uvicorn runs its own event loop in that thread, so what the process does meanwhile — a
worker, a cron, a gRPC server, another web server — neither waits for it nor lends it its loop. The
port is bound by the caller's thread: a second process on the same port fails where it is
started, instead of in a thread nobody looks at.
"""

import socket
import threading
import time
from typing import Any

STARTS_WITHIN = 30.0
"""How many seconds the server has to answer."""
REQUESTS_END_WITHIN = 5
"""How many seconds the requests in play have when it stops: one may be waiting for minutes."""
A_CONNECTION_IS_KEPT = 900
"""How many seconds one nobody uses stays open: longer than who calls keeps it — a proxy, a minute.
Closed first by the server it takes with it the request that was coming through, and a test fails once
in a while."""


class ThreadedHttpServer:
    """One application on one port, from start to stop."""

    def __init__(self, app: Any, host: str, port: int) -> None:
        self.app = app
        self.host = host
        self.port = port
        """The port asked for; the one it was given once it started, when it asked for `0`."""
        self._server: Any = None
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> str:
        """Where a process of this machine reaches it."""
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return f"http://{host}:{self.port}"

    def start(self) -> None:
        """Serve, and return once it answers; raises what kept it from starting."""
        import uvicorn

        listening = socket.create_server((self.host, self.port))
        self.port: int = listening.getsockname()[1]
        # Its logging is the service's: uvicorn configures none.
        configuration = uvicorn.Config(
            self.app,
            log_config=None,
            access_log=False,
            timeout_graceful_shutdown=REQUESTS_END_WITHIN,
            timeout_keep_alive=A_CONNECTION_IS_KEPT,
        )
        self._server = uvicorn.Server(configuration)
        failures: list[BaseException] = []

        def serve() -> None:
            try:
                self._server.run(sockets=[listening])
            except BaseException as error:
                failures.append(error)

        self._thread = threading.Thread(target=serve, name="test-environment", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + STARTS_WITHIN
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                listening.close()
                raise RuntimeError(
                    f"nothing answers at {self.address}: the server did not start"
                ) from (failures[0] if failures else None)
            time.sleep(0.01)

    def stop(self) -> None:
        """Stop serving; the port is free when it returns. Raises when the server does not end."""
        if self._server is None or self._thread is None:
            return
        self._server.should_exit = True
        self._thread.join(STARTS_WITHIN)
        if self._thread.is_alive():
            raise RuntimeError(f"the server at {self.address} did not stop")
        self._server = self._thread = None
