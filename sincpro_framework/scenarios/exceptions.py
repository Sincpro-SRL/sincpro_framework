"""The errors of the scenarios: a door that answered with a failure, and a scenario written
against a door that cannot carry it."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from sincpro_framework.exceptions import ProgrammingError

if TYPE_CHECKING:
    from sincpro_framework.common.failures import Problem
    from sincpro_framework.scenarios.doors import DoorKind


class Refused(Exception):
    """A door answered the use case with a failure — the `Problem` every wire tells, the same
    whichever door answered, so a scenario asserts it once for all of them.

        with pytest.raises(Refused) as refused:
            door(CommandCollect(member_id="M-1", dues=2))
        assert refused.value.problem.kind is FailureKind.CONFLICT

    Context: not a failure of the framework — what the system answered, seen from the test.
    `told` is the failure as the wire sent it (a REST body, a JSON-RPC `data`, an MCP tool's
    structured content), for the members a wire adds of its own.
    """

    def __init__(self, door: "DoorKind", problem: "Problem", told: Mapping[str, Any]):
        self.door = door
        self.problem = problem
        self.told = dict(told)
        detail = f": {problem.detail}" if problem.detail else ""
        super().__init__(f"{door} refused it — {problem.kind} ({problem.reason}){detail}")


__all__ = ["ProgrammingError", "Refused"]
