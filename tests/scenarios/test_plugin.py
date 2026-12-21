"""Scenarios as test cases and suites: the catalog lists each one with its steps, its suite, where
its test is and how it ended on each door; a run selects by id, by suite and by door; an id two
tests claim stops the collection.

What it protects: the catalog is what a CI job or an agent reads to know which promises held — a
scenario missing from it, or a failure on one door reported as a pass, is a promise nobody
checked.
"""

import json

import pytest

SCENARIOS = '''
import pytest

from sincpro_framework.scenarios import DoorKind


class Through:
    """A door as the plugin reads it: its kind, and its name in the test's id."""

    def __init__(self, kind):
        self.kind = kind

    def __str__(self):
        return str(self.kind)


DOORS = [Through(DoorKind.BUS), Through(DoorKind.REST)]


@pytest.mark.scenario("COB-01", suite="collections")
@pytest.mark.parametrize("door", DOORS, ids=str)
def test_the_counter_collects_the_oldest_dues_first(door):
    """A member pays at the counter.

    Given a member with 3 dues owed
    And the counter is open
    When the counter collects 2
    Then the 2 oldest are covered
      on one receipt that names them
    """
    assert door.kind is DoorKind.BUS


@pytest.mark.scenario("COB-02", suite="collections", title="Reversing a receipt")
def test_reverse():
    """Dado un recibo emitido
    Cuando se revierte
    Entonces las cuotas vuelven a deberse"""


@pytest.mark.scenario("WEB-01", suite="site")
def test_the_site_lists_the_news():
    """Given two published news
    Then both are listed"""


def test_not_a_scenario():
    pass
'''


@pytest.fixture
def project(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest('pytest_plugins = ("sincpro_framework.scenarios.plugin",)')
    pytester.makepyfile(test_scenarios=SCENARIOS)
    return pytester


def test_the_catalog_lists_each_scenario_with_its_steps_and_its_outcome_on_each_door(
    project: pytest.Pytester,
):
    result = project.runpytest("--scenarios-report=scenarios.json", "-p", "no:cacheprovider")

    result.assert_outcomes(passed=4, failed=1)
    result.stdout.fnmatch_lines(["scenarios: 3 in 2 suites — 4 runs: 3 passed, 1 failed"])
    catalog = {
        one["id"]: one for one in json.loads((project.path / "scenarios.json").read_text())
    }
    assert sorted(catalog) == ["COB-01", "COB-02", "WEB-01"]
    collects = catalog["COB-01"]
    assert collects["title"] == "The counter collects the oldest dues first"
    assert collects["suite"] == "collections"
    assert collects["location"] == "test_scenarios.py:19"
    assert [(one["kind"], one["keyword"], one["text"]) for one in collects["steps"]] == [
        ("given", "Given", "a member with 3 dues owed"),
        ("given", "And", "the counter is open"),
        ("when", "When", "the counter collects 2"),
        ("then", "Then", "the 2 oldest are covered on one receipt that names them"),
    ]
    assert collects["outcomes"] == {"bus": "passed", "rest": "failed"}
    reverses = catalog["COB-02"]
    assert reverses["title"] == "Reversing a receipt"
    assert [one["kind"] for one in reverses["steps"]] == ["given", "when", "then"]
    assert reverses["outcomes"] == {"test": "passed"}


def test_the_catalog_reads_as_markdown(project: pytest.Pytester):
    project.runpytest("--scenarios-report=scenarios.md", "-p", "no:cacheprovider")

    written = (project.path / "scenarios.md").read_text()
    assert (
        "| COB-01 | collections | The counter collects the oldest dues first | ✅ | ❌ | — |"
        in written
    )
    assert "- **Entonces** las cuotas vuelven a deberse" in written


@pytest.mark.parametrize(
    ("asked", "ran"),
    [
        (["--scenario", "COB-02"], {"passed": 1}),
        (["--suite", "collections"], {"passed": 2, "failed": 1}),
        (["--suite", "site", "--scenario", "COB-02"], {"passed": 0}),
        (["--door", "bus"], {"passed": 1}),
        (["--door", "rest"], {"failed": 1}),
    ],
)
def test_a_run_selects_by_scenario_suite_and_door(
    project: pytest.Pytester, asked: list[str], ran: dict[str, int]
):
    """Asking for a scenario or a suite leaves out every test that is not one; asking for a door
    keeps only the tests that door parametrizes."""
    result = project.runpytest(*asked, "-p", "no:cacheprovider")

    result.assert_outcomes(**ran)


def test_one_id_claimed_by_two_tests_stops_the_collection(pytester: pytest.Pytester):
    pytester.makeconftest('pytest_plugins = ("sincpro_framework.scenarios.plugin",)')
    pytester.makepyfile(test_twice='''
import pytest

@pytest.mark.scenario("COB-01")
def test_one():
    """Given one"""

@pytest.mark.scenario("COB-01")
def test_other():
    """Given other"""
''')

    result = pytester.runpytest("-p", "no:cacheprovider")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*scenario COB-01 is claimed by *test_one and *test_other*"])


def test_a_scenario_that_states_no_step_is_warned_of_and_still_runs(
    pytester: pytest.Pytester,
):
    pytester.makeconftest('pytest_plugins = ("sincpro_framework.scenarios.plugin",)')
    pytester.makepyfile(test_bare="""
import pytest

@pytest.mark.scenario("COB-09")
def test_bare():
    pass
""")

    result = pytester.runpytest("-p", "no:cacheprovider")

    result.assert_outcomes(passed=1, warnings=1)
    result.stdout.fnmatch_lines(["*scenario COB-09 states no Given/When/Then*"])
