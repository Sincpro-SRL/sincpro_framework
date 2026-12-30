"""The processes of a system as a test run starts them: told where each other answers, waited for,
explained by their own log when they do not start, and never left running."""

import json
import os
import socket
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from sincpro_framework import exceptions
from sincpro_framework.test_environment import TestSystem
from sincpro_framework.test_environment.__main__ import main
from sincpro_framework.test_environment.adapters.service_process import (
    RunningProcesses,
    ServiceProcess,
)

ROOT = Path(__file__).resolve().parents[2]
SERVER = "import http.server, os, sys; print('serving', flush=True); "
SERVES = (
    SERVER + "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), "
    "http.server.SimpleHTTPRequestHandler).serve_forever()"
)


def python(code: str, *arguments: str) -> list[str]:
    return [sys.executable, "-c", code, *arguments]


def is_running(process: int) -> bool:
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_process_is_told_where_the_others_answer_and_its_log_is_read(tmp_path):
    (tmp_path / "hello.txt").write_text("hello")
    tells = "import os; print(os.environ['WEB'], os.environ['WEB_TESTING'], os.environ['DATABASE'])"
    worker = python(f"{tells}; import time; print('end', flush=True); time.sleep(60)")

    with TestSystem.start(
        {
            "web": ServiceProcess(python(SERVES, "{port}"), folder=tmp_path),
            "worker": ServiceProcess(
                worker,
                {
                    "WEB": "{web}",
                    "WEB_TESTING": "{web.testing}",
                    "DATABASE": "{database}",
                },
                database="sqlite:///{folder}/worker.sqlite3",
            ),
        }
    ) as system:
        address = system.addresses["web"]
        assert httpx.get(f"{address}/hello.txt").text == "hello"
        while "end" not in (told := system.log("worker")):
            time.sleep(0.05)
        web, web_testing, database = told.split()[:3]
        assert web == address != web_testing
        assert database == str(system.databases["worker"].engine.url)
        assert system.environments == {}
        with pytest.raises(exceptions.ProgrammingError, match="no process"):
            system.log("billing")

    with pytest.raises(httpx.ConnectError):
        httpx.get(address)


def test_a_web_server_listens_where_the_test_looks_for_it_not_on_the_machines_name(
    monkeypatch,
):
    """A container names itself in `HOSTNAME`, and Next.js, among others, listens on it."""
    monkeypatch.setenv("HOSTNAME", "ci-runner")
    tells = python(
        "import os, time; print(os.environ['HOSTNAME'], flush=True); time.sleep(60)"
    )

    with TestSystem.start(
        {
            "web": ServiceProcess(tells),
            "told": ServiceProcess(tells, {"HOSTNAME": "0.0.0.0"}),
        }
    ) as system:
        for name, listens_on in {"web": "127.0.0.1", "told": "0.0.0.0"}.items():
            while not system.log(name).endswith("\n"):
                time.sleep(0.05)
            assert system.log(name).strip() == listens_on


@pytest.mark.parametrize(
    ("code", "happened"),
    [
        (
            "raise RuntimeError('no DATABASE_URL')",
            "broken ended with 1:(?s:.*)no DATABASE_URL",
        ),
        ("import time; print('compiling', flush=True); time.sleep(60)", "did not listen on"),
    ],
)
def test_one_that_does_not_start_is_told_with_its_log_and_leaves_none_running(
    tmp_path, code, happened
):
    pid = tmp_path / "pid"
    beside = python(f"import os; open({str(pid)!r}, 'w').write(str(os.getpid())); " + SERVES)

    with pytest.raises(exceptions.ProgrammingError, match=happened):
        TestSystem.start(
            {
                "beside": ServiceProcess([*beside, "{port}"]),
                "broken": ServiceProcess(
                    python(code, "{port}"), starts_within=timedelta(seconds=3)
                ),
            }
        )

    assert not is_running(int(pid.read_text()))


def test_what_a_process_started_ends_with_it(tmp_path):
    """`npm run dev` starts the server and waits for it: ending npm alone would leave it."""
    child = tmp_path / "child"
    starts_another = (
        "import subprocess, sys; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(child)!r}, 'w').write(str(child.pid)); "
    )
    with TestSystem.start({"web": ServiceProcess(python(starts_another + SERVES, "{port}"))}):
        started = int(child.read_text())
        assert is_running(started)

    deadline = time.monotonic() + 5
    while is_running(started) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not is_running(started)


def test_nothing_is_started_where_no_test_target_is_declared(monkeypatch):
    monkeypatch.delenv("SINCPRO_TEST_TARGET")

    with pytest.raises(exceptions.ProgrammingError, match="SINCPRO_TEST_TARGET is not set"):
        TestSystem.start({"web": ServiceProcess(python("raise SystemExit(3)"))})


def test_a_process_answers_on_the_port_it_asks_for_or_says_who_has_it():
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
        web = ServiceProcess(python(SERVES, "{port}"), port=port)
        with pytest.raises(exceptions.ProgrammingError, match=f"web asks for port {port}"):
            TestSystem.start({"web": web})

    with TestSystem.start({"web": web}) as system:
        assert system.addresses["web"] == f"http://127.0.0.1:{port}"


def test_what_went_wrong_is_told_before_a_long_log(tmp_path):
    code = "raise RuntimeError('no such table: member\\n' + 'column\\n' * 200)"

    with pytest.raises(exceptions.ProgrammingError, match="no such table: member"):
        TestSystem.start({"broken": ServiceProcess(python(code, "{port}"))})


def test_any_command_runs_on_a_system_and_its_exit_code_is_the_runs(tmp_path, monkeypatch):
    """What a Playwright suite, in another language, is run with."""
    (tmp_path / "processes_of_the_web.py").write_text(
        "from sincpro_framework.test_environment.adapters.service_process import ServiceProcess\n"
        f"processes = {{'web': ServiceProcess({python(SERVES, '{port}')!r})}}\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    asks = (
        "import os, sys, urllib.request; "
        "urllib.request.urlopen(os.environ['SINCPRO_TEST_ADDRESS__WEB']); sys.exit(7)"
    )

    assert main(["run", "processes_of_the_web:processes", "--", *python(asks)]) == 7


def test_a_run_that_is_cancelled_leaves_no_service_running(tmp_path):
    pid, ready = tmp_path / "pid", tmp_path / "ready"
    web = python(f"import os; open({str(pid)!r}, 'w').write(str(os.getpid())); " + SERVES)
    (tmp_path / "cancelled_system.py").write_text(
        "from sincpro_framework.test_environment.adapters.service_process import ServiceProcess\n"
        f"processes = {{'web': ServiceProcess({[*web, '{port}']!r})}}\n"
    )
    worker = tmp_path / "worker"
    starts_a_worker = (
        "import subprocess, sys; "
        "worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(worker)!r}, 'w').write(str(worker.pid)); "
        f"open({str(ready)!r}, 'w').close(); worker.wait()"
    )
    run = subprocess.Popen(
        [
            *[sys.executable, "-m", "sincpro_framework.test_environment", "run"],
            *["cancelled_system:processes", "--", *python(starts_a_worker)],
        ],
        env={**os.environ, "PYTHONPATH": f"{tmp_path}:{ROOT}"},
    )
    while not ready.exists():
        assert run.poll() is None
        time.sleep(0.05)

    run.terminate()

    assert run.wait(15) == 143
    assert not is_running(int(pid.read_text()))
    assert not is_running(int(worker.read_text()))


@pytest.mark.parametrize("name", ["Web-Shop", "straße"])
def test_a_name_that_no_variable_would_read_back_is_refused(name):
    with pytest.raises(exceptions.ProgrammingError, match="write it in lower case"):
        TestSystem.start({name: ServiceProcess(python(SERVES, "{port}"))})


def test_no_two_processes_of_a_system_are_given_one_port(tmp_path):
    declared = {f"service_{number}": ServiceProcess("tests") for number in range(150)}
    declared["web"] = ServiceProcess("tests", port=3000, database="postgresql://a:{port}/b")

    processes = RunningProcesses(declared, tmp_path).processes.values()

    ports = [port for one in processes for port in (one.port, one.testing_port)]
    assert len(set(ports)) == len(ports) == 302
    assert list(processes)[-1].database == "postgresql://a:3000/b"


def test_a_run_hands_on_only_the_services_it_started(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(tmp_path)
    (tmp_path / "one_web.py").write_text(
        "from sincpro_framework.test_environment.adapters.service_process import ServiceProcess\n"
        f"processes = {{'web': ServiceProcess({[*python(SERVES), '{port}']!r})}}\n"
    )
    monkeypatch.setenv("SINCPRO_TEST_SERVICE__SOMEBODY_ELSES", "http://127.0.0.1:1")
    told = tmp_path / "told.json"
    writes = f"import json, os; json.dump(dict(os.environ), open({str(told)!r}, 'w'))"

    assert main(["run", "one_web:processes", "--", *python(writes)]) == 0

    environment = json.loads(told.read_text())
    assert "SINCPRO_TEST_SERVICE__SOMEBODY_ELSES" not in environment
    assert environment["SINCPRO_TEST_ADDRESS__WEB"].startswith("http://127.0.0.1:")
