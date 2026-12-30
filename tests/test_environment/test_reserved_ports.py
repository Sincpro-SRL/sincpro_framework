"""A process is told its port before it listens there: nobody else gets it meanwhile."""

import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import TestSystem
from sincpro_framework.test_environment.adapters.service_process import ServiceProcess
from sincpro_framework.test_environment.infrastructure import reserved_ports
from sincpro_framework.test_environment.infrastructure.reserved_ports import (
    PORTS,
    ReservedPorts,
)

ANOTHER_RUN = """
import sys
from sincpro_framework.test_environment.infrastructure import reserved_ports
reserved_ports._is_free = lambda port: True
ports = reserved_ports.ReservedPorts()
print(ports.reserve(), ports.reserve(), flush=True)
sys.stdin.read()
"""


def test_another_run_gets_other_ports_and_one_that_was_killed_leaves_none_reserved(
    tmp_path: Path, monkeypatch
):
    """Nobody listens on any of them yet: only the reservation tells them apart."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(reserved_ports, "_is_free", lambda port: True)
    ours, afterwards = ReservedPorts(), ReservedPorts()
    first, second, third, *_ = PORTS
    with subprocess.Popen(
        [sys.executable, "-c", ANOTHER_RUN],
        env={**os.environ, "TMPDIR": str(tmp_path)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as another:
        assert another.stdout is not None
        assert another.stdout.readline().split() == [str(first), str(second)]
        assert ours.reserve() == third
        another.kill()

    assert [afterwards.reserve(), afterwards.reserve()] == [first, second]
    ours.close()
    assert afterwards.reserve() == third
    afterwards.close()


def test_a_port_somebody_has_is_not_reserved():
    ports = ReservedPorts()
    with socket.create_server(("127.0.0.1", 0)) as somebody:
        assert not reserved_ports._is_free(somebody.getsockname()[1])
    assert reserved_ports._is_free(ports.reserve())
    ports.close()


def test_a_system_that_is_refused_leaves_no_folder(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    with pytest.raises(ProgrammingError, match="names no process"):
        TestSystem.start({"Not a name": ServiceProcess("anything")})

    assert not list(tmp_path.glob("sincpro-test-system-*"))
