"""The steps of a test case — Given, When, Then — read from its test's docstring.

    steps_of('''Given a member with 3 dues owed
                And the counter is open
                When the counter collects 2
                Then the 2 oldest are covered''')
    ->  [Step(GIVEN, "Given", "a member with 3 dues owed"), Step(GIVEN, "And", "the counter is open"),
         Step(WHEN, "When", "the counter collects 2"), Step(THEN, "Then", "the 2 oldest are covered")]

Context: the keywords are Gherkin's (https://cucumber.io/docs/gherkin/reference/), in English
or in Spanish — `Dado`, `Cuando`, `Entonces`, `Y`, `Pero` — but there is no `.feature` file and no
step function: the test is plain Python and its specification sits where the test is. A line that
starts with no keyword continues the step above it; lines before the first step are prose.
"""

from enum import StrEnum

from sincpro_framework.sincpro_abstractions import DataTransferObject


class StepKind(StrEnum):
    """What a step of a test case says: what is there, what is done, what must hold."""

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
    """One step of a test case."""

    kind: StepKind
    keyword: str
    """The word as written — `Given`, `Y`."""
    text: str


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
