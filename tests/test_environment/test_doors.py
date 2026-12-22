"""What a project touches from outside the test: the pytest plugin, the command line, the names."""

import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from sincpro_framework import DataTransferObject, UseFramework
from sincpro_framework.interactions import Interaction, InteractionCommand
from sincpro_framework.test_environment import (
    DataPolicy,
    EnvironmentTarget,
    InvalidConfiguration,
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


class OtherStore:
    def save(self, name: str, quantity: int) -> str:
        return name * quantity


class ShopSettings(BaseModel):
    currency: str = "BOB"


def shops(second_store: object, **configured) -> TestEnvironment:
    """Two contexts that register a `store`, and one bank between them."""
    bank = Store()
    contexts = [
        UseFramework(name, log_after_execution=False) for name in ("my-sales", "stock")
    ]
    for context, store in zip(contexts, (Store(), second_store), strict=True):
        context.add_dependency("store", store)
        context.add_dependency("bank", bank)
        context.add_dependency("settings", ShopSettings())
    return TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=contexts,
            **configured,
        )
    )


def test_each_context_has_its_own_dependencies():
    environment = shops(Store(), additional_dependencies={"records": OtherStore()})
    dependencies = environment.proxy.dependencies

    assert dir(dependencies) == ["my_sales", "records", "stock"]
    assert dir(dependencies.my_sales) == ["bank", "settings", "store"]
    assert dependencies.my_sales.store is not dependencies.stock.store
    assert dependencies.my_sales.bank is dependencies.stock.bank
    assert dependencies.records.save("a", 2) == "aa"
    with pytest.raises(AttributeError, match="my_sales has no dependency 'shop': it has"):
        dependencies.my_sales.shop
    with pytest.raises(AttributeError, match="'store': there are my_sales, stock, records"):
        dependencies.store
    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="my_sales.store, my_sales.bank"):
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(method=Store.save, behavior=RaiseError("timeout"))
            )
    environment.close()


class CartState(DataTransferObject):
    quantity: int = 0


class CommandOpenCart(InteractionCommand):
    pass


def test_the_open_interactions_are_read():
    environment = shops(Store())
    [sales, _] = environment.configuration.bounded_contexts

    @sales.interaction
    class Cart(Interaction[CartState]):
        @sales.interaction.operation
        def start(self, dto: CommandOpenCart) -> None:
            self.state.quantity = 3

    with environment.test_run():
        assert environment.proxy.interactions.get_values() == {}
        sales(CommandOpenCart(id="C-1"))
        [(key, cart)] = environment.proxy.interactions.get_values().items()
        assert "Cart" in key and cart["state"] == {"quantity": 3}
        assert environment.proxy.drafts.get_values() == {}
    environment.close()


def test_an_additional_dependency_is_not_named_as_a_context():
    with pytest.raises(InvalidConfiguration, match="stock is a bounded context and an"):
        shops(Store(), additional_dependencies={"stock": OtherStore()})


def test_a_client_writes_once_what_contexts_share_and_apart_what_differs():
    written = {}
    for name, second in (("alike", Store()), ("different", OtherStore())):
        environment = shops(second)
        published = TestEnvironmentServer(environment, "shops").contract()
        [module, types] = client_sources(published, ClientLanguage.TYPESCRIPT).values()
        [python] = client_sources(published, ClientLanguage.PYTHON).values()
        compile(python, "shops_test_environment.py", "exec")
        written[name] = types, module, python
        environment.close()

    types, module, python = written["alike"]
    assert types.count("export interface StoreDependency {") == 1
    assert types.count("readonly store: StoreDependency;") == 2
    assert module.count("const buildStoreDependency") == 1
    assert python.count("class StoreDependency(RemoteDependency)") == 1
    assert "readonly mySales: BoundedContextExecutions" in types
    assert "ettings" not in types + module + python
    types, _, python = written["different"]
    assert "readonly store: MySalesStoreDependency;" in types
    assert "readonly store: StockStoreDependency;" in types
    assert "class StockStoreError(StrEnum)" in python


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
