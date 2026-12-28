"""The ports a test run gives to the processes it starts, no other run's until it is over.

    ports = ReservedPorts()
    ports.reserve()   ->  20000
    ports.reserve()   ->  20001      what another run of this machine asks meanwhile is 20002
    ports.close()

Context: a process is told its port before it listens there, and until it does the port looks
free. Two things take it meanwhile: the operating system, which gives to every connection that
goes out one of the ports it also answers to "any free one", so these are below that range; and
another test run — the workers of pytest-xdist, two projects at once —, so each one is a file
locked while it is reserved. Every process of the machine sees that lock, and it ends with the
process that holds it, however it ends.
"""

import os
import socket
import tempfile
from pathlib import Path
from typing import IO

from sincpro_framework.test_environment.domain import exceptions

PORTS = range(20000, 30000)
"""Below the ports a system gives to outgoing connections (Linux from 32768, macOS and Windows from
49152) and those of a Kubernetes node (from 30000)."""


def _is_free(port: int) -> bool:
    """Nobody has `port`, on any address of this machine."""
    with socket.socket() as asked:
        try:
            asked.bind(("", port))
        except OSError:
            return False
    return True


class ReservedPorts:
    """The ports of one test run."""

    def __init__(self) -> None:
        self._locks: list[IO[str]] = []

    def reserve(self) -> int:
        """A port nobody has and no other run reserved, this one's until `close`."""
        import fcntl  # Windows has none, and starts no system of processes either

        folder = Path(tempfile.gettempdir()) / f"sincpro-test-ports-{os.getuid()}"
        folder.mkdir(exist_ok=True)
        for port in PORTS:
            lock = (folder / str(port)).open("w")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                continue
            if _is_free(port):
                self._locks.append(lock)
                return port
            lock.close()
        raise exceptions.ProgrammingError(
            f"no port is free from {PORTS.start} to {PORTS.stop - 1}: end the test runs that "
            f"are still there (each one's lock is in {folder})"
        )

    def close(self) -> None:
        """Let them all go."""
        while self._locks:
            self._locks.pop().close()
