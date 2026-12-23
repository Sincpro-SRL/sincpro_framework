"""`NetworkIsolation`: the machines a test run may reach; any other is refused, and fails the test.

Context: a dependency nobody patched reaches the real bank, and the test passes while the bank answers. It
is refused as the connection is opened, whatever library opens it, and the test says where it was going — even
when the application handles the error. What does not open its connections in Python — libpq, gRPC — is
not seen.
"""

import ipaddress
import socket
import threading
from collections.abc import Callable
from typing import Any

from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage


class HostNotAllowed(ConnectionError):
    """A test run was going to a machine its environment does not allow."""


def _is_this_machine(host: str) -> bool:
    if host in ("", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.partition("%")[0]).is_loopback
    except ValueError:
        return False


class NetworkIsolation:
    """What the test runs of one environment may reach, in this process."""

    def __init__(
        self,
        allowed_hosts: frozenset[str] | None,
        storage: TestRunStorage,
        current_test_run: Callable[[], str],
    ) -> None:
        """`allowed_hosts` beside this machine; `None` allows every one."""
        self.allowed_hosts = allowed_hosts
        self.storage = storage
        self.current_test_run = current_test_run
        self._lock = threading.Lock()
        self._names: dict[str, str] = {}
        """The name each address was found by."""
        self._before: tuple[Any, Any, Any] | None = None

    def _verify(self, host: Any) -> None:
        named = self._names.get(str(host), str(host))
        if _is_this_machine(named) or _is_this_machine(str(host)):
            return
        if self.allowed_hosts is None or {named, str(host)} & self.allowed_hosts:
            return
        test_run_id = self.current_test_run()
        if not test_run_id:
            return
        problem = (
            f"the test went to {named}, which is not in allowed_hosts: apply a monkey patch to the "
            "dependency that calls it"
        )
        if problem not in self.storage.problems(test_run_id):
            self.storage.add_problem(test_run_id, problem)
        raise HostNotAllowed(problem)

    def start(self) -> None:
        """Watch every connection this process opens; nothing when every machine is allowed."""
        if self.allowed_hosts is None or self._before is not None:
            return
        connect, connect_ex, find = (
            socket.socket.connect,
            socket.socket.connect_ex,
            socket.getaddrinfo,
        )
        self._before = (connect, connect_ex, find)

        def verified(opened: socket.socket, address: Any) -> None:
            if opened.family in (socket.AF_INET, socket.AF_INET6):
                self._verify(address[0])

        def connecting(opened: socket.socket, address: Any) -> None:
            verified(opened, address)
            connect(opened, address)

        def connecting_ex(opened: socket.socket, address: Any) -> int:
            verified(opened, address)
            return connect_ex(opened, address)

        def finding(host: Any, *given: Any, **named: Any) -> Any:
            name = host.decode() if isinstance(host, bytes) else host
            if name is not None:
                self._verify(name)
            found = find(host, *given, **named)
            if name is not None:
                with self._lock:
                    self._names |= {
                        str(one[4][0]): name for one in found if one[4][0] != name
                    }
            return found

        socket.socket.connect = connecting  # type: ignore[method-assign]
        socket.socket.connect_ex = connecting_ex  # type: ignore[method-assign]
        socket.getaddrinfo = finding

    def stop(self) -> None:
        """Every connection as it was."""
        if self._before is None:
            return
        (
            socket.socket.connect,  # type: ignore[method-assign]
            socket.socket.connect_ex,  # type: ignore[method-assign]
            socket.getaddrinfo,
        ) = self._before
        self._before = None
