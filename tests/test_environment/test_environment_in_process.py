"""The test environment inside the application's own process: Plan, Do, Check, Act."""

import asyncio
import threading
from datetime import timedelta
from time import perf_counter
from unittest.mock import Mock

import pytest

from sincpro_framework.context import carrying
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import (
    CallOriginal,
    DataPolicy,
    DelayResponse,
    EnvironmentInUse,
    EnvironmentTarget,
    ErrorKind,
    ExecutionNotFound,
    ExecutionStatus,
    ExistingDataIsPreserved,
    InvalidConfiguration,
    InvalidMonkeyPatch,
    LogCall,
    MonkeyPatch,
    MonkeyPatchResponseMismatch,
    PauseCall,
    PythonExpression,
    PythonFunction,
    RaiseError,
    ReturnResponse,
    SequentialBehaviors,
    StoredDataChanged,
    TestEnvironmentConfiguration,
    TestRunFailed,
)

from .declared_environment import declare_environment
from .payments_application import (
    ChargePaymentRequest,
    ChargePaymentResponse,
    CommandChargePayment,
    CommandCreatePayment,
    CommandNotifyMember,
    PaymentGateway,
    PaymentStatus,
    ResponsePayment,
)


def pending_payment(environment, amount=150):
    dataset = environment.configuration.datasets[0]
    return environment.data.populate(dataset(amount=amount)).payment_id


def charge(application, payment_id) -> ResponsePayment:
    return application.payments(CommandChargePayment(payment_id=payment_id), ResponsePayment)


# Do and check


def test_what_ran_is_read_by_bounded_context_and_across_all_of_them(environment, application):
    with environment.test_run():
        payment_id = pending_payment(environment)
        with carrying({"user_id": "ana", "tenant_id": "la-paz"}):
            charge(application, payment_id)

        executions = environment.proxy.executions
        assert executions.payments.count_executions(CommandChargePayment) == 1
        assert executions.payments.was_executed("CommandChargePayment")
        assert executions.payments.get_execution_order() == [
            "CommandCreatePayment",
            "CommandChargePayment",
        ]
        assert executions.notifications.get_execution_order() == ["CommandNotifyMember"]
        assert executions.get_execution_order() == [
            "payments.CommandCreatePayment",
            "payments.CommandChargePayment",
            "notifications.CommandNotifyMember",
        ]
        last = executions.payments.get_last_execution(CommandChargePayment)
        assert last.status is ExecutionStatus.COMPLETED
        assert (last.context.user_id, last.context.tenant_id) == ("ana", "la-paz")
        assert last.response["authorization_code"] == "REAL"
        assert any("UPDATE payment" in one.sql for one in last.sql_statements)
        assert environment.proxy.context.get_value("user_id", CommandChargePayment) == "ana"
        gateway = environment.proxy.dependencies.payments.payment_gateway
        (call,) = environment.proxy.get_dependency_calls(gateway.charge_payment)
        assert call.arguments["request"]["amount"] == 150
        assert call.arguments["request"]["token"] == "<hidden>"
        assert (
            environment.proxy.dependencies.payment_queries.get_payment_status(payment_id)
            is PaymentStatus.PAID
        )


def test_a_use_case_no_context_has_is_refused_and_not_counted_as_zero(environment):
    with environment.test_run():
        with pytest.raises(ExecutionNotFound, match="has no use case CommandChrage"):
            environment.proxy.executions.payments.count_executions("CommandChrage")
        with pytest.raises(ExecutionNotFound, match="what ran: nothing"):
            environment.proxy.executions.payments.get_last_execution(CommandChargePayment)


def test_what_runs_outside_a_test_run_is_not_recorded(environment, application):
    environment.operations.prepare()
    created = application.payments(
        CommandCreatePayment(member_name="Otro", amount=1), ResponsePayment
    )
    with environment.test_run():
        assert environment.proxy.executions.get_executions() == []
    assert created.status is PaymentStatus.PENDING


def test_a_failure_says_its_type_and_the_one_it_went_through_is_not_running(
    environment, application
):
    gateway = application.gateway
    with environment.test_run():
        payment_id = pending_payment(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT))
        )
        with pytest.raises(TimeoutError):
            charge(application, payment_id)
        failed = environment.proxy.executions.payments.wait_until_completed(
            CommandChargePayment
        )
        assert failed.status is ExecutionStatus.FAILED
        assert failed.error is not None and failed.error.type == "TimeoutError"
        assert environment.proxy.count_dependency_calls(gateway.charge_payment) == 1
        assert (
            environment.proxy.dependencies.payment_queries.get_payment_status(payment_id)
            is PaymentStatus.PENDING
        )


# Monkey patches


@pytest.mark.parametrize("read", ["environment", "typed", "own object", "class"])
def test_a_method_is_the_same_however_it_is_read(environment, application, read):
    method = {
        "environment": lambda: environment.proxy.dependencies.payments.payment_gateway.charge_payment,
        "typed": lambda: environment.get_dependency(PaymentGateway).charge_payment,
        "own object": lambda: application.payments.deps.payment_gateway.charge_payment,
        "class": lambda: PaymentGateway.charge_payment,
    }[read]()
    with environment.test_run():
        payment_id = pending_payment(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=method,
                behavior=ReturnResponse(ChargePaymentResponse(is_approved=False)),
            )
        )
        assert charge(application, payment_id).status is PaymentStatus.REJECTED
        assert application.gateway.charged == []


def test_a_native_function_stands_for_the_method(environment, application):
    def reject_large_payments(request: ChargePaymentRequest) -> ChargePaymentResponse:
        return ChargePaymentResponse(is_approved=request.amount < 100)

    with environment.test_run():
        small, large = pending_payment(environment, 50), pending_payment(environment, 500)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment, replacement=reject_large_payments
            )
        )
        assert charge(application, small).status is PaymentStatus.PAID
        assert charge(application, large).status is PaymentStatus.REJECTED


def test_an_expression_answers_the_type_the_method_declares(environment, application):
    source = (
        'lambda request: {"is_approved": request.amount < 100, '
        '"authorization_code": f"T-{request.amount}"}'
    )
    with environment.test_run():
        payment_id = pending_payment(environment, 50)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment, behavior=PythonExpression(source)
            )
        )
        assert charge(application, payment_id).authorization_code == "T-50"


def test_an_expression_raises_and_calls_the_original(environment, application):
    source = (
        'lambda request: raise_error("InsufficientFunds", "no money") '
        "if request.amount > 100 else call_original()"
    )
    from .payments_application import InsufficientFunds

    with environment.test_run():
        small, large = pending_payment(environment, 50), pending_payment(environment, 500)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment, behavior=PythonExpression(source)
            )
        )
        assert charge(application, small).authorization_code == "REAL"
        with pytest.raises(InsufficientFunds, match="no money"):
            charge(application, large)


@pytest.mark.parametrize(
    "source",
    [
        "lambda request: __import__('os').system('id')",
        "lambda request: request.__class__",
        "lambda request: request.model_dump()",
        "lambda request: [one for one in (1, 2)]",
        "lambda request: open('/etc/passwd')",
        "lambda request: (lambda: 1)()",
        "lambda request: 9 ** 9 ** 9",
        "lambda request: f'{request.amount:>99999999}'",
        "lambda request: other",
        "lambda: {}",
        "request",
        "lambda request: raise ValueError()",
    ],
)
def test_an_expression_reaches_nothing_but_its_arguments(environment, application, source):
    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch):
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=application.gateway.charge_payment,
                    behavior=PythonExpression(source),
                )
            )


def test_a_whole_function_runs_only_where_it_is_allowed(tmp_path, environment, application):
    source = """
import math

def replacement(request):
    if request.amount > 100:
        return {"is_approved": False}
    return {"is_approved": True, "authorization_code": str(math.floor(9.7))}
"""
    patch = MonkeyPatch(
        method=application.gateway.charge_payment, behavior=PythonFunction(source)
    )
    with environment.test_run():
        payment_id = pending_payment(environment, 50)
        environment.proxy.apply_monkey_patch(patch)
        assert charge(application, payment_id).authorization_code == "9"
    environment.configuration.allows_python_functions = False
    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="runs no whole Python function"):
            environment.proxy.apply_monkey_patch(patch)


@pytest.mark.parametrize(
    ("data_policy", "allows_python_functions"),
    [(DataPolicy.CLEAN_AFTER_EACH_TEST, False), (DataPolicy.PRESERVE_EXISTING_DATA, True)],
)
def test_staging_never_accepts_functions_nor_cleaning(
    application, data_policy, allows_python_functions
):
    with pytest.raises(InvalidConfiguration):
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.STAGING,
            data_policy=data_policy,
            bounded_contexts=[application.payments],
            allows_python_functions=allows_python_functions,
        )


def test_behaviors_follow_one_another_and_the_last_one_stays(environment, application):
    with environment.test_run():
        payment_id = pending_payment(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment,
                behavior=SequentialBehaviors(
                    [RaiseError(ErrorKind.CONNECTION_ERROR), CallOriginal()]
                ),
            )
        )
        with pytest.raises(ConnectionError):
            charge(application, payment_id)
        assert charge(application, payment_id).authorization_code == "REAL"
        assert charge(application, payment_id).authorization_code == "REAL"


def test_a_patch_stands_for_so_many_calls(environment, application):
    with environment.test_run():
        payment_id = pending_payment(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment,
                behavior=ReturnResponse(ChargePaymentResponse(is_approved=False)),
                maximum_calls=1,
            )
        )
        assert charge(application, payment_id).status is PaymentStatus.REJECTED
        assert charge(application, payment_id).status is PaymentStatus.PAID
        (applied,) = environment.proxy.get_monkey_patches()
        assert (applied.behavior, applied.number_of_calls) == ("return_response", 1)


def test_an_answer_of_another_type_is_refused_when_it_is_applied(environment, application):
    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="is_approved"):
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=application.gateway.charge_payment,
                    behavior=ReturnResponse({"approved": True}),  # type: ignore[arg-type]
                )
            )
        with pytest.raises(InvalidMonkeyPatch, match="raises no 'NoMoney'"):
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=application.gateway.charge_payment, behavior=RaiseError("NoMoney")
                )
            )
        with pytest.raises(InvalidMonkeyPatch, match="no method of a dependency"):
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(method=len, behavior=CallOriginal())
            )


def test_an_answer_of_another_type_fails_the_test_even_when_the_application_hides_it(
    environment, application
):
    with pytest.raises(TestRunFailed, match="is_approved"):
        with environment.test_run():
            payment_id = pending_payment(environment)
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=application.gateway.charge_payment,
                    behavior=PythonExpression('lambda request: {"approved": True}'),
                )
            )
            with pytest.raises(MonkeyPatchResponseMismatch):
                charge(application, payment_id)


def test_a_patch_nobody_used_fails_the_test(environment, application):
    def patch(must_be_used):
        return MonkeyPatch(
            method=application.gateway.charge_payment,
            behavior=CallOriginal(),
            must_be_used=must_be_used,
        )

    with environment.test_run():
        environment.proxy.apply_monkey_patch(patch(must_be_used=False))
    with pytest.raises(TestRunFailed, match="never used"):
        with environment.test_run():
            environment.proxy.apply_monkey_patch(patch(must_be_used=True))


def test_a_patch_ends_with_its_test_even_when_it_fails(environment, application):
    with pytest.raises(AssertionError, match="the test's own"):
        with environment.test_run():
            pending_payment(environment)
            environment.proxy.apply_monkey_patch(
                MonkeyPatch(
                    method=application.gateway.charge_payment,
                    behavior=RaiseError(ErrorKind.TIMEOUT),
                )
            )
            raise AssertionError("the test's own")
    with environment.test_run():
        assert charge(application, pending_payment(environment)).status is PaymentStatus.PAID


def test_an_async_method_is_patched_too(environment, application):
    with environment.test_run():
        gateway = application.payments.deps.payment_gateway
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=gateway.refund_payment,
                behavior=ReturnResponse(ChargePaymentResponse(is_approved=False)),
            )
        )
        assert asyncio.run(gateway.refund_payment("P-1")).is_approved is False
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=gateway.refund_payment,
                behavior=PythonExpression("lambda payment_id: call_original()"),
            )
        )
        assert asyncio.run(gateway.refund_payment("P-1")).authorization_code == "P-1"


def test_a_call_is_delayed_and_logged_without_its_secrets(environment, application):
    with environment.test_run():
        payment_id = pending_payment(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment,
                behavior=SequentialBehaviors([DelayResponse(0.2), LogCall()]),
            )
        )
        started = perf_counter()
        charge(application, payment_id)
        assert perf_counter() - started >= 0.2
        charge(application, payment_id)
        logged = environment.proxy.executions.payments.get_last_execution(
            CommandChargePayment
        ).log_entries
        (line,) = [one for one in logged if "charge_payment" in one.message]
        assert line.fields["arguments"]["request"]["token"] == "<hidden>"
        assert line.fields["response"]["authorization_code"] == "REAL"


def test_a_call_waits_for_the_test_to_resume_it(environment, application):
    with environment.test_run() as test_run:
        payment_id = pending_payment(environment)
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(
                method=application.gateway.charge_payment, behavior=PauseCall("charging")
            )
        )

        def charging():
            with carrying({"correlation_id": test_run.test_run_id}):
                charge(application, payment_id)

        running = threading.Thread(target=charging)
        running.start()
        environment.proxy.wait_until_paused("charging")
        queries = environment.proxy.dependencies.payment_queries
        assert queries.get_payment_status(payment_id) is PaymentStatus.PENDING
        environment.proxy.resume_call("charging")
        environment.proxy.executions.payments.wait_until_completed(CommandChargePayment)
        running.join()
        assert queries.get_payment_status(payment_id) is PaymentStatus.PAID


# Data


def test_the_data_is_cleaned_after_each_test(environment):
    with environment.test_run():
        payment_id = pending_payment(environment)
    with environment.test_run():
        with pytest.raises(Exception):
            environment.proxy.dependencies.payment_queries.get_payment_status(payment_id)


def test_what_changed_where_nothing_had_to_is_said(environment):
    with environment.test_run():
        payment_id = pending_payment(environment)
        with environment.data.verify_unchanged(), pytest.raises(ZeroDivisionError):
            raise ZeroDivisionError
        with pytest.raises(StoredDataChanged, match="table payments?: 1 added or changed, 0"):
            with environment.data.verify_unchanged():
                pending_payment(environment)
        with pytest.raises(StoredDataChanged) as changed:
            with environment.data.verify_unchanged():
                pending_payment(environment)
                raise KeyError("half way")
        assert isinstance(changed.value.__cause__, KeyError)
        assert environment.proxy.dependencies.payment_queries.get_payment_status(payment_id)


def test_what_created_the_data_is_told_apart_from_what_the_test_did(environment, application):
    with environment.test_run():
        payment_id = pending_payment(environment)
        charge(application, payment_id)
        created, charged, notified = environment.proxy.executions.get_executions()
        summary = environment.create_report().summary()

    assert created.dataset == "PendingPaymentDataset"
    assert (charged.dataset, notified.dataset) == ("", "")
    assert list(created.context.values) == list(charged.context.values)
    assert "PendingPaymentDataset: 1 executions" in summary
    assert "CommandCreatePayment" not in summary and "CommandChargePayment" in summary


def test_an_end_that_fails_does_not_hide_what_the_test_found(environment, monkeypatch):
    with monkeypatch.context() as patched, pytest.raises(AssertionError) as failed:
        with environment.test_run():
            patched.setattr(
                environment.operations._clean_state, "end", Mock(side_effect=OSError("disk"))
            )
            raise AssertionError("what the test found")

    assert str(failed.value) == "what the test found"
    assert "the test run did not end well: OSError: disk" in failed.value.__notes__[-1]


def test_a_broken_business_rule_fails_the_test(environment):
    with pytest.raises(TestRunFailed, match="no_payment_is_negative"):
        with environment.test_run():
            pending_payment(environment, amount=-1)


def test_one_test_at_a_time_where_the_data_is_cleaned(environment):
    operations = environment.operations
    first = operations.start_test_run("first")
    with pytest.raises(EnvironmentInUse, match="first is testing"):
        operations.start_test_run("second")
    operations.finish_test_run(first.test_run_id)
    operations.finish_test_run(operations.start_test_run("second").test_run_id)


@pytest.fixture
def staging(application, monkeypatch):
    local = declare_environment(application)
    local.operations.prepare()
    application.payments(CommandCreatePayment(member_name="Real", amount=-5), ResponsePayment)
    local.close()
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "staging")
    declared = declare_environment(
        application,
        EnvironmentTarget.STAGING,
        DataPolicy.PRESERVE_EXISTING_DATA,
        allows_python_functions=False,
    )
    yield declared
    declared.close()


def test_staging_keeps_every_row_and_its_old_mistakes_are_not_the_tests(staging, application):
    rows = staging.configuration.databases[0].rows
    with staging.test_run():
        pending_payment(staging)
        for refused in (
            staging.data.clean,
            staging.proxy.cache.clear,
            staging.data.verify_unchanged().__enter__,
        ):
            with pytest.raises(ExistingDataIsPreserved):
                refused()
    assert [one["member_name"] for one in rows("payment")] == ["Real", "María"]


def test_two_tests_on_staging_do_not_see_each_other(staging, application):
    operations = staging.operations
    reference = operations.introspection.reference_of(application.gateway.charge_payment)
    first, second = operations.start_test_run("one"), operations.start_test_run("two")
    operations.apply_monkey_patch(first.test_run_id, reference, RaiseError(ErrorKind.TIMEOUT))
    created = application.payments(
        CommandCreatePayment(member_name="Ana", amount=5), ResponsePayment
    )
    with carrying({"correlation_id": first.test_run_id}), pytest.raises(TimeoutError):
        charge(application, created.payment_id)
    with carrying({"correlation_id": second.test_run_id}):
        assert charge(application, created.payment_id).status is PaymentStatus.PAID
    assert charge(application, created.payment_id).status is PaymentStatus.PAID
    assert len(operations.get_executions(first.test_run_id)) == 1
    assert len(operations.get_executions(second.test_run_id)) == 2
    operations.finish_test_run(first.test_run_id)
    operations.finish_test_run(second.test_run_id)


# Plan


def test_readiness_says_what_is_missing(tmp_path):
    from .payments_application import build_application

    declared = declare_environment(
        build_application(f"sqlite:///{tmp_path / 'no' / 'such' / 'folder.sqlite3'}")
    )
    readiness = declared.check_readiness()
    declared.close()
    assert not readiness.is_ready
    assert any("unable to open database" in one for one in readiness.missing)


def test_the_target_declared_is_the_one_the_process_was_told(application, monkeypatch):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "ci")
    with pytest.raises(InvalidConfiguration, match="says ci"):
        declare_environment(application)
    monkeypatch.delenv("SINCPRO_TEST_TARGET")
    with pytest.raises(ProgrammingError, match="SINCPRO_TEST_TARGET is not set"):
        declare_environment(application)


def test_a_test_run_keeps_no_more_than_its_maximum(environment, application):
    environment.operations.storage.maximum_executions = 3
    with pytest.raises(TestRunFailed, match="more than 3 executions"):
        with environment.test_run():
            for _ in range(6):
                application.payments(
                    CommandCreatePayment(member_name="Ana", amount=1), ResponsePayment
                )
            assert len(environment.proxy.executions.get_executions()) == 3
    # Only its report, a few minutes, and who built the schema last.
    left = environment.operations.storage.store.keys()
    assert all(":report:" in one or ":turn:last:" in one for one in left), left
    assert not any(":execution" in one or ":patch" in one for one in left)


def test_waiting_for_what_never_runs_says_what_did(environment):
    with environment.test_run():
        pending_payment(environment)
        with pytest.raises(ExecutionNotFound, match=r"CommandCreatePayment \(completed\)"):
            environment.proxy.executions.notifications.wait_until_completed(
                CommandNotifyMember, timeout=timedelta(seconds=0.1)
            )
