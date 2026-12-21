"""`Seeds`: data sets from zero, by name, set up through the project's own use cases.

    seeds = Seeds()

    @seeds.seed
    def three_members_with_dues() -> dict[str, Any]:
        maria = members(CommandRegisterMember(name="María", code="MFAQ00123"))
        dues(CommandGenerateMonthlyDues(months=["2026-09", "2026-10", "2026-11"]))
        return {"maria": maria.id}

    @seeds.seed
    def a_payment_waiting_for_review() -> dict[str, Any]:
        created = three_members_with_dues()          # one seed builds on another: a call
        payment = payments(CommandPayMonthlyDues(member_id=created["maria"], ...))
        return {**created, "payment": payment.id}

    seeds.run("a_payment_waiting_for_review")   ->  {"maria": "0192…", "payment": "0192…"}

Context: data set up by the use cases goes through every rule a real user's data does — a row
inserted by hand skips them, and a test passes on data production can never hold. A seed
answers what it created, so a test, a browser or an agent can act on it by its ids. The same
seed serves a test, a server started for the UI, a QA environment and a demo.
"""

from collections.abc import Callable, Mapping
from typing import Any

from sincpro_framework.auth import security
from sincpro_framework.testing import exceptions

type Seed = Callable[[], Mapping[str, Any] | None]


class Seeds:
    """The project's seeds, by the name of their function."""

    def __init__(self) -> None:
        self._seeds: dict[str, Seed] = {}

    def seed[Function: Seed](self, function: Function) -> Function:
        """Register `function` under its name — a decorator that answers the function as it is,
        so another seed calls it to build on it."""
        if function.__name__ in self._seeds:
            raise exceptions.ProgrammingError(
                f"a seed named {function.__name__} is registered already"
            )
        self._seeds[function.__name__] = function
        return function

    def names(self) -> list[str]:
        """Every seed, by name, sorted."""
        return sorted(self._seeds)

    def run(self, name: str) -> dict[str, Any]:
        """Run one seed as the system — what it does is set data up, which no person's
        permissions should decide — and answer what it created.

            seeds.run("three_members_with_dues")   ->  {"maria": "0192a1…"}
            seeds.run("nothing")                   ->  ProgrammingError naming the seeds there are

        A seed that needs to act as a person (María pays) says so inside itself, with
        `security.as_identity(...)`.
        """
        function = self._seeds.get(name)
        if function is None:
            raise exceptions.ProgrammingError(
                f"no seed named {name!r} — the seeds are: {', '.join(self.names()) or 'none'}"
            )
        with security.as_system(f"seed {name}"):
            created = function()
        return dict(created or {})
