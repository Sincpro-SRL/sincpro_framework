"""A whole bounded context down, and a database that refuses to write: what a use case leaves then."""

from contextvars import Context

import pytest
from sqlalchemy.exc import OperationalError

from sincpro_framework.test_environment import (
    CallOriginal,
    ErrorKind,
    InvalidConfiguration,
    InvalidMonkeyPatch,
    MonkeyPatch,
    Outage,
    TestRunFailed,
)

from .declared_environment import pending_payment_dataset
from .payments_application import (
    ChargePaymentRequest,
    CommandChargePayment,
    CommandCreatePayment,
    CommandNotifyMember,
)


def write_without_changing(application) -> None:
    with application.database.engine.begin() as connection:
        connection.exec_driver_sql("UPDATE payment SET amount = amount")


def test_every_method_of_a_bounded_context_raises_while_it_is_down(environment, application):
    with environment.test_run():
        payment = environment.data.populate(pending_payment_dataset(application)())
        environment.proxy.apply_outage(
            Outage(environment.proxy.dependencies.payments, error=ErrorKind.CONNECTION_ERROR)
        )
        with pytest.raises(ConnectionError):
            application.payments(CommandChargePayment(payment_id=payment.payment_id))
        application.notifications(CommandNotifyMember(payment_id="other"))  # it is up

        environment.proxy.remove_monkey_patches()
        application.payments(CommandChargePayment(payment_id=payment.payment_id))


def test_one_dependency_is_down_whichever_of_its_methods_is_called(environment, application):
    with environment.test_run():
        payment = environment.data.populate(pending_payment_dataset(application)())
        environment.proxy.apply_outage(
            Outage(application.gateway, error=ErrorKind.TIMEOUT, message="the bank is down")
        )
        with (
            environment.data.verify_unchanged(),
            pytest.raises(TimeoutError, match="the bank is down"),
        ):
            application.payments(CommandChargePayment(payment_id=payment.payment_id))


def test_a_method_comes_back_before_the_rest(environment, application):
    with environment.test_run():
        payment = environment.data.populate(pending_payment_dataset(application)())
        environment.proxy.apply_outage(Outage(application.gateway, error=ErrorKind.TIMEOUT))
        with pytest.raises(TimeoutError):
            application.payments(CommandChargePayment(payment_id=payment.payment_id))
        environment.proxy.apply_monkey_patch(
            MonkeyPatch(method=application.gateway.charge_payment, behavior=CallOriginal())
        )
        application.payments(CommandChargePayment(payment_id=payment.payment_id))


def test_an_outage_nobody_met_fails_the_test_once(environment, application):
    with pytest.raises(TestRunFailed) as failed, environment.test_run():
        environment.proxy.apply_outage(Outage(application.gateway, error=ErrorKind.TIMEOUT))
    assert str(failed.value).count("outage") == 1
    assert "payments.payment_gateway" in str(failed.value)


def test_an_outage_of_nothing_is_refused(environment):
    with environment.test_run(), pytest.raises(InvalidMonkeyPatch, match="no dependency"):
        environment.proxy.apply_outage(Outage(object(), error=ErrorKind.TIMEOUT))


def test_a_table_refuses_what_is_written_and_nothing_is_kept(environment, application):
    with environment.test_run():
        payment = environment.data.populate(pending_payment_dataset(application)())
        with (
            environment.data.verify_unchanged(),
            environment.data.reject_writes("payment"),
            pytest.raises(OperationalError, match="writes to payment are rejected"),
        ):
            application.payments(CommandChargePayment(payment_id=payment.payment_id))
        application.payments(CommandChargePayment(payment_id=payment.payment_id))


def test_only_what_the_test_run_writes_is_rejected(environment, application):
    with environment.test_run():
        with environment.data.reject_writes("payment"):
            with pytest.raises(OperationalError):
                application.payments(CommandCreatePayment(member_name="Ana", amount=1))
            somebody_else = Context()  # a request that says it is of no test
            somebody_else.run(write_without_changing, application)


def test_a_table_nobody_wrote_to_fails_the_test(environment):
    with pytest.raises(TestRunFailed, match="nothing was written to payment"):
        with environment.test_run(), environment.data.reject_writes("payment"):
            pass


def test_a_table_that_is_not_there_is_refused(environment):
    with environment.test_run():
        with pytest.raises(InvalidConfiguration, match="stock.*payment"):
            with environment.data.reject_writes("stock"):
                pass


def test_a_whole_outage_is_asked_with_the_request_of_the_dependency(environment, application):
    """The error is one the dependency raises: another is refused, and nothing is patched."""
    with environment.test_run():
        with pytest.raises(InvalidMonkeyPatch, match="raises no 'Unknown'"):
            environment.proxy.apply_outage(Outage(application.gateway, error="Unknown"))
        assert environment.proxy.get_monkey_patches() == []
        request = ChargePaymentRequest(payment_id="p", amount=1)
        assert application.gateway.charge_payment(request).is_approved
