"""`Simulation`: what a watched dependency does instead of its own work, until the test ends.

    Simulation(answer={"status": "approved"})              answers this; the real one is not reached
    Simulation(failure=TimeoutError("no answer"), times=2)  fails twice, then works as always
    Simulation(delay=timedelta(seconds=3), call_through=True)   the real one, three seconds late

Context: a flow that depends on somebody else — a payment gateway, a mail server — is tested in the
cases the other side cannot be asked for: it refuses, it does not answer, it answers late. The
service runs its own code up to the dependency's method, so its retries, its circuit breaker and
its compensations are what the test proves.

Those with `times` run first, in the order they were added; then the one without, if any; then the
dependency itself. Adding another without `times` replaces the one there was.
"""

import asyncio
import inspect
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sincpro_framework.testing.domain import exceptions


@dataclass
class Simulation:
    """What one method of a watched dependency does when it is called."""

    answer: Any = None
    """What it answers, handed to the use case as it is."""
    failure: BaseException | None = None
    """What it raises instead of answering — each call one of its own, equal to this."""
    delay: timedelta = timedelta()
    """How long it takes before it answers, fails or runs."""
    times: int | None = None
    """How many calls it stands for — `None`, every one until the test ends."""
    call_through: bool = False
    """Whether the dependency itself runs, once the delay passed."""

    def __post_init__(self) -> None:
        if self.times is not None and self.times < 1:
            raise exceptions.ProgrammingError(
                f"a simulation stands for one call or more, not {self.times}"
            )
        if self.call_through and self.failure is not None:
            raise exceptions.ProgrammingError(
                "a simulation fails or lets the dependency run (call_through), not both"
            )

    def _raised(self, failure: BaseException) -> BaseException:
        """A new error equal to `failure`, as a dependency raises one per call: an error says
        where it was raised, and a failure is announced once per error."""
        raised = type(failure).__new__(type(failure), *failure.args)
        raised.__dict__.update(vars(failure))
        return raised

    def standing_for(self, function: Callable[..., Any]) -> Callable[..., Any]:
        """What runs in place of `function` — awaited when `function` is."""

        def ended(*args: Any, **kwargs: Any) -> Any:
            if self.failure is not None:
                raise self._raised(self.failure)
            return function(*args, **kwargs) if self.call_through else self.answer

        async def awaited(*args: Any, **kwargs: Any) -> Any:
            await asyncio.sleep(self.delay.total_seconds())
            answered = ended(*args, **kwargs)
            return await answered if self.call_through else answered

        def called(*args: Any, **kwargs: Any) -> Any:
            time.sleep(self.delay.total_seconds())
            return ended(*args, **kwargs)

        is_awaited = any(
            inspect.iscoroutinefunction(one) for one in (function, type(function).__call__)
        )
        return awaited if is_awaited else called


class Simulations:
    """What is simulated of one dependency, by method."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counted: dict[str, list[tuple[Simulation, int]]] = {}
        self._standing: dict[str, Simulation] = {}

    def add(self, method: str, simulation: Simulation) -> None:
        """Simulate the next calls of `method`."""
        with self._lock:
            if simulation.times is None:
                self._standing[method] = simulation
            else:
                self._counted.setdefault(method, []).append((simulation, simulation.times))

    def next_of(self, method: str) -> Simulation | None:
        """What this call of `method` does, counted — `None`, the dependency itself."""
        with self._lock:
            counted = self._counted.get(method)
            if not counted:
                return self._standing.get(method)
            simulation, left = counted.pop(0)
            if left > 1:
                counted.insert(0, (simulation, left - 1))
            return simulation

    def clear(self) -> None:
        """Nothing simulated: every call reaches the dependency."""
        with self._lock:
            self._counted.clear()
            self._standing.clear()
