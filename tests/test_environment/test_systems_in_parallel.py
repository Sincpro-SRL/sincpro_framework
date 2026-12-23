"""One whole system for each worker of a suite: what one test empties is no other's."""

import json
import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from threading import Event

import pytest
from sqlalchemy import create_engine, make_url, text

from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import ServiceProcess
from sincpro_framework.test_environment.__main__ import main
from sincpro_framework.test_environment.adapters.server_databases import ServerDatabases
from sincpro_framework.test_environment.adapters.service_process import RunningProcesses

SERVES = (
    "import http.server, os, sys\n"
    "class Tells(http.server.BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        self.send_response(200); self.end_headers()\n"
    "        self.wfile.write((os.environ['NUMBER'] + ' ' + os.environ['DATABASE']).encode())\n"
    "    def log_message(self, *told): pass\n"
    "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), Tells).serve_forever()\n"
)
web = ServiceProcess(
    [sys.executable, "-c", SERVES, "{port}"],
    {"NUMBER": "{worker}", "DATABASE": "{database}"},
    database="sqlite:///{folder}/shop_{worker}.db",
)
processes = {"web": web}
fixed = {"web": ServiceProcess([sys.executable, "-c", SERVES, "{port}"], port=8123)}
speaking: dict[str, ServiceProcess] = {}
HERE = "tests.test_environment.test_systems_in_parallel"
ASKS_EVERY_ONE = """
import json, os, sys, urllib.request
systems = json.loads(os.environ["SINCPRO_TEST_SYSTEMS"])
answers = [urllib.request.urlopen(one["SINCPRO_TEST_ADDRESS__WEB"]).read().decode() for one in systems]
first = os.environ["SINCPRO_TEST_ADDRESS__WEB"] == systems[0]["SINCPRO_TEST_ADDRESS__WEB"]
json.dump({"answers": answers, "first": first}, open(sys.argv[1], "w"))
"""


def told(tmp_path, *options: str) -> dict:
    seen = tmp_path / "seen.json"
    command = [sys.executable, "-c", ASKS_EVERY_ONE, str(seen)]
    assert main(["run", *options, f"{HERE}:processes", "--", *command]) == 0
    found: dict = json.loads(seen.read_text())
    return found


def test_each_worker_has_a_system_of_its_own_with_its_own_database(tmp_path):
    found = told(tmp_path, "--systems", "3")

    numbers = [answer.split()[0] for answer in found["answers"]]
    databases = {answer.split()[1] for answer in found["answers"]}
    assert numbers == ["0", "1", "2"]
    assert len(databases) == 3
    assert found["first"]  # a suite that knows nothing of it runs on the first one


def test_a_suite_on_one_system_reads_it_the_same_way(tmp_path):
    assert len(told(tmp_path)["answers"]) == 1


def test_a_process_with_a_port_of_its_own_is_only_once():
    with pytest.raises(ProgrammingError, match="web asks for port 8123"):
        main(["run", "--systems", "2", f"{HERE}:fixed", "--", "true"])


def test_what_each_process_wrote_is_there_after_a_run_that_failed(tmp_path, capfd):
    speaks = f"print('the bank said no', flush=True)\n{SERVES}"
    speaking["web"] = ServiceProcess(
        [sys.executable, "-c", speaks, "{port}"], {**web.environment}
    )
    logs = tmp_path / "logs"
    run = ["run", "--systems", "2", "--logs", str(logs), f"{HERE}:speaking", "--", "false"]

    assert main(run) == 1

    for number in ("0", "1"):
        assert (logs / number / "web.log").read_text().startswith("the bank said no")
    assert str(logs) in capfd.readouterr().err


@pytest.mark.parametrize("systems", ["1", "2"])
def test_a_run_cancelled_while_its_systems_start_leaves_none_running(tmp_path, systems):
    """A pipeline that is cancelled, or Ctrl-C, before the services listen."""
    never_listens = (
        f"import os, pathlib, time; pathlib.Path({str(tmp_path)!r}, str(os.getpid())).touch(); "
        "time.sleep(60)"
    )
    (tmp_path / "slow_system.py").write_text(
        "from sincpro_framework.test_environment import ServiceProcess\n"
        f"processes = {{'web': ServiceProcess({[sys.executable, '-c', never_listens, '{port}']!r})}}\n"
    )
    run = subprocess.Popen(
        [
            *(sys.executable, "-m", "sincpro_framework.test_environment", "run"),
            *("--systems", systems, "slow_system:processes", "--", "true"),
        ],
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(tmp_path), *sys.path]),
            "SINCPRO_TEST_TARGET": "local",
        },
    )

    def started() -> list[int]:
        return [int(one.name) for one in tmp_path.iterdir() if one.name.isdigit()]

    try:
        deadline = time.monotonic() + 30
        while len(started()) < int(systems) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(started()) == int(systems)

        run.send_signal(signal.SIGTERM)

        assert run.wait(15) == 128 + signal.SIGTERM
        for process in started():
            with pytest.raises(ProcessLookupError):
                os.kill(process, 0)
    finally:  # a test that fails leaves none running either
        run.kill()
        run.wait()
        for process in started():
            with suppress(ProcessLookupError):
                os.kill(process, signal.SIGKILL)


def test_a_system_that_does_not_start_ends_the_ones_beside_it_before_its_own_end(tmp_path):
    ends = ServiceProcess([sys.executable, "-c", "raise SystemExit(3)", "{port}"])
    cancelled = Event()
    failing = RunningProcesses({"web": ends}, tmp_path)
    when_it_stopped = []
    stop = failing.stop
    failing.stop = lambda: (when_it_stopped.append(cancelled.is_set()), stop())[1]  # type: ignore[method-assign]

    with pytest.raises(ProgrammingError, match="web ended with 3"):
        failing.start(cancelled)

    assert when_it_stopped == [True]


def test_the_number_of_systems_is_one_or_more():
    with pytest.raises(SystemExit):
        main(["run", "--systems", "0", f"{HERE}:processes", "--", "true"])


@pytest.mark.skipif(
    not os.environ.get("SINCPRO_POSTGRES_URL"), reason="needs a PostgreSQL server"
)
def test_a_database_of_a_worker_is_created_and_taken_away_and_no_other():
    url = make_url(os.environ["SINCPRO_POSTGRES_URL"])
    mine = url.set(database="one_of_a_worker_7")

    def is_there() -> bool:
        engine = create_engine(url)
        with engine.connect() as connection:
            found = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = 'one_of_a_worker_7'")
            ).first()
        engine.dispose()
        return found is not None

    created = ServerDatabases()
    created.create(mine.render_as_string(hide_password=False))
    assert is_there()
    second = ServerDatabases()
    second.create(mine.render_as_string(hide_password=False))  # it was there: not its own
    second.close()
    assert is_there()
    created.close()
    assert not is_there()
