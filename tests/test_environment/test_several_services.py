"""One test over several services: the environment of each, typed, and one run for all of them."""

import pytest

from sincpro_framework.test_environment import (
    EnvironmentInUse,
    ErrorKind,
    MonkeyPatch,
    RaiseError,
    TestRunFailed,
    TestSystem,
)
from sincpro_framework.test_environment.adapters.service_process import ServiceProcess

from .test_generated_clients import ENTRYPOINT, client, clients, redis_url  # noqa: F401


@pytest.fixture(scope="module")
def system(redis_url):  # noqa: F811
    """Two services, each with its own database and its own store."""

    def service(number: int) -> ServiceProcess:
        return ServiceProcess(
            ENTRYPOINT,
            {
                "PAYMENTS_REDIS": redis_url.removesuffix("0") + str(number),
                "PAYMENTS_DATABASE": "{database}",
                "PAYMENTS_ROLE": "web",
            },
            database=f"sqlite:///{{folder}}/service_{number}.db",
        )

    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("SINCPRO_TEST_TARGET", "ci")
        patched.setenv("SINCPRO_TEST_TOKEN", "the-token")
        with TestSystem.start({"payments": service(1), "store": service(2)}) as system:
            yield system


@pytest.fixture
def environments(system, client):  # noqa: F811
    return [
        system.open_environment(name, client.PaymentsTestEnvironment)
        for name in ("payments", "store")
    ]


def test_one_run_covers_every_service_and_what_its_requests_cause(
    system, environments, client  # noqa: F811
):
    payments, store = environments
    with system.test_run("a payment in each service") as test_run:
        for name, environment in zip(("payments", "store"), environments, strict=True):
            assert environment.current_test_run.test_run_id == test_run.test_run_id
            created = environment.data.populate(client.PendingPaymentDataset(amount=150))
            system.http(name).post(
                f"/payments/{created.payment_id}/charge"
            ).raise_for_status()
        for environment in (payments, store):
            executions = environment.proxy.executions.payments
            assert executions.count_executions("CommandChargePayment") == 1

    with system.test_run("the next one starts from nothing"):
        assert store.proxy.executions.payments.get_executions() == []


def test_a_failure_in_one_service_ends_the_run_in_all(system, environments):
    payments, store = environments
    never_called = MonkeyPatch(
        method=store.proxy.dependencies.payments.payment_gateway.charge_payment,
        behavior=RaiseError(ErrorKind.TIMEOUT),
    )
    with pytest.raises(TestRunFailed), system.test_run("a patch nobody used"):
        store.proxy.apply_monkey_patch(never_called)

    with system.test_run("both are free"):
        assert payments.proxy.get_monkey_patches() == store.proxy.get_monkey_patches() == []


def test_a_service_in_use_starts_the_run_in_none(system, environments, client):  # noqa: F811
    payments, store = environments
    with store.test_run("somebody else's"):
        with pytest.raises(EnvironmentInUse), system.test_run("mine"):
            pass
    with payments.test_run("free"):
        pass


def test_a_service_the_system_does_not_have_is_said(system, client):  # noqa: F811
    with pytest.raises(Exception, match="shipping.*payments, store"):
        system.open_environment("shipping", client.PaymentsTestEnvironment)
