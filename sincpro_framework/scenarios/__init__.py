"""Scenarios: behaviour written once and proved through every door a use case is published on,
catalogued as test cases and suites.

    from sincpro_framework.scenarios import Door, Refused, doors

    DOORS = doors([payments], [api, mcp], sends=[CommandCollect])      # bus · rest · mcp

    @pytest.mark.scenario("COB-01", suite="collections")
    @pytest.mark.parametrize("door", DOORS, ids=str)
    def test_the_counter_collects_the_oldest_dues_first(door: Door):
        \"\"\"Given a member with 3 dues owed
        When the counter collects 2
        Then the 2 oldest are covered\"\"\"
        answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
        assert answer.covered == 2

    # conftest.py — the catalog, and selecting by id, suite and door
    pytest_plugins = ("sincpro_framework.scenarios.plugin",)

A scenario is deterministic when what it depends on is: its data set up through the doors, never
inserted by hand; time from a `ManualClock`; the network a double (`ScriptedHttp`); a broker
delivered in order (`RecordingQueue`) — `sincpro_framework.runtime.testing`.

    doors.py        Door, DoorKind, the doors of each wire, and `doors` — which ones a scenario runs through
    catalog.py      Scenario, Step, Outcome — the test cases as the catalog reads them
    plugin.py       the pytest plugin: the `scenario` marker, --scenario, --suite, --door, --scenarios-report
    exceptions.py   Refused — a door answered a failure
"""

from sincpro_framework.scenarios.catalog import (
    Outcome,
    Scenario,
    Step,
    StepKind,
    steps_of,
)
from sincpro_framework.scenarios.doors import (
    BusDoor,
    Door,
    DoorKind,
    McpDoor,
    RestDoor,
    RpcDoor,
    doors,
)
from sincpro_framework.scenarios.exceptions import Refused

__all__ = [
    "BusDoor",
    "Door",
    "DoorKind",
    "McpDoor",
    "Outcome",
    "Refused",
    "RestDoor",
    "RpcDoor",
    "Scenario",
    "Step",
    "StepKind",
    "doors",
    "steps_of",
]
