"""A dependency simulated: what the use case meets when somebody else refuses, is silent or is
late — in the service's own process, with nothing patched."""

import asyncio
import time
from datetime import timedelta
from typing import Any

import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.testing import (
    FlowStep,
    Simulation,
    TestEnvironment,
    TestExposure,
    exceptions,
)


class CommandCharge(DataTransferObject):
    amount: int = 100


class GatewayClosed(Exception):
    """The gateway takes no payments now."""


class Gateway:
    """What a payment goes through outside the service."""

    def __init__(self) -> None:
        self.charged: list[int] = []
        self.address = "https://gateway"

    @property
    def balance(self) -> int:
        raise AssertionError("nobody asked for the balance")

    def charge(self, amount: int) -> str:
        self.charged.append(amount)
        return f"receipt-{len(self.charged)}"

    async def refund(self, amount: int) -> str:
        return "refunded"


class Charging:
    """A context whose use case charges, trying twice, with its gateway watched."""

    def __init__(self) -> None:
        self.bus = UseFramework("charging", log_after_execution=False)
        self.gateway = Gateway()
        self.bus.add_dependency("gateway", self.gateway)

        @self.bus.feature(CommandCharge)
        class Charge(Feature):
            gateway: Gateway

            def execute(self, dto: CommandCharge) -> str:
                try:
                    return self.gateway.charge(dto.amount)
                except ConnectionError:
                    return self.gateway.charge(dto.amount)

        exposure = TestExposure(self.bus)
        exposure.watch("gateway")
        self.environment = TestEnvironment(buses=[self.bus], exposures=[exposure])

    def simulate(self, method: str, simulation: Simulation) -> None:
        self.environment.simulate(self.bus, "gateway", method, simulation)

    def step(self) -> FlowStep:
        return self.environment.flow().of(CommandCharge)[-1]


@pytest.fixture
def charging():
    charging = Charging()
    charging.environment.prepare()
    charging.environment.begin_test()
    yield charging
    charging.environment.end_test()


def test_a_simulated_answer_reaches_the_use_case_and_not_the_dependency(charging):
    charging.simulate("charge", Simulation(answer="receipt-simulated"))

    assert charging.bus(CommandCharge(), str) == "receipt-simulated"
    assert charging.gateway.charged == []
    (call,) = charging.step().calls
    assert (call.method, call.simulated, call.answer) == ("charge", True, "receipt-simulated")
    assert charging.step().as_json()["calls"][0]["simulated"] is True


def test_a_failure_that_ends_shows_what_the_use_case_does_about_it(charging):
    charging.simulate("charge", Simulation(failure=ConnectionError("no route"), times=1))

    assert charging.bus(CommandCharge(), str) == "receipt-1"
    failed, answered = charging.step().calls
    assert (failed.failure, failed.simulated) == ("ConnectionError: no route", True)
    assert (answered.answer, answered.simulated) == ("receipt-1", False)
    assert "simulated" not in charging.step().as_json()["calls"][1]


def test_an_error_of_the_dependency_fails_the_use_case_as_the_real_one_would(charging):
    charging.simulate("charge", Simulation(failure=GatewayClosed("until monday")))

    for _ in range(2):
        with pytest.raises(GatewayClosed, match="until monday"):
            charging.bus(CommandCharge())
    (call,) = charging.step().calls
    assert (call.failure, charging.step().outcome) == (
        "GatewayClosed: until monday",
        "failed",
    )


def test_a_late_answer_is_the_real_one(charging):
    late = Simulation(delay=timedelta(milliseconds=60), call_through=True)
    charging.simulate("charge", late)

    started = time.perf_counter()
    assert charging.bus(CommandCharge(), str) == "receipt-1"
    assert time.perf_counter() - started >= 0.06


def test_the_counted_ones_run_first_and_a_new_standing_one_replaces_the_last(charging):
    charging.simulate("charge", Simulation(answer="always"))
    charging.simulate("charge", Simulation(answer="first", times=1))
    charging.simulate("charge", Simulation(answer="next", times=2))
    charging.simulate("charge", Simulation(answer="for good"))

    answers = [charging.bus(CommandCharge(), str) for _ in range(5)]

    assert answers == ["first", "next", "next", "for good", "for good"]


def test_an_awaited_method_is_simulated_awaited(charging):
    async def refunds() -> list[Any]:
        gateway = charging.bus.deps.gateway
        charging.simulate("refund", Simulation(answer="simulated", times=1))
        late = Simulation(delay=timedelta(milliseconds=5), call_through=True, times=1)
        charging.simulate("refund", late)
        charging.simulate("refund", Simulation(failure=GatewayClosed("closed")))
        answered = [await gateway.refund(1), await gateway.refund(1)]
        with pytest.raises(GatewayClosed):
            await gateway.refund(1)
        return answered

    assert asyncio.run(refunds()) == ["simulated", "refunded"]


class Courier:
    """A dependency that is called itself, and awaited."""

    async def __call__(self, parcel: str) -> str:
        return f"{parcel} delivered"


def test_a_dependency_that_is_called_itself_is_simulated_as_call():
    shipping = UseFramework("shipping", log_after_execution=False)
    shipping.add_dependency("courier", Courier())
    exposure = TestExposure(shipping)
    exposure.watch("courier")
    environment = TestEnvironment(buses=[shipping], exposures=[exposure])
    environment.prepare()

    assert list(exposure.methods("courier")) == ["call"]
    environment.simulate(shipping, "courier", "call", Simulation(answer="lost", times=1))

    async def delivering() -> list[str]:
        courier = shipping.deps.courier
        return [await courier("a box"), await courier("a box")]

    assert asyncio.run(delivering()) == ["lost", "a box delivered"]


def test_nothing_is_simulated_in_the_next_test(charging):
    charging.simulate("charge", Simulation(answer="simulated"))
    charging.environment.end_test()
    charging.environment.begin_test()

    assert charging.bus(CommandCharge(), str) == "receipt-1"

    charging.simulate("charge", Simulation(answer="simulated"))
    charging.environment.reset()
    assert charging.bus(CommandCharge(), str) == "receipt-2"


@pytest.mark.parametrize(
    ("dependency", "method", "told"),
    [
        ("gateway", "chrage", "has no method 'chrage': it has charge, refund"),
        ("gateway", "__repr__", "has no method '__repr__'"),
        ("mailer", "send", "watches no dependency 'mailer': it watches gateway"),
    ],
)
def test_what_is_not_there_to_simulate_is_refused_saying_what_is(
    charging, dependency, method, told
):
    with pytest.raises(exceptions.NotExposed, match=told):
        charging.environment.simulate(charging.bus, dependency, method, Simulation())


def test_a_simulation_that_contradicts_itself_is_refused():
    with pytest.raises(exceptions.ProgrammingError, match="one call or more"):
        Simulation(times=0)
    with pytest.raises(exceptions.ProgrammingError, match="not both"):
        Simulation(failure=GatewayClosed(), call_through=True)
