"""`run_on_system`: a command — a Playwright suite, a script — run while the processes of a system are up."""

import json
import os
import signal
import subprocess
import sys
from collections.abc import Generator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from threading import Event

from sincpro_framework.test_environment.adapters.service_process import (
    ServiceProcess,
    end_group,
)
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.entrypoint.system import OF_A_SYSTEM, TestSystem

SYSTEMS_VARIABLE = "SINCPRO_TEST_SYSTEMS"
"""Every system of the run, as JSON: a list of what each declares, in the order of its number."""


@contextmanager
def _started(
    processes: Mapping[str, ServiceProcess], systems: int, logs: Path | None
) -> Generator[list[TestSystem]]:
    """So many systems of `processes`, started together. None is left when one does not start, nor
    when the run is cancelled, already started or not."""
    cancelled = Event()
    started: dict[int, TestSystem] = {}

    def start(number: int) -> None:
        written = None if logs is None else logs / str(number)
        started[number] = TestSystem.start(processes, number, cancelled, written)

    starting = ThreadPoolExecutor(systems)
    try:
        for one in as_completed(
            [starting.submit(start, number) for number in range(systems)]
        ):
            one.result()
        yield [started[number] for number in range(systems)]
    finally:
        cancelled.set()
        starting.shutdown()
        for system in started.values():
            system.close()


def run_on_system(
    processes: Mapping[str, ServiceProcess],
    told: Sequence[str],
    systems: int = 1,
    logs: Path | None = None,
) -> int:
    """The exit code of the command `told`, run while the system of `processes` is up: it finds
    each by `SINCPRO_TEST_ADDRESS__<NAME>`, its test environment by `SINCPRO_TEST_SERVICE__<NAME>`
    and its database by `SINCPRO_TEST_DATABASE__<NAME>`. With several `systems`, those are of the
    first one, and `SINCPRO_TEST_SYSTEMS` has every one: a worker of the suite takes that of its number.
    What each process writes is in `logs`, `<number of its system>/<name>.log`, while it runs and after.
    """
    for name, one in processes.items():
        if systems > 1 and one.port:
            raise exceptions.ProgrammingError(
                f"{name} asks for port {one.port}, and only one of {systems} systems can have it: "
                "leave its port free, and tell the others its address with {" + name + "}"
            )
    # A pipeline cancels a run with it: the services, in sessions of their own, would outlive it.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))
    # The system is the one started here: a service named by the caller would be emptied too.
    kept = {
        name: value for name, value in os.environ.items() if not name.startswith(OF_A_SYSTEM)
    }
    with _started(processes, systems, logs) as started:
        every_one = json.dumps([one.declared for one in started])
        command = subprocess.Popen(
            told,
            env={**kept, **started[0].declared, SYSTEMS_VARIABLE: every_one},
            start_new_session=True,
        )
        try:
            exit_code = command.wait()
            if exit_code and logs is not None:
                print(f"what each process wrote is in {logs.resolve()}", file=sys.stderr)
            return exit_code
        finally:
            end_group(command)
