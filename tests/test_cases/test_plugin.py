"""Test cases and test suites in pytest: a run selects them with pytest's own `-m` and `-k`, the
JUnit XML report carries each one's id, suite and steps, and an id two tests claim stops the
collection.

What it protects: the JUnit report is what CI summaries and test management tools import to know
which test case held — a test case missing its id there, or two tests answering for one id, is a
promise nobody can trace.
"""

import xml.etree.ElementTree as ET

import pytest

PLUGIN = 'pytest_plugins = ("sincpro_framework.test_cases.plugin",)'

TEST_CASES = '''
import pytest


class Entrypoint:
    """A client as a test id reads it: its entrypoint's name."""

    def __init__(self, name):
        self.name = name

    def __str__(self):
        return self.name


@pytest.mark.test_case(id="COB-01", suite="collections")
@pytest.mark.parametrize("client", [Entrypoint("direct"), Entrypoint("rest")], ids=str)
def test_the_counter_collects_the_oldest_dues_first(client):
    """A member pays at the counter.

    Given a member with 3 dues owed
    And the counter is open
    When the counter collects 2
    Then the 2 oldest are covered
      on one receipt that names them
    """
    assert str(client) == "direct"


@pytest.mark.test_case(id="COB-02", suite="collections")
def test_reversing_a_receipt():
    """Dado un recibo emitido
    Cuando se revierte
    Entonces las cuotas vuelven a deberse"""


@pytest.mark.test_case(id="WEB-01", suite="site")
def test_the_site_lists_the_news():
    """Given two published news
    Then both are listed"""


def test_not_a_test_case():
    pass
'''


@pytest.fixture
def project(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest(PLUGIN)
    pytester.makepyfile(test_collections=TEST_CASES)
    return pytester


def test_the_junit_report_carries_each_test_case_with_its_suite_and_steps(
    project: pytest.Pytester,
):
    result = project.runpytest("--junitxml=junit.xml", "-p", "no:cacheprovider")

    result.assert_outcomes(passed=4, failed=1)
    report = ET.parse(project.path / "junit.xml").getroot()
    properties = {
        case.get("name"): {one.get("name"): one.get("value") for one in case.iter("property")}
        for case in report.iter("testcase")
    }
    assert properties["test_the_counter_collects_the_oldest_dues_first[direct]"] == {
        "test_case": "COB-01",
        "test_suite": "collections",
        "test_steps": "Given a member with 3 dues owed\n"
        "And the counter is open\n"
        "When the counter collects 2\n"
        "Then the 2 oldest are covered on one receipt that names them",
    }
    assert properties["test_the_counter_collects_the_oldest_dues_first[rest]"][
        "test_case"
    ] == ("COB-01")
    assert properties["test_reversing_a_receipt"]["test_steps"] == (
        "Dado un recibo emitido\nCuando se revierte\nEntonces las cuotas vuelven a deberse"
    )
    assert properties["test_not_a_test_case"] == {}


@pytest.mark.parametrize(
    ("asked", "ran"),
    [
        (["-m", "test_case(id='COB-02')"], {"passed": 1}),
        (["-m", "test_case(suite='collections')"], {"passed": 2, "failed": 1}),
        (["-m", "test_case"], {"passed": 3, "failed": 1}),
        (["-m", "not test_case"], {"passed": 1}),
        (["-k", "direct"], {"passed": 1}),
        (["-k", "rest"], {"failed": 1}),
    ],
)
def test_a_run_selects_test_cases_suites_and_entrypoints_with_pytest_itself(
    project: pytest.Pytester, asked: list[str], ran: dict[str, int]
):
    """The id and the suite are the marker's keyword arguments, which `-m` matches; the client
    is the test's id, which `-k` matches."""
    result = project.runpytest(*asked, "-p", "no:cacheprovider")

    result.assert_outcomes(**ran)


def test_one_id_claimed_by_two_tests_stops_the_collection(pytester: pytest.Pytester):
    pytester.makeconftest(PLUGIN)
    pytester.makepyfile(test_twice='''
import pytest

@pytest.mark.test_case(id="COB-01")
def test_one():
    """Given one"""

@pytest.mark.test_case(id="COB-01")
def test_other():
    """Given other"""
''')

    result = pytester.runpytest("-p", "no:cacheprovider")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        ["*test case COB-01 is claimed by *test_one and *test_other*"]
    )


def test_an_id_written_positionally_is_a_usage_error_naming_the_fix(
    pytester: pytest.Pytester,
):
    """`-m "test_case(id='COB-01')"` matches keyword arguments only: a positional id could never
    be selected."""
    pytester.makeconftest(PLUGIN)
    pytester.makepyfile(test_positional='''
import pytest

@pytest.mark.test_case("COB-01")
def test_one():
    """Given one"""
''')

    result = pytester.runpytest("-p", "no:cacheprovider")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*@pytest.mark.test_case(id='COB-01'*"])


def test_a_test_case_that_states_no_step_is_warned_of_once_and_still_runs(
    pytester: pytest.Pytester,
):
    pytester.makeconftest(PLUGIN)
    pytester.makepyfile(test_bare="""
import pytest

@pytest.mark.test_case(id="COB-09")
@pytest.mark.parametrize("client", ["direct", "rest"])
def test_bare(client):
    pass
""")

    result = pytester.runpytest("-p", "no:cacheprovider")

    result.assert_outcomes(passed=2, warnings=1)
    result.stdout.fnmatch_lines(["*test case COB-09 states no Given/When/Then*"])
