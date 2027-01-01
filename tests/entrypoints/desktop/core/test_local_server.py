"""The server of a program on its own machine, and the window that keeps its connections."""

from sincpro_framework.entrypoints.desktop.core.adapters.local_server import LocalServer

A_WINDOW_KEEPS_A_CONNECTION = 300
"""Seconds: what Chrome's engine does, the longest of them."""


async def application(_scope, _receive, _send):
    """Nothing is asked of it."""


def test_a_connection_nobody_uses_outlives_the_window_that_keeps_it():
    """Closed first by the server, it may take the next request with it: a save that never arrived (#574)."""
    server = LocalServer(application)
    try:
        assert server._server.config.timeout_keep_alive > A_WINDOW_KEEPS_A_CONNECTION
    finally:
        server._socket.close()
