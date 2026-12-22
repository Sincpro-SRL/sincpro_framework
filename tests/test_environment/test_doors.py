"""What a project touches from outside the test: the pytest plugin, the command line, the names."""

import subprocess
import sys
from pathlib import Path

import pytest

from sincpro_framework import UseFramework
from sincpro_framework.test_environment import (
    DataPolicy,
    EnvironmentTarget,
    InvalidMonkeyPatch,
    MonkeyPatch,
    RaiseError,
    TestEnvironment,
    TestEnvironmentConfiguration,
    TestEnvironmentServer,
)
from sincpro_framework.test_environment.__main__ import main
from sincpro_framework.test_environment.entrypoint.client_generation import (
    ClientLanguage,
    client_sources,
)

pytest_plugins = ("pytester",)
ROOT = Path(__file__).parents[2]
CONFTEST = """
import pytest
from tests.test_environment.declared_environment import declare_environment
from tests.test_environment.payments_application import build_application

pytest_plugins = ("sincpro_framework.test_environment.plugin",)
application = build_application("sqlite:///{database}")


@pytest.fixture(scope="session")
def test_environment():
    return declare_environment(application)
"""
TESTS = """
import pytest
from conftest import application
from sincpro_framework.test_environment import CallOriginal, MonkeyPatch
from tests.test_environment.payments_application import CommandChargePayment


def created(environment):
    return environment.data.populate(environment.configuration.datasets[0]()).payment_id


def test_a_passing_one(environment):
    application.payments(CommandChargePayment(payment_id=created(environment)))
    assert environment.proxy.executions.payments.count_executions(CommandChargePayment) == 1


def test_a_failing_one(environment):
    created(environment)
    assert False


def test_a_patch_nobody_used(environment):
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(method=application.gateway.charge_payment, behavior=CallOriginal())
    )


@pytest.fixture
def a_broken_fixture(environment):
    created(environment)
    raise ValueError("the fixture failed")


def test_whose_fixture_fails(a_broken_fixture):
    pass
"""


def run_pytest(pytester, database, *arguments):
    pytester.makeconftest(CONFTEST.replace("{database}", str(database)))
    pytester.makepyfile(TESTS)
    pytester.syspathinsert(ROOT)
    return pytester.runpytest_subprocess("-p", "no:cacheprovider", *arguments)


def test_the_plugin_runs_each_test_in_the_environment_and_keeps_the_evidence(pytester):
    ran = run_pytest(pytester, pytester.path / "one.db", "--test-evidence=evidence")

    ran.assert_outcomes(passed=2, failed=1, errors=2)
    ran.stdout.fnmatch_lines(["*payments.CommandCreatePayment completed by nobody*"])
    ran.stdout.fnmatch_lines(["*never used*"])
    evidence = list((pytester.path / "evidence").glob("*.json"))
    assert len(evidence) == 3
    for name in ("test_a_failing_one", "test_whose_fixture_fails"):
        assert any(name in one.read_text() for one in evidence)


def test_no_test_runs_on_an_environment_that_is_not_ready(pytester):
    ran = run_pytest(pytester, pytester.path / "no" / "folder.db")

    assert ran.ret == 3
    assert "the test environment is not ready" in ran.stdout.str() + ran.stderr.str()


SERVED = """
from sincpro_framework.test_environment import TestEnvironmentServer
from tests.test_environment.declared_environment import declare_environment
from tests.test_environment.payments_application import build_application

server = TestEnvironmentServer(declare_environment(build_application("sqlite://")), "payments")
"""


def test_the_command_line_describes_writes_and_checks_a_client(tmp_path, monkeypatch, capsys):
    (tmp_path / "served_environment.py").write_text(SERVED)
    monkeypatch.syspath_prepend(tmp_path)
    given = ["--language", "typescript", "--output", str(tmp_path / "clients")]
    server = "served_environment:server"

    assert main(["describe", server]) == 0
    told = capsys.readouterr().out
    assert "dataset PendingPaymentDataset" in told
    assert "executions payments: CommandChargePayment, CommandCreatePayment" in told
    assert main(["generate-client", server, *given, "--check"]) == 1
    assert main(["generate-client", server, *given]) == 0
    assert main(["generate-client", server, *given, "--check"]) == 0


class Store:
    def save(self, name: str) -> str:
        return name


def test_a_name_two_contexts_use_carries_its_context(monkeypatch):
    contexts = [
        UseFramework(name, log_after_execution=False) for name in ("my-sales", "stock")
    ]
    for context in contexts:
        context.add_dependency("store", Store())
    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=contexts,
        )
    )

    assert dir(environment.proxy.dependencies) == ["my_sales_store", "stock_store"]
    assert environment.proxy.dependencies.my_sales_store.save("a") == "a"
    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="my_sales_store, stock_store"):
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(method=Store.save, behavior=RaiseError("timeout"))
            )
    environment.close()

    published = TestEnvironmentServer(environment, "shops").contract()
    [module, types] = client_sources(published, ClientLanguage.TYPESCRIPT).values()
    [python] = client_sources(published, ClientLanguage.PYTHON).values()
    assert "readonly mySales: BoundedContextExecutions" in types
    assert "readonly mySalesStore: " in types
    assert '"mySales",' in module and "mySalesStore: {" in module
    compile(python, "shops_test_environment.py", "exec")


def test_production_loads_nothing_of_it():
    code = (
        "import sys, tests.test_environment.payments_application, sincpro_framework.entrypoints;"
        "print([one for one in sys.modules if one.startswith(('sincpro_framework.testing',"
        " 'sincpro_framework.test_environment'))])"
    )
    ran = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True
    )

    assert ran.stdout.strip().endswith("[]"), ran.stdout + ran.stderr
