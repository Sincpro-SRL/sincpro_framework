"""The simulation of one method of a dependency, as an operation a test outside the process calls: typed
by the method it stands for.

    operation = MethodSimulation("payment_gateway", "charge", gateway.charge, failures, add)
    operation.arguments()    {"answer": (Charge | None, None), "failure": (PaymentGatewayFailure…)…}
    operation.run(failure="GatewayClosed", times=2)     the next two calls raise it

Context: what the test sends as the answer is read as what the method says it answers, so the use
case is handed the object it expects and the test's editor knows its fields. A method that does
not say, or answers something no JSON describes, is handed the JSON as it came.
"""

import inspect
from collections.abc import Callable, Mapping
from datetime import timedelta
from enum import StrEnum
from typing import Any, Optional

from pydantic import TypeAdapter

from sincpro_framework.common.naming import pascal
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.simulation import Simulation

NETWORK_FAILURES: Mapping[str, Callable[..., BaseException]] = {
    "TimeoutError": TimeoutError,
    "ConnectionError": ConnectionError,
}
"""What any dependency reached over a network raises, whatever else it declares."""


def _answer_type(function: Callable[..., Any]) -> Any:
    """What `function` answers, when JSON can describe it; `Any` otherwise."""
    try:
        answer = inspect.signature(function, eval_str=True).return_annotation
        if answer is inspect.Signature.empty:
            return Any
        TypeAdapter(answer).json_schema()
    except Exception:
        return Any
    return answer


class MethodSimulation:
    """How a test simulates one method of one watched dependency."""

    def __init__(
        self,
        dependency: str,
        method: str,
        function: Callable[..., Any],
        failures: Mapping[str, Callable[..., BaseException]],
        add: Callable[[str, Simulation], None],
    ) -> None:
        """`failures` are those the dependency declares, by name; `add` puts a simulation in the
        dependency's place."""
        self.dependency = dependency
        self.method = method
        self.answer = _answer_type(function)
        self.failures = {**NETWORK_FAILURES, **failures}
        self.add = add

    def arguments(self) -> dict[str, tuple[Any, Any]]:
        """What the operation takes: each argument of a `Simulation`, typed for this method — with
        no `answer` for one that answers nothing."""
        failure: Any = StrEnum(  # type: ignore[misc]
            f"{pascal(self.dependency)}Failure", {name: name for name in self.failures}
        )
        failure.__doc__ = f"What {self.dependency} raises."
        answers_nothing = self.answer in (None, type(None))
        answer = Any if self.answer is Any else Optional[self.answer]
        return {
            **({} if answers_nothing else {"answer": (answer, None)}),
            "failure": (failure | None, None),
            "message": (str, ""),
            "delay_seconds": (float, 0.0),
            "times": (int | None, None),
            "call_through": (bool, False),
        }

    def _raised(self, name: str, message: str) -> BaseException:
        """The failure named, built: a class with the message, a function on its own."""
        failure = self.failures[name]
        try:
            if isinstance(failure, type):
                return failure(message or f"{name}, simulated by a test")
            return failure()
        except TypeError as error:
            raise exceptions.ProgrammingError(
                f"{name} is not built from a message alone ({error}): declare in "
                "TestExposure.watch(failures=…) a function that builds it"
            ) from error

    def run(
        self,
        answer: Any = None,
        failure: str | None = None,
        message: str = "",
        delay_seconds: float = 0.0,
        times: int | None = None,
        call_through: bool = False,
    ) -> None:
        """Simulate the method from now until the test ends."""
        self.add(
            self.method,
            Simulation(
                answer=answer,
                failure=self._raised(str(failure), message) if failure is not None else None,
                delay=timedelta(seconds=delay_seconds),
                times=times,
                call_through=call_through,
            ),
        )
