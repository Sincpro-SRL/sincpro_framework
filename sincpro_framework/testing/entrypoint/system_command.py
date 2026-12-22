"""`run_on_system`: a command — a Playwright suite, a script — run while the processes of a system are up."""

import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence

from sincpro_framework.testing.adapters.service_process import ServiceProcess, end_group
from sincpro_framework.testing.entrypoint.system import OF_A_SYSTEM, TestSystem


def run_on_system(processes: Mapping[str, ServiceProcess], told: Sequence[str]) -> int:
    """The exit code of the command `told`, run while the system of `processes` is up: it finds
    each by `SINCPRO_TEST_ADDRESS__<NAME>`, its testing proxy by `SINCPRO_TEST_SERVICE__<NAME>`
    and its database by `SINCPRO_TEST_DATABASE__<NAME>`."""
    # A pipeline cancels a run with it: the services, in sessions of their own, would outlive it.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))
    # The system is the one started here: a service named by the caller would be emptied too.
    kept = {
        name: value for name, value in os.environ.items() if not name.startswith(OF_A_SYSTEM)
    }
    with TestSystem.start(processes) as system:
        command = subprocess.Popen(
            told, env={**kept, **system.declared}, start_new_session=True
        )
        try:
            return command.wait()
        finally:
            end_group(command)
