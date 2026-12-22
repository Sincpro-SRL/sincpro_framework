"""A system tested from outside it: two services, each its own process and database, reached by a
`TestSystem` built from the environment — reset, seeded, its flow read across both by one
correlation, the events each database stored read straight — and never built for production.
"""

import os
import re
import socket
import subprocess
import sys
from collections.abc import Iterator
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
    ServiceProcess,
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


@pytest.fixture(scope="module")
def system_started() -> Iterator[TestSystem]:
    """billing and members, each in its own process on its own SQLite file, once for the module —
    every test resets them. billing publishes on the Redis at `SINCPRO_TEST_REDIS` when one
    answers there."""
    broker = _redis_server()
    entrypoints = "tests.testing.testing_entrypoints"
    with TestSystem.start(
        {
            "billing": ServiceProcess(
                entrypoints,
                {
                    "TESTED_SERVICE": "billing",
                    "BILLING_DATABASE": "{database}",
                    **({"SINCPRO_TEST_BROKER": broker} if broker else {}),
                },
                database="sqlite:///{folder}/billing.sqlite3",
                folder=ROOT,
            ),
            "members": ServiceProcess(
                entrypoints,
                {
                    "TESTED_SERVICE": "members",
                    "MEMBERS_DATABASE": "{database}",
                    "BILLING_ADDRESS": "{billing}",
                },
                database="sqlite:///{folder}/members.sqlite3",
                folder=ROOT,
            ),
        }
    ) as system:
        yield system


@pytest.fixture(scope="module")
def two_services(system_started: TestSystem) -> dict[str, str]:
    """The environment a test process reaches them with, when it did not start them."""
    return {
        "SINCPRO_TEST_TARGET": "ci",
        "SINCPRO_TEST_SERVICE__MEMBERS": system_started.services["members"].base_url,
        "SINCPRO_TEST_SERVICE__BILLING": system_started.services["billing"].base_url,
        "SINCPRO_TEST_DATABASE__MEMBERS": str(system_started.databases["members"].engine.url),
        "SINCPRO_TEST_DATABASE__BILLING": str(system_started.databases["billing"].engine.url),
        "MEMBERS_URL": system_started.addresses["members"],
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
    """The service's own module, and every module of the framework outside `testing` and `test_environment`."""
    code = (
        "import sys, tests.testing.services, sincpro_framework.entrypoints;"
        "print([name for name in sys.modules if name.startswith(('sincpro_framework.testing', 'sincpro_framework.test_environment'))])"
    )
    ran = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True
    )
    assert ran.stdout.strip().endswith("[]"), ran.stdout + ran.stderr
    framework = ROOT / "sincpro_framework"
    importing = [
        str(path.relative_to(ROOT))
        for path in framework.rglob("*.py")
        if path.relative_to(framework).parts[0] not in ("testing", "test_environment")
        and re.search(
            r"^\s*(from|import) sincpro_framework\.(testing|test_environment)\b",
            path.read_text(),
            re.MULTILINE,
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


# ---------------------------------------------------------------------------------------------
# Started by the test run, used with nothing generated
# ---------------------------------------------------------------------------------------------


def test_a_service_is_seeded_simulated_and_read_by_name(system_started, two_services):
    system, billing = system_started, system_started.services["billing"]
    system.reset()

    account = billing.call("seeds.an_account", member_name="Juan")["account_id"]
    billing.call("simulate.notifier_welcome", failure="MailServerDown", message="queue full")
    with pytest.raises(httpx.HTTPStatusError):
        registering(two_services, "refused")

    assert billing.call("records.account", id=account)["member_name"] == "Juan"
    every = billing.call("records.every_account")
    assert {one["member_name"] for one in every} == {"Juan", "Ana"}
    assert system.flow("refused").writes == ["billing.CommandOpenAccount"]
    (opened,) = billing.call("stored_events", correlation_id="refused")
    assert (opened["name"], opened["payload"]["member_name"]) == (
        "billing.account.v1.opened",
        "Ana",
    )
    assert [row["member_name"] for row in system.rows("billing", "account")] == [
        "Juan",
        "Ana",
    ]
    assert system.rows("members", "member") == []
    assert str(system.flow("refused")).splitlines()[1:] == [
        "  billing.CommandOpenAccount: failed — MailServerDown: queue full",
        '    > notifier.welcome({"member_name": "Ana"}) simulated: MailServerDown: queue full',
    ]
    with pytest.raises(exceptions.ProgrammingError, match="seeds.an_account"):
        billing.call("seeds.an_acount")


def test_a_system_is_reset_where_the_target_was_declared_to_it(two_services, monkeypatch):
    monkeypatch.delenv("SINCPRO_TEST_TARGET")

    with TestSystem.from_environment(two_services) as system:
        system.reset()
        assert system.rows("members", "member") == []


def test_a_test_calls_the_application_and_reads_what_that_caused(system_started):
    system = system_started
    system.reset()

    system.http("members").post("/members/members", json={"name": "Ana"}).raise_for_status()

    assert system.flow().outline == [
        "members.CommandRegisterMember",
        "  billing.CommandOpenAccount",
    ]
    assert [one.name for one in system.stored_events()] == ["billing.account.v1.opened"]
    system.reset()
    assert (system.flow().steps, system.stored_events()) == ([], [])
    with pytest.raises(exceptions.ProgrammingError, match="it knows billing, members"):
        system.http("member")
    with pytest.raises(
        exceptions.ProgrammingError, match="has no table 'members': it has member"
    ):
        system.rows("members", "members")


def test_a_rule_that_holds_across_services_names_what_breaks_it(two_services):
    """An account is opened by billing for a member who, in members, is not there."""

    def every_account_has_its_member(system: TestSystem) -> set[str]:
        members = {row["account_id"] for row in system.rows("members", "member")}
        return {row["id"] for row in system.rows("billing", "account")} - members

    with TestSystem.from_environment(two_services, [every_account_has_its_member]) as system:
        system.reset()
        system.seed("members.a_member")
        assert system.broken_invariants() == {}

        alone = system.seed("billing.an_account")["account_id"]

        assert system.broken_invariants() == {
            "system": {"every_account_has_its_member": {alone}}
        }


PLUGIN_TESTS = """
import pytest

from sincpro_framework.testing import TestSystem

pytest_plugins = ("sincpro_framework.testing.plugin",)
{fixture}


def test_one(system):
    system.services["billing"].call("seeds.an_account")
    assert len(system.rows("billing", "account")) == 1


def test_another_starts_from_zero(system):
    assert system.rows("billing", "account") == []
    assert system.created == {{}}


@pytest.mark.seed("members.a_member")
def test_a_marked_seed_ran_before_the_test(system):
    assert [row["id"] for row in system.rows("members", "member")] == [system.created["member"]]


@pytest.mark.seed("a_member")
def test_a_seed_of_no_service(system):
    pass
"""


def test_the_plugin_resets_the_system_before_each_test(
    pytester: pytest.Pytester, two_services, monkeypatch
):
    for name, value in two_services.items():
        monkeypatch.setenv(name, value)
    fixture = """
@pytest.fixture(scope="session")
def test_system():
    with TestSystem.from_environment() as system:
        yield system
"""
    pytester.makeconftest(PLUGIN_TESTS.split("def test_one")[0].format(fixture=fixture))
    pytester.makepyfile(
        "import pytest\n\n\ndef test_one" + PLUGIN_TESTS.split("def test_one")[1].format()
    )

    result = pytester.runpytest_subprocess("-p", "no:cacheprovider", "-q")

    result.assert_outcomes(passed=3, errors=1)
    result.stdout.fnmatch_lines(
        ["*'a_member' names no seed of a system: write <service>.<seed>*"]
    )
