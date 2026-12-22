"""`TestSystem`: several services, each in a process of its own, under one test.

    with TestSystem.start({"shop": ServiceProcess("tests.shop"), "shipping": ServiceProcess(…)}) as system:
        shop = system.open_environment("shop", ShopTestEnvironment)
        shipping = system.open_environment("shipping", ShippingTestEnvironment)
        with system.test_run("a paid order is shipped"):
            system.http("shop").post("/orders", json={…}).raise_for_status()
            shipping.proxy.executions.shipping.wait_until_completed("CommandShip")

Context: starting the processes, their ports, their logs and their end are `sincpro_framework.testing`'s;
this adds what a test does with them: the typed environment of each, and one run for all.
"""

from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from typing import Any

from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.reports import TestRun
from sincpro_framework.testing.entrypoint import system as started_system


class TestSystem(started_system.TestSystem):
    """The services of a system, and the test environment of each."""

    __test__ = False

    def __init__(self, *declared: Any, **named: Any) -> None:
        """As `sincpro_framework.testing` builds it; use `start` or `from_environment`."""
        super().__init__(*declared, **named)
        self._environments: dict[str, Any] = {}

    def open_environment[Environment](
        self, name: str, environment_type: Callable[..., Environment]
    ) -> Environment:
        """The test environment of the service `name`, as its generated client types it; the same
        one each time, closed with the system.

            payments = system.open_environment("payments", PaymentsTestEnvironment)
        """
        if name not in self.services:
            raise exceptions.InvalidConfiguration(
                f"{name} is no service of this system: it has "
                f"{', '.join(sorted(self.services)) or 'none'} (SINCPRO_TEST_SERVICE__<NAME>)"
            )
        if name not in self._environments:
            opened: Any = environment_type(self.services[name].base_url, token=self._token)
            self._environments[name] = opened
            self._closing.append(opened.close)
        return self._environments[name]

    @contextmanager
    def test_run(self, holder: str = "") -> Generator[TestRun]:
        """One test over every environment opened: the same run in each, and in what `http` calls.
        Ended in all of them whatever happens; one that passed fails when any of them found
        something wrong.

            with system.test_run("a paid order is shipped") as test_run:
                system.http("shop").post("/orders", json={…})
        """
        if not self._environments:
            raise exceptions.InvalidConfiguration(
                "no environment is open: system.open_environment(name, <its generated client>)"
            )
        first, *others = self._environments.values()
        self._begin_a_flow()
        with ExitStack() as every_one:
            run = every_one.enter_context(
                first.test_run(holder, test_run_id=self.correlation_id)
            )
            for one in others:
                every_one.enter_context(one.test_run(holder, test_run_id=run.test_run_id))
            yield run
