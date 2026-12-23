"""`ServiceProcess`: one process of a system under test — a service, a worker, a web application —,
started by the test run on ports nobody uses and stopped with it.

    ServiceProcess(
        "tests.services.members",                          python -m …: its test entrypoint
        {
            "MEMBERS_DATABASE": "{database}",              `database`, as written below
            "BILLING_ADDRESS": "{billing}",                where the process named billing answers
        },
        database="sqlite:///{folder}/members.sqlite3",     {folder}: this run's own, temporary
    )
    ServiceProcess(["npm", "run", "dev", "--", "--port", "{port}"], {"API": "{members}"}, folder="web")

A test entrypoint takes its two ports by itself: `TestEnvironmentServer(environment, "members").serve(app)`.
Any other process is told them with `{port}` and `{testing_port}`, wherever it reads them.

Context: a test of N services runs what production runs, each in its own process. Which ports, in
what order, how long to wait, whose log explains a failure and who is left running afterwards is
the same work in every project, so it is done here; `TestSystem.start` is its door. What a process
is told, it is told through its command and its environment, as a deployment tells it: a service
needs no code to be started by a test.
"""

import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from threading import Event, Lock
from typing import Any

from sincpro_framework.test_environment.adapters.server_databases import ServerDatabases
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.infrastructure.configuration import (
    APPLICATION_PORT_VARIABLE,
    TEST_ENVIRONMENT_PORT_VARIABLE,
)

HOST = "127.0.0.1"
STOPS_WITHIN = 10.0
"""How many seconds a process has to end once asked, before it is killed."""
GIVEN: set[int] = set()
"""The ports this run gave to a process."""
GIVING = Lock()
LINES_TOLD = 40
"""How many of the last lines of a log an error quotes."""
ERROR_LINE = re.compile(r"[\w.]*(Error|Exception)\b.*:")
"""The line that says what went wrong, quoted first: the SQL or the frames after it may fill the
rest."""


@dataclass
class ServiceProcess:
    """How one process of the system is started."""

    command: str | Sequence[str]
    """The Python module it runs — `python -m <it>`, this test run's Python: a test entrypoint
    unless it is told a `{port}` — or a command line, for what is written in any other language."""
    environment: Mapping[str, str] = field(default_factory=dict)
    """What it is told beside the variables of this test run; `HOSTNAME` is `127.0.0.1`, where the
    test looks for it, unless written here. Here and in the command, `{port}`, `{testing_port}`,
    `{database}`, `{folder}`, `{worker}` — the number of its system, from zero, when a suite
    runs on several —, `{<name>}` — another process's address — and `{<name>.testing}` — its
    test environment's — are replaced."""
    database: str = ""
    """The SQLAlchemy URL of its database, for the test to read and to empty. One with `{worker}` in its
    name is created on its PostgreSQL server, and dropped, with the system."""
    folder: str | Path = "."
    """Where it runs."""
    port: int = 0
    """The port its application answers on: any free one, unless something was built knowing it —
    a web whose build wrote down where its API is."""
    starts_within: timedelta = timedelta(seconds=60)
    """How long it has to listen on its ports."""


def _free_ports(count: int) -> list[int]:
    """`count` ports nobody listens on, all different, and none of another system of this run: a port
    let go is given again, and that one's process may not listen yet."""
    found: list[int] = []
    with GIVING, ExitStack() as held:
        while len(found) < count:
            one = held.enter_context(socket.socket())
            one.bind((HOST, 0))
            port = one.getsockname()[1]
            if port not in GIVEN:
                found.append(port)
        GIVEN.update(found)
    return found


def _listens(port: int) -> bool:
    try:
        socket.create_connection((HOST, port), timeout=1).close()
    except OSError:
        return False
    return True


def _signal_group(process: "subprocess.Popen[Any]", sent: signal.Signals) -> None:
    try:
        os.killpg(process.pid, sent)
    except (ProcessLookupError, PermissionError):
        pass  # none of them is left


def end_group(process: "subprocess.Popen[Any]") -> None:
    """End `process`, started in a session of its own, and every one it started; what does not end
    in time is killed."""
    _signal_group(process, signal.SIGTERM)
    try:
        process.wait(STOPS_WITHIN)
    except subprocess.TimeoutExpired:
        pass
    _signal_group(process, signal.SIGKILL)
    process.wait()


class RunningProcess:
    """One process of the system, from its start to its end."""

    def __init__(
        self,
        name: str,
        declared: ServiceProcess,
        folder: Path,
        ports: tuple[int, int],
        worker: int = 0,
        logs: Path | None = None,
    ) -> None:
        """`folder` is the run's: the log of the process is there, unless `logs` is another. `ports` are two free ones, for
        its application — unless it declares its own — and for its test environment. `name` is also part of a
        variable, `SINCPRO_TEST_ADDRESS__<NAME>`: one that would not read back is refused."""
        if not (name.isascii() and name.isidentifier() and name == name.lower()):
            raise exceptions.ProgrammingError(
                f"{name!r} names no process: write it in lower case, as shop or shop_worker"
            )
        self.name = name
        self.declared = declared
        free, self.testing_port = ports
        self.port = declared.port or free
        self.address = f"http://{HOST}:{self.port}"
        self.testing_address = f"http://{HOST}:{self.testing_port}"
        self.log_path = (logs or folder) / f"{name}.log"
        self.database = (
            declared.database.replace("{folder}", str(folder))
            .replace("{worker}", str(worker))
            .replace("{port}", str(self.port))
            .replace("{testing_port}", str(self.testing_port))
        )
        self._process: subprocess.Popen[bytes] | None = None
        python = isinstance(declared.command, str)
        self._command = (
            [sys.executable, "-m", declared.command] if python else [*declared.command]
        )
        written = " ".join([*self._command, *declared.environment.values()])
        takes_its_ports = python and "{port}" not in written
        self.has_test_environment = takes_its_ports or "{testing_port}" in written
        self._ports = [
            port
            for named, port in (
                ("{port}", self.port),
                ("{testing_port}", self.testing_port),
            )
            if named in written or (takes_its_ports and named == "{testing_port}")
        ]

    def _launch(self, known: Mapping[str, str]) -> None:
        """Start it, told `known` — each placeholder every process may name — and its own; it is
        not listening yet."""
        told = {
            **known,
            "{port}": str(self.port),
            "{testing_port}": str(self.testing_port),
            "{database}": self.database,
        }

        def filled(text: str) -> str:
            for placeholder, value in told.items():
                text = text.replace(placeholder, value)
            return text

        environment = {name: filled(one) for name, one in self.declared.environment.items()}
        with self.log_path.open("wb") as log:
            # A group of its own: `npm run dev` leaves its server behind when only npm is ended.
            self._process = subprocess.Popen(
                [filled(one) for one in self._command],
                cwd=self.declared.folder,
                env={
                    **os.environ,
                    # In a container it is the machine's name, and Next.js listens on it.
                    "HOSTNAME": HOST,
                    APPLICATION_PORT_VARIABLE: str(self.port),
                    TEST_ENVIRONMENT_PORT_VARIABLE: str(self.testing_port),
                    **environment,
                },
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def start(self, known: Mapping[str, str]) -> None:
        if self.declared.port and _listens(self.port):
            raise exceptions.ProgrammingError(
                f"{self.name} asks for port {self.port}, and something already listens there"
            )
        self._launch(known)

    def log(self) -> str:
        """What it has written so far."""
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def wait_until_it_listens(self, cancelled: Event) -> None:
        """Return once it listens on every port it was given — one given none, a worker, is taken
        as started —; refused with the end of its log when it ends before, or does not in time,
        and as soon as the run is `cancelled`.
        """
        assert self._process is not None
        deadline = time.monotonic() + self.declared.starts_within.total_seconds()
        waiting = list(self._ports)
        while True:
            if cancelled.is_set():
                raise exceptions.ProgrammingError(f"{self.name} was starting: the run ended")
            waiting = [port for port in waiting if not _listens(port)]
            ended = self._process.poll()
            if ended is None and not waiting:
                return
            if ended is not None or time.monotonic() > deadline:
                happened = (
                    f"ended with {ended}"
                    if ended is not None
                    else f"did not listen on {' and '.join(map(str, waiting))} within "
                    f"{self.declared.starts_within}"
                )
                lines = self.log().splitlines()
                errors = [line for line in lines if ERROR_LINE.match(line)]
                told = [*errors[-1:], *lines[-LINES_TOLD:]]
                raise exceptions.ProgrammingError(
                    f"{self.name} {happened}:\n" + "\n".join(told)
                )
            time.sleep(0.05)

    def stop(self) -> None:
        """End it and every process it started; one that does not end in time is killed."""
        if self._process is not None:
            end_group(self._process)
            self._process = None


class RunningProcesses:
    """Every process of a system: started together, each told where the others answer."""

    def __init__(
        self,
        declared: Mapping[str, ServiceProcess],
        folder: Path,
        worker: int = 0,
        logs: Path | None = None,
    ) -> None:
        fixed = {process.port for process in declared.values()}
        free = [
            port for port in _free_ports(2 * len(declared) + len(fixed)) if port not in fixed
        ]
        self.processes = {
            name: RunningProcess(
                name, process, folder, (free.pop(), free.pop()), worker, logs
            )
            for name, process in declared.items()
        }
        self._databases = ServerDatabases()
        self._known = {"{folder}": str(folder), "{worker}": str(worker)}
        for name, process in self.processes.items():
            self._known[f"{{{name}}}"] = process.address
            self._known[f"{{{name}.testing}}"] = process.testing_address

    def stop(self) -> None:
        """End them all, and take away the databases created for them."""
        for process in self.processes.values():
            process.stop()
        self._databases.close()

    def start(self, cancelled: Event) -> None:
        """Start them all, and return once all listen; when one does not, or the run is
        `cancelled` meanwhile, none is left — and `cancelled` is set: the whole run is over.
        """
        try:
            for process in self.processes.values():
                if "{worker}" in process.declared.database:
                    self._databases.create(process.database)
            for process in self.processes.values():
                process.start(self._known)
            for process in self.processes.values():
                process.wait_until_it_listens(cancelled)
        except BaseException:
            cancelled.set()  # the systems that start beside it need not wait for this one to end
            self.stop()
            raise
