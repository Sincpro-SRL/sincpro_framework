"""What day it is, said by the test: the application goes on from there, and is back after it."""

import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.test_environment import (
    DataPolicy,
    EnvironmentTarget,
    ExistingDataIsPreserved,
    InvalidConfiguration,
)

from .declared_environment import declare_environment, pending_payment_dataset
from .payments_application import CommandChargePayment, CommandNotifyMember, mapper

NEW_YEAR = datetime(2031, 12, 31, 23, 50, tzinfo=ZoneInfo("America/La_Paz"))


def is_now(moment: datetime) -> bool:
    return abs(datetime.now(UTC) - moment) < timedelta(seconds=30)


def test_the_application_goes_on_from_the_moment_it_is_told(environment):
    before = datetime.now(UTC)
    with environment.test_run():
        told = environment.clock.travel_to(NEW_YEAR)
        assert is_now(NEW_YEAR) and is_now(told)
        assert date.today() == NEW_YEAR.astimezone().date()
        first = datetime.now(UTC)
        time.sleep(0.01)
        assert datetime.now(UTC) > first

        environment.clock.advance(timedelta(minutes=20))
        assert datetime.now(NEW_YEAR.tzinfo).year == 2032
        environment.clock.advance(timedelta(minutes=-20))
        assert is_now(NEW_YEAR)
    assert is_now(before)


def test_what_measures_how_long_something_takes_is_not_moved(environment):
    with environment.test_run():
        before = time.monotonic()
        environment.clock.travel_to(NEW_YEAR)
        assert time.monotonic() - before < 30


def test_a_failed_test_leaves_the_real_time(environment):
    before = datetime.now(UTC)
    with pytest.raises(ZeroDivisionError), environment.test_run():
        environment.clock.travel_to(NEW_YEAR)
        raise ZeroDivisionError
    assert is_now(before)


def test_the_test_goes_on_years_later_and_its_executions_keep_their_order(
    environment, application
):
    with environment.test_run():
        environment.clock.travel_to(NEW_YEAR)  # far past how long a test run is kept
        payment = environment.data.populate(pending_payment_dataset(application)())
        environment.clock.advance(timedelta(days=-400))
        application.payments(CommandChargePayment(payment_id=payment.payment_id))
        ran = [one.use_case for one in environment.proxy.executions.get_executions()]
        assert ran == ["CommandCreatePayment", "CommandChargePayment", "CommandNotifyMember"]
        assert environment.proxy.executions.notifications.was_executed(CommandNotifyMember)


def test_what_the_application_keeps_expires_when_its_time_comes(environment):
    store = InMemoryKeyValue()
    with environment.test_run():
        store.set("session", b"ana", timedelta(hours=8))
        environment.clock.advance(timedelta(hours=7))
        assert store.get("session") == b"ana"
        environment.clock.advance(timedelta(hours=2))
        assert store.get("session") is None


def test_a_moment_without_its_time_zone_is_refused(environment):
    with environment.test_run(), pytest.raises(InvalidConfiguration, match="time zone"):
        environment.clock.travel_to(datetime(2031, 12, 31))


def test_an_environment_others_use_keeps_the_real_time(application):
    environment = declare_environment(
        application, EnvironmentTarget.LOCAL, DataPolicy.PRESERVE_EXISTING_DATA
    )
    mapper.metadata.create_all(application.database.engine)
    with environment.test_run(), pytest.raises(ExistingDataIsPreserved, match="clock"):
        environment.clock.travel_to(NEW_YEAR)
    environment.close()
