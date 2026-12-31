"""A service that only needs the bus pays for nothing else: its dependencies, its Features and
ApplicationServices and the async facade run with no domain layer loaded, no SQLAlchemy installed and
not one warning.

A fresh interpreter, because the claim is about what importing the framework does on its own.
Warnings are errors there, and SQLAlchemy is blocked.
"""

import subprocess
import sys
from pathlib import Path

SERVICE = r"""
import asyncio
import sys

sys.modules["sqlalchemy"] = None

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext


class CommandGreet(DataTransferObject):
    name: str


class CommandGreetTwice(DataTransferObject):
    name: str


class ResponseGreeting(DataTransferObject):
    text: str


bus = BoundedContext("greetings")
bus.add_dependency("greeting", "hello")


@bus.feature(CommandGreet)
class Greet(Feature):
    greeting: str

    def execute(self, dto: CommandGreet) -> ResponseGreeting:
        return ResponseGreeting(text=f"{self.greeting} {dto.name}")


@bus.app_service(CommandGreetTwice)
class GreetTwice(ApplicationService):
    def execute(self, dto: CommandGreetTwice) -> ResponseGreeting:
        once = self.feature_bus.execute(CommandGreet(name=dto.name), ResponseGreeting)
        return ResponseGreeting(text=f"{once.text}, {once.text}")


assert bus(CommandGreet(name="ana"), ResponseGreeting).text == "hello ana"
assert bus(CommandGreetTwice(name="ana"), ResponseGreeting).text == "hello ana, hello ana"
assert asyncio.run(bus.get_async_bus()(CommandGreet(name="bo"), ResponseGreeting)).text == "hello bo"

other_layers = ("sincpro_framework.ddd", "sincpro_framework.data_layer.orm", "sincpro_framework.event_driven")
loaded = sorted(name for name in sys.modules if name.startswith(other_layers))
assert loaded == [], f"the bus alone imported other layers: {loaded}"
assert "sqlalchemy" not in {name.split(".")[0] for name, module in sys.modules.items() if module}

import sincpro_framework.ddd  # noqa: E402  the vocabulary is there when asked for
import sincpro_framework.event_driven  # noqa: E402

try:
    import sincpro_framework.data_layer.orm  # noqa: F401
except ImportError as error:
    assert "sincpro-framework[sqlalchemy]" in str(error), error
else:
    raise AssertionError("the adapter imported without SQLAlchemy")

print("the bus alone ok")
"""


def test_a_service_of_the_bus_alone_runs_without_sqlalchemy_and_without_a_warning():
    """`-W error` turns any warning into a failure, and the blocked `sqlalchemy` proves that a
    service with no persistence does not pay for it."""
    result = subprocess.run(
        [sys.executable, "-W", "error", "-c", SERVICE],
        cwd=str(Path(__file__).resolve().parents[2]),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "the bus alone ok" in result.stdout


DOOR = r"""
import sys

from sincpro_framework.entrypoints import RestGateway, rest

for_nobody = ("sincpro_framework.plugins.conversations", "sincpro_framework.plugins.pipelines")
loaded = sorted(name for name in sys.modules if name.startswith(for_nobody))
assert loaded == [], f"a door imported components the service does not use: {loaded}"

from sincpro_framework.entrypoints import architecture_of  # noqa: E402  there when asked for

assert callable(architecture_of)
print("the door alone ok")
"""


def test_a_service_that_opens_a_door_loads_no_component_it_does_not_use():
    """The map of an architecture reads every component of the framework: only who draws it loads
    them."""
    result = subprocess.run(
        [sys.executable, "-W", "error", "-c", DOOR],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=Path(__file__).resolve().parents[2],
    )
    assert result.returncode == 0, result.stderr
    assert "the door alone ok" in result.stdout
