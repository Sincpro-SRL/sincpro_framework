"""What a test environment does when something around the test goes wrong: a run that lasted too long,
an answer that was lost, a store that fails, a method written in an unusual way."""

import asyncio
import queue
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import use_context
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth import AccessControl, Identity, security
from sincpro_framework.test_environment import (
    DataPolicy,
    Dataset,
    EnvironmentTarget,
    ExecutionNotFound,
    ExecutionStatus,
    InvalidMonkeyPatch,
    MonkeyPatch,
    PythonFunction,
    TestEnvironment,
    TestEnvironmentConfiguration,
    TestEnvironmentServer,
    TestRunNotOpen,
)
from sincpro_framework.test_environment.adapters.generated_clients.javascript_client import (
    javascript_client,
)
from sincpro_framework.test_environment.adapters.generated_clients.python_client import (
    python_client,
)
from sincpro_framework.test_environment.domain.python_expression import ParsedExpression
from sincpro_framework.test_environment.domain.reports import TestRun
from sincpro_framework.test_environment.entrypoint.remote import (
    RemoteEnvironmentNotAnswering,
    RemoteTestEnvironment,
)
from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage
from tests.data_layer.store.leased_store import LeasedStore

from .payments_application import CommandChargePayment, CommandCreatePayment, Payment


def created(environment) -> str:
    return environment.data.populate(environment.configuration.datasets[0]()).payment_id


def count_payments(application) -> int:
    with application.repository.context() as unit:
        return len(unit.fetch_all(Payment))


def storage(store=None) -> TestRunStorage:
    return TestRunStorage(store or InMemoryKeyValue(), "payments", timedelta(hours=1), 10)


def a_run(name: str) -> TestRun:
    return TestRun(test_run_id=name, holder=name, started_at=datetime.now(UTC))


# The data


def test_rows_a_dead_test_left_are_gone_before_the_first_one(environment, application):
    environment.check_readiness()
    application.payments(CommandCreatePayment(member_name="left behind", amount=1))
    assert count_payments(application) == 1

    with environment.test_run():
        assert count_payments(application) == 0


def test_a_late_finish_does_not_empty_the_environment_of_the_next_test(
    environment, application
):
    operations = environment.operations
    late = operations.start_test_run("late").test_run_id
    operations.storage.store.delete(f"{operations.storage.prefix}:exclusive")  # it expired
    current = operations.start_test_run("current").test_run_id
    application.payments(CommandCreatePayment(member_name="of the current one", amount=1))

    operations.finish_test_run(late)

    assert count_payments(application) == 1
    operations.finish_test_run(current)
    assert count_payments(application) == 0


def test_the_environment_is_free_again_even_when_a_patch_cannot_be_removed(
    environment, application, monkeypatch
):
    operations = environment.operations

    def failing(test_run_id):
        raise ConnectionError("the store is down")

    with monkeypatch.context() as broken:
        broken.setattr(operations.patching, "remove", failing)
        with pytest.raises(ConnectionError), environment.test_run():
            created(environment)

    assert count_payments(application) == 0
    with environment.test_run():
        pass


def test_a_section_is_read_and_cleared_without_the_others():
    context = BoundedContext("sections", log_after_execution=False)
    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[context],
        )
    )
    proxy = environment.proxy
    with environment.test_run(), context.context({"user_id": "ana"}):
        use_context().sessions().open({"user_id": "ana"})
        use_context().drafts().save("payments.Payment:7", {"amount": 5}, 0, 0)

        assert len(proxy.sessions.get_values()) == 1
        assert len(proxy.drafts.get_values()) == 1
        assert proxy.cache.get_values() == {}
        proxy.drafts.clear()
        assert proxy.drafts.get_values() == {}
        assert use_context().drafts().read("payments.Payment:7") is None
        proxy.cache.clear()
        assert len(proxy.sessions.get_values()) == 1
        proxy.sessions.clear()
        assert proxy.sessions.get_values() == {}
    environment.close()


# The storage


def test_a_turn_is_kept_while_its_block_runs(monkeypatch):
    module = "sincpro_framework.test_environment.infrastructure.test_run_storage"
    monkeypatch.setattr(f"{module}.TURN_LASTS", timedelta(milliseconds=300))
    store = LeasedStore()
    kept, inside, together = storage(store), [], []

    def build():
        with kept.in_turn("the schema"):
            inside.append(1)
            together.append(len(inside))
            for _ in range(4):  # more than twice what a turn lasts
                store.passes(0.2)
            inside.pop()

    replicas = [threading.Thread(target=build) for _ in range(2)]
    for one in replicas:
        one.start()
    for one in replicas:
        one.join()

    assert together == [1, 1]


def test_a_run_that_could_not_begin_leaves_the_environment_free(monkeypatch):
    kept = storage()

    def failing(test_run_id, name, value):
        raise ConnectionError("the store is down")

    with monkeypatch.context() as broken:
        broken.setattr(kept, "_write", failing)
        with pytest.raises(ConnectionError):
            kept.open(a_run("first"), is_exclusive=True)

    kept.open(a_run("second"), is_exclusive=True)


def test_an_execution_that_was_not_kept_is_a_problem_of_the_test(
    environment, application, monkeypatch
):
    operations = environment.operations
    save = operations.storage.save_execution

    def failing(test_run_id, execution):
        raise ConnectionError("the store is down")

    test_run = environment.start_test_run()
    monkeypatch.setattr(operations.storage, "save_execution", failing)
    with application.payments.context({"correlation_id": test_run.test_run_id}):
        application.payments(CommandCreatePayment(member_name="María", amount=1))
    monkeypatch.setattr(operations.storage, "save_execution", save)

    problems = environment.finish_test_run().problems
    assert any("CommandCreatePayment was not kept" in one for one in problems)


# What a patch accepts


@pytest.mark.parametrize(
    "source",
    [
        'lambda: int(Decimal("1e999999999"))',
        'lambda: round(Decimal("1e999999999"))',
        "lambda: round(5, -999999999)",
    ],
)
def test_an_expression_makes_no_endless_number(source):
    with pytest.raises(InvalidMonkeyPatch, match="digits at most"):
        ParsedExpression.parse(source).evaluate({}, {})


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("lambda: f\"{'ok'!r} {'ok'}\"", "'ok' ok"),
        ('lambda: int(Decimal("12.7"))', 12),
        ('lambda: round(Decimal("12.75"), 1)', Decimal("12.8")),
        ("lambda: round(12.7)", 13),
    ],
)
def test_an_expression_computes_as_python_does(source, expected):
    assert ParsedExpression.parse(source).evaluate({}, {}) == expected


def test_a_slice_is_refused_when_the_patch_is_applied():
    with pytest.raises(InvalidMonkeyPatch, match="Slice"):
        ParsedExpression.parse('lambda: "text"[0:1]')


def test_a_function_that_cannot_be_called_as_the_method_is_refused(environment, application):
    def patch(source):
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment,
                behavior=PythonFunction(source),
                must_be_used=False,
            )
        )

    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="is not called as"):
            patch("def replacement(*, request):\n    return None")
        patch("def replacement(another_name):\n    return None")


def test_a_process_runs_no_whole_function_another_one_accepted(environment, application):
    source = 'def replacement(request):\n    return {"is_approved": True}'
    with environment.test_run():
        payment_id = created(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment, behavior=PythonFunction(source)
            )
        )
        environment.operations.patching.configuration.allows_python_functions = False
        with pytest.raises(InvalidMonkeyPatch, match="no whole Python function"):
            application.payments(CommandChargePayment(payment_id=payment_id))


# How a dependency is written


class Catalogue:
    @classmethod
    def from_class(cls) -> str:
        return "class"

    @staticmethod
    def without_owner() -> str:
        return "static"

    def find(self, tags: list[str] = [], *, tenant: str) -> list[str]:  # noqa: B006
        return [*tags, tenant]

    async def itself(self) -> "Catalogue":
        return self


@pytest.fixture
def catalogue_environment(monkeypatch):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "local")
    catalogue = Catalogue()
    context = BoundedContext("shop", log_after_execution=False)
    context.add_dependency("catalogue", catalogue)
    context.add_dependency("waiting", queue.Queue())
    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[context],
        )
    )
    yield environment, context, catalogue
    environment.close()


def test_class_and_static_methods_are_patched_however_they_are_read(catalogue_environment):
    environment, _, catalogue = catalogue_environment
    reference_of = environment.operations.introspection.reference_of
    for owner in (Catalogue, catalogue):
        assert reference_of(owner.from_class).method == "from_class"
        assert reference_of(owner.without_owner).method == "without_owner"


def test_a_dependency_that_answers_itself_asynchronously_stays_wrapped(catalogue_environment):
    _, context, catalogue = catalogue_environment
    wrapped = context.dynamic_dep_registry["catalogue"]
    assert asyncio.run(wrapped.itself()) is wrapped is not catalogue


def test_a_context_without_use_cases_refuses_every_name(catalogue_environment):
    environment, _, _ = catalogue_environment
    with environment.test_run(), pytest.raises(ExecutionNotFound):
        environment.proxy.executions.shop.count_executions("CommandTypo")


def test_the_standard_library_stops_no_client_and_an_optional_argument_is_left_out(
    catalogue_environment,
):
    environment, _, _ = catalogue_environment
    contract = TestEnvironmentServer(environment, "shop").contract()

    assert (
        '{"tenant": tenant, "tags": tags}, list[str], omitted_when_none=("tags",))'
        in python_client(contract)
    )
    written = "\n".join(str(one) for one in javascript_client(contract))
    assert "tags: Array<string> | undefined, tenant: string" in written


# A client whose answers are lost


class PaymentsEnvironment(RemoteTestEnvironment):
    __test__ = False
    alias = "payments"

    def _dependencies(self):
        return None


def test_a_finish_whose_answer_was_lost_is_done_by_the_next_test():
    asked: list[str] = []
    lost = ["finish_test_run"]

    def application(request: httpx.Request) -> httpx.Response:
        operation = request.url.path.rpartition("/")[2]
        asked.append(operation)
        if operation in lost:
            lost.remove(operation)
            raise httpx.ReadError("the connection was cut")
        run = {
            "test_run_id": f"test-run-{len(asked)}",
            "holder": "",
            "started_at": "2026-01-01T00:00:00Z",
        }
        if operation == "start_test_run":
            return httpx.Response(200, json=run)
        report = {
            "test_run": run,
            "target": "local",
            "data_policy": "clean_after_each_test",
            "finished_at": "2026-01-01T00:00:00Z",
            "executions": [],
            "monkey_patches": [],
            "business_rule_violations": [],
            "problems": [],
        }
        return httpx.Response(200, json=report)

    http = httpx.Client(transport=httpx.MockTransport(application))
    environment = PaymentsEnvironment("http://payments", http=http)
    with pytest.raises(TestRunNotOpen):
        environment.data.populate(None)  # type: ignore[arg-type]
    assert asked == []

    with pytest.raises(RemoteEnvironmentNotAnswering), environment.test_run():
        pass
    with environment.test_run():
        pass

    assert asked == [
        "start_test_run",
        "finish_test_run",
        "finish_test_run",
        "start_test_run",
        "finish_test_run",
    ]


def test_a_finished_run_answers_its_report_again(environment):
    test_run_id = environment.operations.start_test_run("one").test_run_id
    first = environment.operations.finish_test_run(test_run_id)
    assert environment.operations.finish_test_run(test_run_id) == first


def test_replacements_are_forgotten_with_their_test(environment, application):
    with environment.test_run():
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment,
                replacement=lambda request: None,
                must_be_used=False,
            )
        )
        assert len(environment.operations.patching._replacements) == 1
    assert environment.operations.patching._replacements == {}


class WhoCreatesData(DataTransferObject):
    is_system: bool


class WhoCreatesDataset(Dataset[WhoCreatesData]):
    def create(self) -> WhoCreatesData:
        return WhoCreatesData(is_system=security.identity.subject == "system")


def test_datasets_and_business_rules_run_as_the_system_and_the_test_as_nobody():
    """An application with permissions refuses an anonymous dataset, and hides rows from a rule."""
    asked = []

    def rule_reads_as_the_system() -> list[str]:
        asked.append(security.identity.subject == "system")
        return []

    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[BoundedContext("guarded", log_after_execution=False)],
            datasets=[WhoCreatesDataset],
            business_rules=[rule_reads_as_the_system],
        )
    )
    with environment.test_run():
        assert environment.data.populate(WhoCreatesDataset()).is_system
        assert security.identity.subject != "system"
    environment.close()

    assert asked and all(asked)


class CommandAskTheBank(DataTransferObject):
    pass


class CommandAnswer(DataTransferObject):
    pass


def test_who_ran_a_use_case_is_known_when_the_context_it_called_fails():
    """Who calls is known once its access was decided, after the use case started; and the failure is
    announced by the use case it began in, never by its caller."""
    access = AccessControl()
    bank = BoundedContext("bank", log_after_execution=False)
    shop = BoundedContext("shop", log_after_execution=False)
    shop.add_dependency("bank", bank)

    @bank.feature(CommandAnswer)
    class Answer(Feature):
        def execute(self, dto: CommandAnswer) -> None:
            raise TimeoutError("no answer")

    @shop.feature(CommandAskTheBank)
    @access.authenticated
    class AskTheBank(Feature):
        bank: BoundedContext

        def execute(self, dto: CommandAskTheBank) -> None:
            self.bank(CommandAnswer())

    access.on(shop)
    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[shop, bank],
        )
    )
    with environment.test_run():
        with security.as_identity(Identity.user("ana")), pytest.raises(TimeoutError):
            shop(CommandAskTheBank())

        asking = environment.proxy.executions.shop.get_last_execution(CommandAskTheBank)
        answering = environment.proxy.executions.bank.get_last_execution(CommandAnswer)
        assert asking.status is ExecutionStatus.INTERRUPTED
        assert asking.context.user_id == "ana"
        assert answering.error is not None and answering.error.type == "TimeoutError"
    environment.close()
