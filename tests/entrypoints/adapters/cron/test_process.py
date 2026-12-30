"""`CronProcess`: the crons in a spawned process of their own, started and stopped from the
service's — and ended with it, however either of the two ends.

The child builds its own gateway from a module-level function — a bus cannot cross a process —
and writes to a file the parent watches.
"""

import multiprocessing
import os
import signal
import time
from datetime import timedelta
from pathlib import Path
from threading import Thread

import pytest

from sincpro_framework import exceptions
from sincpro_framework.entrypoints.adapters.cron import (
    Cron,
    CronGateway,
    CronProcess,
    Crons,
    Tick,
)
from tests.other_processes import PATIENCE_SECONDS, ended_by_itself

OUTPUT = "SINCPRO_CRON_TEST_OUTPUT"


def build_crons() -> CronGateway:
    """Runs in the child: everything the gateway needs is built here."""
    crons = Crons("cron-child")
    output = Path(os.environ[OUTPUT])

    @crons.cron(every=timedelta(milliseconds=20))
    class Mark(Cron):
        def run(self, tick: Tick) -> None:
            with output.open("a") as marks:
                marks.write(f"{os.getpid()}\n")

    return CronGateway([crons], look_every=timedelta(milliseconds=5))


def serve_until_killed() -> None:
    """A service with its crons beside it, in a process of its own: what a test may kill. It keeps
    nothing of what it started: the crons are its own for as long as it lives."""
    CronProcess(build_crons).start()
    signal.pause()


@pytest.fixture
def marks(tmp_path, monkeypatch) -> Path:
    """The file every run of the child writes its process in."""
    output = tmp_path / "marks.txt"
    output.touch()
    monkeypatch.setenv(OUTPUT, str(output))
    return output


def runs_in(marks: Path, more_than: int = 0) -> list[str]:
    """The process of every run so far, once there are more than `more_than` of them."""
    deadline = time.monotonic() + PATIENCE_SECONDS
    while len(marks.read_text().splitlines()) <= more_than and time.monotonic() < deadline:
        time.sleep(0.02)
    runs = marks.read_text().splitlines()
    assert len(runs) > more_than, "the crons do not run"
    return runs


def test_the_crons_run_in_their_own_process_until_stopped(marks):
    crons = CronProcess(build_crons).start()
    pids = set(runs_in(marks, more_than=1))
    crons.stop()

    assert str(os.getpid()) not in pids
    assert not crons.is_alive()


def test_crons_stopped_are_started_again_in_a_new_process(marks):
    crons = CronProcess(build_crons).start()
    first = runs_in(marks)
    crons.stop()

    crons.start()
    runs = runs_in(marks, more_than=len(marks.read_text().splitlines()))
    crons.stop()

    assert runs[-1] not in first


def test_crons_already_running_are_not_started_twice(marks):
    """Two children would run every tick twice, and `stop` would reach only one of them."""
    crons = CronProcess(build_crons).start()

    with pytest.raises(exceptions.ProgrammingError, match="already running"):
        crons.start()
    crons.stop()


def test_a_service_stops_although_its_crons_had_died(marks):
    """Out of memory, or killed by hand: the service that shuts down does not wait for them."""
    crons = CronProcess(build_crons).start()
    os.kill(int(runs_in(marks)[0]), signal.SIGKILL)

    stopping = Thread(target=crons.stop, daemon=True)
    stopping.start()
    stopping.join(PATIENCE_SECONDS)

    assert not stopping.is_alive()
    assert not crons.is_alive()


def test_ctrl_c_in_a_terminal_leaves_the_crons_to_their_service(marks):
    """The terminal signals every process it started: the crons go on until the service, which
    got the same Ctrl+C, stops them — a run in progress is not cut in the middle."""
    crons = CronProcess(build_crons).start()
    before = runs_in(marks)
    os.kill(int(before[0]), signal.SIGINT)

    after = runs_in(marks, more_than=len(before) + 5)
    crons.stop()

    assert set(after) == set(before)
    assert not crons.is_alive()


def test_a_service_killed_leaves_no_crons_behind(marks):
    """Nobody is left to stop them, and the service started again would run every tick twice."""
    service = multiprocessing.get_context("spawn").Process(target=serve_until_killed)
    service.start()
    try:
        crons = int(runs_in(marks)[0])
    finally:
        service.kill()
        service.join()

    assert ended_by_itself(crons)
