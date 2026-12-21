"""Scenarios as test cases and suites, for pytest — enabled by the project, never on its own:

    # conftest.py
    pytest_plugins = ("sincpro_framework.scenarios.plugin",)

    @pytest.mark.scenario("COB-01", suite="collections")
    def test_the_counter_collects_the_oldest_dues_first(door): ...

    pytest --scenario COB-01                    one test case, on every door it runs through
    pytest --suite collections                  one suite
    pytest --door rest                          every test a door parametrizes, through REST only
    pytest --scenarios-report scenarios.md      the catalog: steps, suite, test, each door's outcome
    pytest --scenarios-report scenarios.json    the same, for a CI job or an agent

Context: a scenario is a pytest test with a `scenario` marker — its id, its suite and, in its
docstring, its Given/When/Then. The plugin reads them while collecting, refuses an id two tests
claim, warns of a scenario that states no step, keeps only what was selected, and writes the
catalog once the session ends. A test's door is the parameter whose value is a door (`Door`).
"""

import json
from pathlib import Path
from typing import Any

import pytest

from sincpro_framework.scenarios.catalog import (
    Outcome,
    Scenario,
    as_markdown,
    steps_of,
)
from sincpro_framework.scenarios.doors import DoorKind

SCENARIOS = pytest.StashKey[dict[str, Scenario]]()
"""Each scenario collected, by its id."""
RUNS = pytest.StashKey[dict[str, tuple[str, str]]]()
"""Each collected test of a scenario, by its node id → the scenario's id and the door's name."""


class ScenarioWithoutSteps(pytest.PytestWarning):
    """A scenario whose docstring states no Given/When/Then: the catalog lists it bare."""


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("scenarios", "sincpro scenarios")
    group.addoption(
        "--scenario",
        action="append",
        default=[],
        metavar="ID",
        help="run only this scenario (repeatable)",
    )
    group.addoption(
        "--suite",
        action="append",
        default=[],
        metavar="NAME",
        help="run only the scenarios of this suite (repeatable)",
    )
    group.addoption(
        "--door",
        action="append",
        default=[],
        choices=[kind.value for kind in DoorKind],
        help="run only the tests a door of this kind parametrizes (repeatable)",
    )
    group.addoption(
        "--scenarios-report",
        default=None,
        metavar="PATH",
        help="write the catalog of scenarios — .json, or Markdown for any other extension",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "scenario(id, suite=None, title=None): a behaviour scenario, a test case of the "
        "catalog; its Given/When/Then are the lines of the test's docstring",
    )
    config.stash[SCENARIOS] = {}
    config.stash[RUNS] = {}


def _door_of(item: pytest.Item) -> Any:
    """The door that parametrizes `item` — `None` when none does."""
    params = getattr(getattr(item, "callspec", None), "params", {})
    return next(
        (one for one in params.values() if isinstance(getattr(one, "kind", None), DoorKind)),
        None,
    )


def _scenario_of(item: pytest.Item, marker: pytest.Mark) -> Scenario:
    """The test case `item` states: the marker's id, suite and title — the test's name made a
    sentence when it gives none — and its docstring's steps."""
    if not marker.args or not isinstance(marker.args[0], str):
        raise pytest.UsageError(f"{item.nodeid}: @pytest.mark.scenario needs its id first")
    function = getattr(item, "function", None)
    name = getattr(item, "originalname", item.name).removeprefix("test_").replace("_", " ")
    path, line, _ = item.location
    return Scenario(
        id=marker.args[0],
        title=marker.kwargs.get("title") or name[:1].upper() + name[1:],
        suite=marker.kwargs.get("suite"),
        steps=steps_of(getattr(function, "__doc__", None)),
        location=f"{path}:{(line or 0) + 1}",
    )


def _selected(item: pytest.Item, scenario: Scenario | None, config: pytest.Config) -> bool:
    """Whether `item` runs: in the scenarios and the suites asked for, through the doors asked
    for — every test when nothing was asked."""
    ids, suites, kinds = (config.getoption(name) for name in ("scenario", "suite", "door"))
    if (ids or suites) and scenario is None:
        return False
    if ids and scenario is not None and scenario.id not in ids:
        return False
    if suites and scenario is not None and scenario.suite not in suites:
        return False
    door = _door_of(item)
    return not kinds or (door is not None and door.kind.value in kinds)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Every scenario collected, then only what was selected kept.

    1. Each test with a `scenario` marker is a test case — the same id on another test refused,
       as a usage error naming both; one that states no step warned of.
    2. Each of its tests remembered with the door that parametrizes it, for its outcome.
    Final: what `--scenario`, `--suite` and `--door` leave out deselected.
    """
    scenarios = config.stash[SCENARIOS]
    runs = config.stash[RUNS]
    owner: dict[str, str] = {}
    kept: list[pytest.Item] = []
    left_out: list[pytest.Item] = []
    for item in items:
        marker = item.get_closest_marker("scenario")
        scenario = _scenario_of(item, marker) if marker is not None else None
        if scenario is not None:
            test = item.nodeid.split("[")[0]
            claimed = owner.setdefault(scenario.id, test)
            if claimed != test:
                raise pytest.UsageError(
                    f"scenario {scenario.id} is claimed by {claimed} and {test}: one id, one test"
                )
            if scenario.id not in scenarios:
                scenarios[scenario.id] = scenario
                if not scenario.steps:
                    item.warn(
                        ScenarioWithoutSteps(
                            f"scenario {scenario.id} states no Given/When/Then in its docstring"
                        )
                    )
            door = _door_of(item)
            runs[item.nodeid] = (scenario.id, str(door) if door is not None else "test")
        (kept if _selected(item, scenario, config) else left_out).append(item)
    if left_out:
        config.hook.pytest_deselected(items=left_out)
        items[:] = kept


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Any:
    """A scenario's outcome on its door — its call's, or its setup's when the setup did not
    pass; a failing teardown fails it too, and nothing turns a failure back into a pass."""
    report = yield
    runs = item.config.stash[RUNS]
    if item.nodeid in runs and (report.when == "call" or not report.passed):
        scenario_id, door = runs[item.nodeid]
        scenario = item.config.stash[SCENARIOS][scenario_id]
        if scenario.outcomes.get(door) != Outcome.FAILED:
            scenario.outcomes[door] = Outcome(report.outcome)
    return report


def pytest_sessionfinish(session: pytest.Session) -> None:
    """The catalog written where `--scenarios-report` says — JSON for a `.json` path, Markdown
    for any other."""
    target = session.config.getoption("scenarios_report")
    if target is None:
        return
    scenarios = sorted(session.config.stash[SCENARIOS].values(), key=lambda one: one.id)
    path = Path(target)
    if path.suffix == ".json":
        document = [one.model_dump(mode="json") for one in scenarios]
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n")
    else:
        path.write_text(as_markdown(scenarios))


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    """One line: how many scenarios in how many suites, and how their runs ended."""
    scenarios = config.stash.get(SCENARIOS, {})
    ran = [outcome for one in scenarios.values() for outcome in one.outcomes.values()]
    if not ran:
        return
    suites = {one.suite for one in scenarios.values() if one.outcomes and one.suite}
    counted = ", ".join(
        f"{sum(1 for one in ran if one == outcome)} {outcome}"
        for outcome in Outcome
        if outcome in ran
    )
    terminalreporter.write_line(
        f"scenarios: {sum(1 for one in scenarios.values() if one.outcomes)} in "
        f"{len(suites)} suites — {len(ran)} runs: {counted}"
    )
