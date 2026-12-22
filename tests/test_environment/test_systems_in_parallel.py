"""One whole system for each worker of a suite: what one test empties is no other's."""

import json
import os
import sys

import pytest
from sqlalchemy import create_engine, make_url, text

from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import ServiceProcess
from sincpro_framework.test_environment.__main__ import main
from sincpro_framework.testing.adapters.server_databases import ServerDatabases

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
