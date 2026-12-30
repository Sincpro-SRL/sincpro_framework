"""The clients generated for tests written in another process, on a system as it is deployed: two
replicas of the web, a worker on a queue, one database and one Redis."""

import importlib.util
import os
import shutil
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Optional

import httpx
import pytest

from sincpro_framework.test_environment import (
    ErrorKind,
    ExecutionStatus,
    InvalidConfiguration,
    InvalidMonkeyPatch,
    MonkeyPatch,
    Outage,
    PauseCall,
    PythonExpression,
    RaiseError,
    ReturnResponse,
    TestEnvironmentServer,
    TestRunFailed,
    TestSystem,
)
from sincpro_framework.test_environment.adapters.service_process import ServiceProcess
from sincpro_framework.test_environment.entrypoint.client_generation import (
    ClientLanguage,
    generate_client,
    outdated_files,
)

from .declared_environment import declare_environment
from .payments_application import build_application

ENTRYPOINT = "tests.test_environment.payments_entrypoint"
HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def redis_url():
    """The Redis named in `SINCPRO_REDIS_URL`; none, and one that speaks its protocol over TCP."""
    if os.environ.get("SINCPRO_REDIS_URL"):
        yield os.environ["SINCPRO_REDIS_URL"]
        return
    from fakeredis import TcpFakeServer

    server = TcpFakeServer(("127.0.0.1", 0), server_type="redis")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"redis://127.0.0.1:{server.server_address[1]}/0"
    server.shutdown()


@pytest.fixture(scope="module")
def clients(tmp_path_factory):
    """The folder of the clients, written from the contract alone."""
    folder = tmp_path_factory.mktemp("clients")
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("SINCPRO_TEST_TARGET", "local")
        environment = declare_environment(build_application("sqlite://"))
        server = TestEnvironmentServer(environment, "payments")
        for language in (ClientLanguage.PYTHON, ClientLanguage.TYPESCRIPT):
            generate_client(server, language, folder)
            assert outdated_files(server, language, folder) == []
        environment.close()
    return folder


@pytest.fixture(scope="module")
def client(clients):
    """The generated Python module."""
    specification = importlib.util.spec_from_file_location(
        "payments_test_environment", clients / "payments_test_environment.py"
    )
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    sys.modules["payments_test_environment"] = module
    specification.loader.exec_module(module)
    return module


def start_system(redis_url: str, database: str, target: str):
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("SINCPRO_TEST_TARGET", target)
        patched.setenv("SINCPRO_TEST_TOKEN", "the-token")
        shared = {"PAYMENTS_REDIS": redis_url, "PAYMENTS_DATABASE": database}
        roles = {"first": "web", "second": "web", "worker": "worker"}
        with TestSystem.start(
            {
                name: ServiceProcess(ENTRYPOINT, {**shared, "PAYMENTS_ROLE": role})
                for name, role in roles.items()
            }
        ) as system:
            yield system


@pytest.fixture(scope="module")
def system(redis_url, tmp_path_factory):
    folder = tmp_path_factory.mktemp("database")
    database = os.environ.get("SINCPRO_POSTGRES_URL") or f"sqlite:///{folder / 'payments.db'}"
    yield from start_system(redis_url, database, "ci")


def addresses(system, name):
    """Where the application and the test environment of a process answer."""
    process = system._processes.processes[name]
    return process.address, process.testing_address


@pytest.fixture
def remote(system, client):
    environment = client.PaymentsTestEnvironment(
        addresses(system, "first")[1], token="the-token"
    )
    assert environment.check_readiness().missing == []
    yield environment
    environment.close()


def charge(system, replica, payment_id, test_run) -> httpx.Response:
    return httpx.post(
        f"{addresses(system, replica)[0]}/payments/{payment_id}/charge",
        headers=test_run.request_headers,
    )


def test_a_payment_goes_through_a_replica_and_the_worker_and_is_seen_whole(
    remote, client, system
):
    with remote.test_run("a payment is charged once") as test_run:
        payment = remote.data.populate(client.PendingPaymentDataset(amount=150))
        answered = charge(system, "second", payment.payment_id, test_run)

        assert answered.json()["status"] == "paid"
        notified = remote.proxy.executions.notifications.wait_until_completed(
            "CommandNotifyMember"
        )
        assert notified.status is ExecutionStatus.COMPLETED
        assert remote.proxy.executions.payments.count_executions("CommandChargePayment") == 1
        assert remote.proxy.executions.get_execution_order() == [
            "payments.CommandCreatePayment",
            "payments.CommandChargePayment",
            "notifications.CommandNotifyMember",
        ]
        dependencies = remote.proxy.dependencies
        assert dependencies.payment_queries.get_payment_status(payment.payment_id) == "paid"
        (call,) = remote.proxy.get_dependency_calls(
            dependencies.notifications.mail_sender.send_message
        )
        assert call.arguments == {"recipient": payment.payment_id, "text": "paid"}


def test_a_patch_applied_through_one_replica_holds_in_the_other_and_in_the_worker(
    remote, client, system
):
    dependencies = remote.proxy.dependencies
    with remote.test_run() as test_run:
        first = remote.data.populate(client.PendingPaymentDataset(amount=50))
        second = remote.data.populate(client.PendingPaymentDataset(amount=500))
        remote.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=dependencies.payments.payment_gateway.charge_payment,
                behavior=PythonExpression(
                    'lambda request: {"is_approved": request.amount < 100}'
                ),
            )
        )
        remote.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=dependencies.notifications.mail_sender.send_message,
                behavior=RaiseError(ErrorKind.CONNECTION_ERROR),
            )
        )

        assert charge(system, "second", first.payment_id, test_run).json()["status"] == "paid"
        assert (
            charge(system, "first", second.payment_id, test_run).json()["status"]
            == "rejected"
        )
        notified = remote.proxy.executions.notifications.wait_until_completed(
            "CommandNotifyMember"
        )
        assert notified.status is ExecutionStatus.FAILED
        assert notified.error.type == "ConnectionError"
        assert [one.number_of_calls >= 1 for one in remote.proxy.get_monkey_patches()] == [
            True,
            True,
        ]


def test_an_outage_and_a_rejected_table_hold_in_every_process(remote, client, system):
    with remote.test_run() as test_run:
        payment = remote.data.populate(client.PendingPaymentDataset())
        with remote.data.verify_unchanged(), remote.data.reject_writes("payment"):
            assert charge(system, "second", payment.payment_id, test_run).status_code >= 500

        payments = remote.proxy.dependencies.payments
        remote.proxy.apply_outage(Outage(payments, error=ErrorKind.TIMEOUT))
        assert charge(system, "second", payment.payment_id, test_run).status_code >= 500
        remote.proxy.remove_monkey_patches()
        assert (
            charge(system, "second", payment.payment_id, test_run).json()["status"] == "paid"
        )
        remote.proxy.executions.notifications.wait_until_completed("CommandNotifyMember")


def test_every_process_is_at_the_moment_the_test_says(remote, client, system):
    def today(replica: str) -> datetime:
        answered = httpx.get(f"{addresses(system, replica)[0]}/today", timeout=30)
        return datetime.fromisoformat(answered.json())

    moment = datetime(2031, 12, 31, 23, 50, tzinfo=UTC)
    before = datetime.now(UTC)
    with remote.test_run() as test_run:
        remote.clock.travel_to(moment)
        assert [today(one).year for one in ("first", "second")] == [2031, 2031]
        assert remote.clock.advance(timedelta(minutes=20)).year == 2032
        assert [today(one).year for one in ("first", "second")] == [2032, 2032]

        payment = remote.data.populate(client.PendingPaymentDataset())
        charge(system, "second", payment.payment_id, test_run)
        notified = remote.proxy.executions.notifications.wait_until_completed(
            "CommandNotifyMember"
        )
        assert (
            notified.started_at.year == 2032
        )  # the worker, told by nobody but its next message
        assert datetime.now(UTC) - before < timedelta(
            minutes=5
        )  # the test's own is the real one
    assert [today(one).year for one in ("first", "second")] == [before.year, before.year]


def test_a_call_paused_in_one_replica_is_resumed_through_the_other(remote, client, system):
    with remote.test_run() as test_run:
        payment = remote.data.populate(client.PendingPaymentDataset())
        remote.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=remote.proxy.dependencies.payments.payment_gateway.charge_payment,
                behavior=PauseCall("charging"),
            )
        )
        answers = []
        charging = threading.Thread(
            target=lambda: answers.append(
                charge(system, "second", payment.payment_id, test_run).json()["status"]
            )
        )
        charging.start()
        remote.proxy.wait_until_paused("charging")
        assert answers == []
        remote.proxy.resume_call("charging")
        charging.join()
        assert answers == ["paid"]
        remote.proxy.executions.notifications.wait_until_completed("CommandNotifyMember")


@pytest.fixture(scope="module")
def browser():
    """The Chrome of this machine, driven by Playwright."""
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as driver:
        try:
            chrome = driver.chromium.launch(channel="chrome")
        except playwright.Error as error:
            pytest.skip(f"there is no Chrome here: {error}")
        yield chrome
        chrome.close()


def test_a_person_sees_the_rejection_the_bank_answered(remote, client, system, browser):
    """From the button to the row: what the screen says is what was stored, with one call to the
    bank and nobody notified."""
    with remote.test_run("a payment the bank refuses") as test_run:
        payment = remote.data.populate(client.PendingPaymentDataset(amount=80))
        charge_payment = remote.proxy.dependencies.payments.payment_gateway.charge_payment
        remote.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=charge_payment,
                behavior=ReturnResponse(client.ChargePaymentResponse(is_approved=False)),
            )
        )
        person = browser.new_context(extra_http_headers=test_run.request_headers)
        page = person.new_page()
        page.goto(f"{addresses(system, 'second')[0]}/#{payment.payment_id}")
        page.get_by_role("button", name="Charge").click()
        page.get_by_role("status").filter(has_text="rejected").wait_for()
        person.close()

        queries = remote.proxy.dependencies.payment_queries
        assert queries.get_payment_status(payment.payment_id) == "rejected"
        assert len(remote.proxy.get_dependency_calls(charge_payment)) == 1
        assert (
            remote.proxy.executions.notifications.count_executions("CommandNotifyMember") == 0
        )


def test_what_the_application_refuses_is_raised_here(remote, client, system):
    gateway = remote.proxy.dependencies.payments.payment_gateway
    with remote.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="raises no 'NoMoney'"):
            remote.proxy.apply_monkey_patch(
                MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError("NoMoney"))
            )
        with pytest.raises(InvalidMonkeyPatch, match="own process"):
            remote.proxy.apply_monkey_patch(
                MonkeyPatch(method=gateway.charge_payment, replacement=lambda request: None)
            )
    with pytest.raises(TestRunFailed, match="never used"):
        with remote.test_run():
            remote.proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT)
                )
            )


def test_nobody_without_the_token_is_served(system, client):
    stranger = client.PaymentsTestEnvironment(addresses(system, "first")[1])
    assert "401" in str(stranger.check_readiness().missing) or not (
        stranger.check_readiness().is_ready
    )


def test_two_tests_at_once_on_staging_and_everybody_else_untouched(
    redis_url, client, tmp_path
):
    """Neither test sees the other, nobody's request is patched, and no row is deleted."""
    created = build_application(f"sqlite:///{tmp_path / 'staging.db'}")
    from .payments_application import mapper

    mapper.metadata.create_all(created.database.engine)
    for system in start_system(redis_url, f"sqlite:///{tmp_path / 'staging.db'}", "staging"):
        replicas = [
            client.PaymentsTestEnvironment(addresses(system, name)[1], token="the-token")
            for name in ("first", "second")
        ]
        with replicas[0].test_run("one") as one, replicas[1].test_run("two") as two:
            payments = [
                environment.data.populate(client.PendingPaymentDataset())
                for environment in (*replicas, replicas[0])
            ]
            replicas[0].proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=replicas[
                        0
                    ].proxy.dependencies.payments.payment_gateway.charge_payment,
                    behavior=RaiseError(ErrorKind.TIMEOUT),
                )
            )
            assert charge(system, "second", payments[0].payment_id, one).status_code >= 500
            assert charge(system, "second", payments[1].payment_id, two).status_code == 200
            somebody = httpx.post(
                f"{addresses(system, 'first')[0]}/payments/{payments[2].payment_id}/charge"
            )
            assert somebody.json()["status"] == "paid"
            orders = [one.proxy.executions.payments.get_execution_order() for one in replicas]
            assert orders == [
                ["CommandCreatePayment", "CommandCreatePayment", "CommandChargePayment"],
                ["CommandCreatePayment", "CommandChargePayment"],
            ]
        with created.database.engine.connect() as connection:
            from sqlalchemy import text

            assert connection.execute(text("SELECT count(*) FROM payment")).scalar() == 3


def test_the_javascript_client_drives_the_same_system(system, clients):
    if shutil.which("node") is None:
        pytest.skip("there is no Node here")
    shutil.copy(HERE / "javascript_client.test.mjs", clients / "javascript_client.test.mjs")
    application, testing = addresses(system, "second")
    ran = subprocess.run(
        ["node", "--test", "javascript_client.test.mjs"],
        cwd=clients,
        env={
            **os.environ,
            "PAYMENTS_ADDRESS": application,
            "TEST_ENVIRONMENT_ADDRESS": testing,
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr


def test_the_typescript_client_catches_a_mistake_when_it_compiles(clients):
    """With the compiler `SINCPRO_TYPESCRIPT_COMPILER` names, or the `tsc` of this machine."""
    compiler = os.environ.get("SINCPRO_TYPESCRIPT_COMPILER") or shutil.which("tsc")
    if compiler is None:
        pytest.skip("there is no TypeScript compiler here")
    test = "typescript_client.test.ts"
    shutil.copy(HERE / test, clients / test)
    options = "--noEmit --strict --module nodenext --target es2022 --lib es2022,dom"
    ran = subprocess.run(
        [compiler, *options.split(), test], cwd=clients, capture_output=True, text=True
    )
    assert ran.returncode == 0, ran.stdout


def test_a_method_without_types_stops_the_generation_and_is_named(tmp_path):
    class Untyped:
        def pay(self, amount, currency: str):
            return True

    application = build_application("sqlite://")
    application.payments.add_dependency("untyped", Untyped())
    server = TestEnvironmentServer(declare_environment(application), "payments")
    with pytest.raises(InvalidConfiguration, match="untyped.pay: argument amount, response"):
        generate_client(server, ClientLanguage.PYTHON, tmp_path)


class Rate:
    """What no JSON describes."""


type RateOrPercentage = Rate | int


def test_a_client_says_why_a_method_is_not_called_the_same_on_every_python(tmp_path):
    class Rates:
        def change(self, rate: RateOrPercentage | None) -> None: ...

        def find(self, day: str) -> Optional[Rate]: ...

        def restore(self, rate: Rate = Rate(), /) -> None: ...

    application = build_application("sqlite://")
    application.payments.add_dependency("rates", Rates())
    server = TestEnvironmentServer(declare_environment(application), "payments")

    generate_client(server, ClientLanguage.PYTHON, tmp_path)

    client = (tmp_path / "payments_test_environment.py").read_text()
    for why in (
        "change is not called from here: no JSON describes its argument rate: RateOrPercentage | None",
        "find is not called from here: no JSON describes what it answers: Rate | None",
        "restore is not called from here: it takes rate: Rate, which has no name of its own",
    ):
        assert f"raise NotImplementedError('Rates.{why}')" in client
