"""Test cases and test suites for pytest — enabled by the project, never on its own:

    # conftest.py
    pytest_plugins = ("sincpro_framework.test_cases.plugin",)

    @pytest.mark.test_case(id="COB-01", suite="collections")
    def test_the_counter_collects_the_oldest_dues_first(client): ...

Everything else is pytest's own:

    pytest -m "test_case(suite='collections')"     one test suite
    pytest -m "test_case(id='COB-01')"              one test case
    pytest -k rest                                  through one entrypoint — the client's id
    pytest -m "not integration"                     a level the project marks, left out
    pytest --junitxml=reports/junit.xml             the test report

Context: a test case is a pytest test with a `test_case` marker — its id and test suite as
keyword arguments, which is what `pytest -m` matches, and its Given/When/Then in its docstring.
The plugin refuses an id two tests claim, warns of a test case that states no step, and writes
the id, the suite and the steps as properties of each test (`test_case`, `test_suite`,
`test_steps`): the JUnit XML report carries them — the format CI summaries and test
management tools import, each mapping the id to its own key. No report format of its own.
"""

import pytest

from sincpro_framework.test_cases.steps import steps_of


class TestCaseWithoutSteps(pytest.PytestWarning):
    """A test case whose docstring states no Given/When/Then: its report shows no steps."""

    __test__ = False


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "test_case(id, suite=None): a test case of a test suite — its Given/When/Then are the "
        "lines of the test's docstring; select with -m \"test_case(suite='name')\"",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Each test case read from its marker, and written into its tests' properties.

    1. A `test_case` marker names its id as `id=` — positionally, `pytest -m` could not select
       it; one without it is a usage error with the line to write.
    2. The same id on another test is a usage error naming both: one id, one test — the
       clients that parametrize it are that one test.
    3. A test case that states no step is warned of, once; it still runs.
    Final: `test_case`, `test_suite` and `test_steps` in each of its tests' properties.
    """
    owner: dict[str, str] = {}
    warned: set[str] = set()
    for item in items:
        marker = item.get_closest_marker("test_case")
        if marker is None:
            continue
        case_id = marker.kwargs.get("id")
        if not isinstance(case_id, str) or marker.args:
            raise pytest.UsageError(
                f"{item.nodeid}: write the test case's id as a keyword — "
                "@pytest.mark.test_case(id='COB-01', suite='collections') — so -m selects it"
            )
        test = item.nodeid.split("[")[0]
        claimed = owner.setdefault(case_id, test)
        if claimed != test:
            raise pytest.UsageError(
                f"test case {case_id} is claimed by {claimed} and {test}: one id, one test"
            )
        steps = steps_of(getattr(getattr(item, "function", None), "__doc__", None))
        if not steps and case_id not in warned:
            warned.add(case_id)
            item.warn(
                TestCaseWithoutSteps(
                    f"test case {case_id} states no Given/When/Then in its docstring"
                )
            )
        item.user_properties.append(("test_case", case_id))
        if marker.kwargs.get("suite"):
            item.user_properties.append(("test_suite", marker.kwargs["suite"]))
        if steps:
            item.user_properties.append(
                ("test_steps", "\n".join(f"{one.keyword} {one.text}" for one in steps))
            )
