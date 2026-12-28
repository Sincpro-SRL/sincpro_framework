"""The pytest plugin of the test environment — enabled by the project, never on its own:

    # tests/conftest.py
    pytest_plugins = ("sincpro_framework.test_environment.plugin",)

    @pytest.fixture(scope="session")
    def test_environment():
        return TestEnvironment(configuration)

    # a test
    def test_a_payment_is_charged(environment):
        payment = environment.data.populate(PendingPaymentDataset())
        payments(CommandChargePayment(payment_id=payment.payment_id))
        assert environment.proxy.executions.payments.count_executions(CommandChargePayment) == 1

If the environment is not ready no test runs, and pytest says what is missing. After each test, passed or
failed, patches are removed, rules verified and data cleaned. `--test-evidence=<folder>` keeps the
report of each test that fails.
"""

from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from sincpro_framework.test_environment.adapters.evidence_files import write_evidence

FAILED = pytest.StashKey[bool]()
"""Set on a test that failed, in its body or in a fixture."""


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--test-evidence",
        default="",
        help="the folder where the report of each failed test is written",
    )


@pytest.fixture(scope="session")
def ready_test_environment(test_environment: Any) -> Generator[Any]:
    """The project's `test_environment`, once it is ready; the session ends when it is not."""
    readiness = test_environment.check_readiness()
    if not readiness.is_ready:
        pytest.exit(f"the test environment is not ready: {'; '.join(readiness.missing)}", 3)
    yield test_environment
    test_environment.close()


@pytest.fixture
def environment(
    ready_test_environment: Any, request: pytest.FixtureRequest
) -> Generator[Any]:
    """The environment, inside a test run of its own. An assertion that failed in the test does
    not reach a fixture, so the evidence of the test is written by `pytest_runtest_makereport`.
    """
    folder = request.config.getoption("--test-evidence")
    with ready_test_environment.test_run(
        request.node.nodeid, Path(folder) if folder else None
    ):
        yield ready_test_environment
        if request.node.stash.get(FAILED, False):
            request.node.add_report_section(
                "teardown",
                "test environment",
                ready_test_environment.create_report().summary(),
            )
            if folder:
                write_evidence(ready_test_environment.create_report(), Path(folder))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[Any]
) -> Generator[None]:
    """Remember that a test failed, in its body or in a fixture, for its environment to say what ran."""
    yield
    if call.when in ("setup", "call") and call.excinfo is not None:
        item.stash[FAILED] = True
