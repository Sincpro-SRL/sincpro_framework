"""The catalog: each scenario as a test case — its id, suite, steps and where it lives — and how it
ended on each door it ran through. What a person, a CI job or an agent reads to know what the
system promises and what held.

    steps_of('''Given a member with 3 dues owed
                And the counter is open
                When the counter collects 2
                Then the 2 oldest are covered''')
    ->  [Step(GIVEN, "Given", "a member with 3 dues owed"), Step(GIVEN, "And", "the counter is open"),
         Step(WHEN, "When", "the counter collects 2"), Step(THEN, "Then", "the 2 oldest are covered")]

Context: the steps are the lines of the test's docstring, in English or in Spanish — `Dado`,
`Cuando`, `Entonces`, `Y`, `Pero` — so a scenario is plain Python and its specification sits
where the test is; there is no second file to keep in step with it. A line that starts with no
keyword continues the step above it; lines before the first step are the scenario's prose.
"""

from collections.abc import Iterable
from enum import StrEnum

from sincpro_framework.sincpro_abstractions import DataTransferObject


class StepKind(StrEnum):
    """What a step of a scenario says: what is there, what is done, what must hold."""

    GIVEN = "given"
    WHEN = "when"
    THEN = "then"


KEYWORDS: dict[str, StepKind | None] = {
    "given": StepKind.GIVEN,
    "dado": StepKind.GIVEN,
    "dada": StepKind.GIVEN,
    "dados": StepKind.GIVEN,
    "dadas": StepKind.GIVEN,
    "when": StepKind.WHEN,
    "cuando": StepKind.WHEN,
    "then": StepKind.THEN,
    "entonces": StepKind.THEN,
    "and": None,
    "but": None,
    "y": None,
    "pero": None,
}
"""The words a step starts with, lowercase → what it says; `None` continues the kind above it."""


class Step(DataTransferObject):
    """One line of a scenario."""

    kind: StepKind
    keyword: str
    """The word as written — `Given`, `Y`."""
    text: str


class Outcome(StrEnum):
    """How a scenario ended on one door."""

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


class Scenario(DataTransferObject):
    """One test case of the catalog."""

    id: str
    title: str
    suite: str | None = None
    steps: list[Step] = []
    location: str
    """Where the test is — `tests/payments/test_counter.py:42`."""
    outcomes: dict[str, Outcome] = {}
    """How it ended on each door it ran through, by the door's name (`bus`, `rest`,
    `rest-remote`) — `test` for a scenario no door parametrizes."""


def steps_of(docstring: str | None) -> list[Step]:
    """The steps a docstring states, in order — none when it states none.

    1. Each line, stripped; a line whose first word is a keyword starts a step.
       1.1 `And`/`But`/`Y`/`Pero` take the kind of the step above — `GIVEN` when first.
    2. A line with no keyword after a step continues its text; before any step, it is prose.
    Final: the steps.
    """
    steps: list[Step] = []
    for line in (docstring or "").splitlines():
        stripped = line.strip()
        word, _, rest = stripped.partition(" ")
        if word.lower() in KEYWORDS and rest:
            kind = KEYWORDS[word.lower()] or (steps[-1].kind if steps else StepKind.GIVEN)
            steps.append(Step(kind=kind, keyword=word, text=rest.strip()))
        elif stripped and steps:
            last = steps[-1]
            steps[-1] = last.model_copy(update={"text": f"{last.text} {stripped}"})
    return steps


SYMBOL = {Outcome.PASSED: "✅", Outcome.FAILED: "❌", Outcome.SKIPPED: "⏭"}


def as_markdown(scenarios: Iterable[Scenario]) -> str:
    """The catalog as Markdown: one table — each scenario's id, suite, title and how it ended on
    each door — then each scenario's steps and where its test is.

        | Id | Suite | Scenario | bus | rest |
        |---|---|---|---|---|
        | COB-01 | collections | The counter collects the oldest dues first | ✅ | ❌ |

        ## COB-01 — The counter collects the oldest dues first
        `tests/payments/test_counter.py:42`
        - **Given** a member with 3 dues owed
    """
    listed = sorted(scenarios, key=lambda one: one.id)
    doors = sorted({door for one in listed for door in one.outcomes})
    lines = [
        "# Scenarios",
        "",
        "| Id | Suite | Scenario | " + " | ".join(doors) + " |",
        "|---|---|---|" + "---|" * len(doors),
    ]
    for one in listed:
        cells = [
            SYMBOL[one.outcomes[door]] if door in one.outcomes else "—" for door in doors
        ]
        lines.append(
            f"| {one.id} | {one.suite or ''} | {one.title} | " + " | ".join(cells) + " |"
        )
    for one in listed:
        lines += ["", f"## {one.id} — {one.title}", f"`{one.location}`"]
        lines += [f"- **{step.keyword}** {step.text}" for step in one.steps]
    return "\n".join(lines) + "\n"
