"""A system tested from outside it: two services, each its own process and database, reached by a
`TestSystem` built from the environment — reset, seeded, its flow read across both by one
correlation, the events each database stored read straight — and never built for production.
"""

import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    MetaData,
    String,
    Table,
    insert,
    select,
)

from sincpro_framework import exceptions
from sincpro_framework.context import ContextStore, InMemoryContexts
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.testing import (
    BrokerListener,
    FlowCall,
    TestDatabase,
    TestEnvironment,
    TestStore,
    TestSystem,
    TestTarget,
    declared_test_target,
)
from sincpro_framework.testing.adapters.stores import empty_process_memory

from .generated import generated_client
from .services import CommandOpenAccount, account_table, member_table, members_mapper

ROOT = Path(__file__).resolve().parents[2]


def _free_ports(count: int) -> list[int]:
    """As many ports nobody uses, each a different one: all bound at once before any is let go."""
    probes = [socket.create_server(("127.0.0.1", 0)) for _ in range(count)]
    ports = [probe.getsockname()[1] for probe in probes]
    for probe in probes:
        probe.close()
    return ports


def _redis_server() -> str | None:
    """The Redis or Valkey at `SINCPRO_TEST_REDIS`, when one answers there."""
    url = os.environ.get("SINCPRO_TEST_REDIS", "redis://localhost:6379/15")
    address = urlsplit(url)
    try:
        socket.create_connection(
            (address.hostname or "localhost", address.port or 6379), timeout=0.2
        ).close()
    except OSError:
        return None
    return url


@contextmanager
def _serving(service: str, environment: dict[str, str]) -> Iterator[tuple[str, str]]:
    """`service` of `tests.testing.testing_entrypoints` in a process of its own; its base URL and
    its testing proxy's."""
    port, testing_port = _free_ports(2)
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "tests.testing.testing_entrypoints",
            service,
            str(port),
            str(testing_port),
        ],
        cwd=ROOT,
        env={**os.environ, **environment},
    )
    url, testing_url = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{testing_port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                httpx.get(f"{url}/healthz", timeout=1).raise_for_status()
                break
            except httpx.HTTPError:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"{service} did not start") from None
                time.sleep(0.1)
        yield url, testing_url
    finally:
        process.terminate()
        process.wait(10)


@pytest.fixture(scope="module")
def two_services(tmp_path_factory) -> Iterator[dict[str, str]]:
    """billing and members running, each in its own process on its own SQLite file, once for
    the module — every test resets them; the environment a test process reaches them with.
    billing publishes on the Redis at `SINCPRO_TEST_REDIS` when one answers there."""
    folder = tmp_path_factory.mktemp("two_services")
    billing_database = f"sqlite:///{folder / 'billing.sqlite3'}"
    members_database = f"sqlite:///{folder / 'members.sqlite3'}"
    billing_environment = {"SINCPRO_TEST_TARGET": "ci", "BILLING_DATABASE": billing_database}
    broker = _redis_server()
    if broker:
        billing_environment["SINCPRO_TEST_BROKER"] = broker
    with ExitStack() as running:
        billing_url, billing_testing_url = running.enter_context(
            _serving("billing", billing_environment)
        )
        members_url, members_testing_url = running.enter_context(
            _serving(
                "members",
                {
                    "SINCPRO_TEST_TARGET": "ci",
                    "MEMBERS_DATABASE": members_database,
                    "BILLING_ADDRESS": billing_url,
                },
            )
        )
        yield {
            "SINCPRO_TEST_TARGET": "ci",
            "SINCPRO_TEST_SERVICE__MEMBERS": members_testing_url,
            "SINCPRO_TEST_SERVICE__BILLING": billing_testing_url,
            "SINCPRO_TEST_DATABASE__MEMBERS": members_database,
            "SINCPRO_TEST_DATABASE__BILLING": billing_database,
            "MEMBERS_URL": members_url,
        }


@pytest.fixture(scope="module")
def clients(two_services, tmp_path_factory) -> Any:
    """The generated client of each service's testing proxy, from the contract it serves."""
    folder = tmp_path_factory.mktemp("clients")
    modules = {}
    for service in ("members", "billing"):
        contract = folder / f"{service}_testing.contract.json"
        address = two_services[f"SINCPRO_TEST_SERVICE__{service.upper()}"]
        contract.write_bytes(httpx.get(f"{address}/client-contract.json").content)
        modules[service] = generated_client(contract, folder)
    return modules


# ---------------------------------------------------------------------------------------------
# Never production
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("declared", ["", "production", "prod"])
def test_nothing_resets_a_system_that_is_not_declared_a_test_target(declared):
    with pytest.raises(exceptions.ProgrammingError, match="SINCPRO_TEST_TARGET"):
        declared_test_target({"SINCPRO_TEST_TARGET": declared})
    with pytest.raises(exceptions.ProgrammingError, match="SINCPRO_TEST_TARGET"):
        TestSystem.from_environment({"SINCPRO_TEST_TARGET": declared})


def test_a_test_environment_is_not_prepared_where_no_test_target_is_declared(monkeypatch):
    monkeypatch.delenv("SINCPRO_TEST_TARGET")

    with pytest.raises(exceptions.ProgrammingError, match="SINCPRO_TEST_TARGET is not set"):
        TestEnvironment(buses=[]).prepare()


def test_nothing_empties_anything_where_no_test_target_is_declared(monkeypatch, tmp_path):
    contexts = InMemoryContexts()
    contexts.save("tenant:acme", {"lang": "es"})
    database = Database(f"sqlite:///{tmp_path / 'members.sqlite3'}")
    system = TestSystem(TestTarget.QA, stores={"contexts": contexts})
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "production")

    for emptying in (
        TestEnvironment(buses=[]).reset,
        TestEnvironment(buses=[]).begin_test,
        TestStore(contexts).empty,
        TestDatabase(database, members_mapper.metadata).empty,
        empty_process_memory,
        system.reset,
    ):
        with pytest.raises(exceptions.ProgrammingError, match="Production is never one"):
            emptying()
    assert contexts.load("tenant:acme") == {"lang": "es"}


def test_what_production_runs_never_imports_the_testing_layer():
    """The service's own module, and every module of the framework outside `testing`."""
    code = (
        "import sys, tests.testing.services, sincpro_framework.entrypoints;"
        "print([name for name in sys.modules if name.startswith('sincpro_framework.testing')])"
    )
    ran = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True
    )
    assert ran.stdout.strip().endswith("[]"), ran.stdout + ran.stderr
    framework = ROOT / "sincpro_framework"
    importing = [
        str(path.relative_to(ROOT))
        for path in framework.rglob("*.py")
        if path.relative_to(framework).parts[0] != "testing"
        and re.search(
            r"^\s*(from|import) sincpro_framework\.testing\b", path.read_text(), re.MULTILINE
        )
    ]
    assert importing == []


def test_the_events_of_a_table_that_points_at_another_are_read(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 'events.sqlite3'}")
    metadata = MetaData()
    Table("account", metadata, Column("id", String, primary_key=True))
    events = Table(
        "account_event",
        metadata,
        Column("id", String, primary_key=True),
        Column("name", String),
        Column("entity_type", String),
        Column("entity_id", ForeignKey("account.id")),
        Column("correlation_id", String),
        Column("causation_id", String),
        Column("payload", JSON),
        Column("created_at", DateTime),
    )
    metadata.create_all(database.engine)
    with database.engine.begin() as connection:
        connection.execute(insert(events).values(id="E-1", correlation_id="opening"))

    system = TestSystem(TestTarget.CI, databases={"billing": database})

    assert [event.id for event in system.stored_events("opening")] == ["E-1"]


def test_a_system_closes_what_it_opened(tmp_path):
    with TestSystem.from_environment(
        {
            "SINCPRO_TEST_TARGET": "ci",
            "SINCPRO_TEST_SERVICE__BILLING": "http://127.0.0.1:1",
            "SINCPRO_TEST_DATABASE__BILLING": f"sqlite:///{tmp_path / 'one.sqlite3'}",
            "SINCPRO_TEST_STORE__VALKEY": "redis://127.0.0.1:1/0",
        }
    ) as system:
        assert not system.services["billing"]._http._http.is_closed

    assert system.services["billing"]._http._http.is_closed


def test_a_declared_target_is_read_whatever_its_case():
    assert declared_test_target({"SINCPRO_TEST_TARGET": " QA "}) is TestTarget.QA


# ---------------------------------------------------------------------------------------------
# Two services, from outside both
# ---------------------------------------------------------------------------------------------


def registering(two_services: dict[str, str], correlation_id: str) -> dict[str, str]:
    """Ana registered through the application's own API, as a user does."""
    response = httpx.post(
        f"{two_services['MEMBERS_URL']}/members/members",
        json={"name": "Ana"},
        headers={"x-correlation-id": correlation_id},
    )
    return response.raise_for_status().json()


def test_one_flow_across_two_services_is_read_whole_with_what_each_database_stored(
    two_services, clients
):
    system = TestSystem.from_environment(two_services)
    system.reset()
    members = system.services["members"].client(clients["members"].MembersTestingClient)

    created = members.seeds.a_member(name="Juan")
    registering(two_services, "registering-ana")

    flow = system.flow("registering-ana")
    assert created.account
    assert flow.use_cases == ["members.CommandRegisterMember", "billing.CommandOpenAccount"]
    assert flow.steps[1].causation_id == flow.steps[0].execution_id
    (opened,) = system.stored_events("registering-ana")
    assert (opened.database, opened.name) == ("billing", "billing.account.v1.opened")
    assert opened.payload["member_name"] == "Ana"
    assert system.broken_invariants() == {}


def test_a_test_reads_what_each_service_exposes(two_services, clients):
    system = TestSystem.from_environment(two_services)
    system.reset()
    billing = system.services["billing"].client(clients["billing"].BillingTestingClient)

    registered = registering(two_services, "registering-ana")
    opening = system.services["billing"].wait_for("CommandOpenAccount", "registering-ana")

    assert opening.calls == [FlowCall("notifier", "welcome", {"member_name": "Ana"})]
    assert billing.records.account(id=registered["account_id"]).member_name == "Ana"
    assert billing.probes.welcomes_sent()[-1] == "Ana"


def test_a_failure_of_one_service_is_seen_through_the_other(two_services, clients):
    """billing's mail server refuses the welcome: the user of members, who knows nothing of
    billing's mail server, is told registering failed — and once it ends, it works again."""
    system = TestSystem.from_environment(two_services)
    system.reset()
    module = clients["billing"]
    billing = system.services["billing"].client(module.BillingTestingClient)

    billing.simulate.notifier_welcome(
        failure=module.NotifierFailure.MAIL_SERVER_DOWN, message="queue full", times=1
    )
    with pytest.raises(httpx.HTTPStatusError):
        registering(two_services, "refused")
    registering(two_services, "accepted")

    (refused,) = system.flow("refused").of(CommandOpenAccount)
    (accepted,) = system.flow("accepted").of(CommandOpenAccount)
    assert refused.calls[0].failure == "MailServerDown: queue full"
    assert (refused.calls[0].simulated, accepted.calls[0].simulated) == (True, False)
    assert accepted.outcome == "completed"


def test_the_application_publishes_nothing_of_the_proxy(two_services):
    """What a user of members reaches is what production serves: its port has no operation of the
    proxy, and its proxy none of the application."""
    application, proxy = (
        two_services["MEMBERS_URL"],
        two_services["SINCPRO_TEST_SERVICE__MEMBERS"],
    )

    assert httpx.post(f"{application}/members_testing/reset").status_code == 404
    assert httpx.get(f"{application}/client-contract.json").status_code == 404
    assert httpx.post(f"{proxy}/members/members", json={"name": "Ana"}).status_code == 404


def test_a_reset_leaves_every_service_and_database_of_the_system_empty(two_services):
    system = TestSystem.from_environment(two_services)
    registering(two_services, "registering-ana")

    system.reset()

    with system.databases["members"].engine.connect() as connection:
        assert connection.execute(select(member_table)).all() == []
    with system.databases["billing"].engine.connect() as connection:
        assert connection.execute(select(account_table)).all() == []
    assert system.stored_events("registering-ana") == []


# ---------------------------------------------------------------------------------------------
# A broker and a store the services share
# ---------------------------------------------------------------------------------------------


@pytest.mark.skipif(
    _redis_server() is None, reason="no Redis or Valkey at SINCPRO_TEST_REDIS"
)
def test_a_test_waits_for_the_event_a_service_published_under_its_flow(two_services):
    from faststream.redis import RedisBroker

    from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue

    url = _redis_server() or ""
    system = TestSystem.from_environment({**two_services, "SINCPRO_TEST_STORE__VALKEY": url})
    broker = RedisBroker(url)
    system.listeners["events"] = BrokerListener(broker, ["billing.account.v1.opened"])
    queue = FastStreamQueue(broker).start()
    try:
        system.reset()
        httpx.post(
            f"{two_services['MEMBERS_URL']}/members/members",
            json={"name": "Ana"},
            headers={"x-correlation-id": "registering-ana"},
        ).raise_for_status()

        heard = system.listeners["events"].wait_for(
            "billing.account.v1.opened", "registering-ana", timedelta(seconds=10)
        )
        assert heard.body["member_name"] == "Ana"
        with pytest.raises(
            TimeoutError, match="heard under registering-ana: billing.account.v1.opened"
        ):
            system.listeners["events"].wait_for(
                "billing.account.v1.closed", "registering-ana", timedelta(milliseconds=200)
            )
        drafts = system.stores["valkey"].store
        assert isinstance(drafts, ContextStore)
        drafts.save("drafts:ana", {"name": "Ana"})
        assert system.stores["valkey"].contents()["drafts:ana"] == {"name": "Ana"}
        system.reset()
        assert system.stores["valkey"].contents() == {}
        assert system.listeners["events"].heard() == []
    finally:
        queue.stop()
