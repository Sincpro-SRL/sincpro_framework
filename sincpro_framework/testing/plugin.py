"""The pytest plugin of the test environment — enabled by the project, never on its own:

    # tests/conftest.py
    pytest_plugins = ("sincpro_framework.testing.plugin",)

    @pytest.fixture(scope="session")
    def test_environment():
        return environment                          # the project's TestEnvironment

    # a test
    @pytest.mark.seed("three_members_with_dues")
    def test_a_member_pays(testing):
        maria = testing.created["maria"]
        ...
        assert testing.flow.denied == []

`testing` gives each test a clean database, the seeds its `seed` marker names already run, and
the record of every use case it set going. After the test, every invariant is checked on what it
left — a test that breaks one fails, naming it — and the database is left empty again. A test
that breaks a rule on purpose names it: `@pytest.mark.without_invariants("every_member_covers_their_dues")`.
"""

from typing import Any

import pytest

from sincpro_framework.testing.domain import FlowRecord
from sincpro_framework.testing.environment import TestEnvironment


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "seed(*names): the seeds run before the test, in order — what they created in "
        "testing.created",
    )
    config.addinivalue_line(
        "markers",
        "without_invariants(*names): invariants this test breaks on purpose, not checked after it",
    )


class TestRun:
    """What one test has of its environment."""

    __test__ = False

    def __init__(self, environment: TestEnvironment, created: dict[str, Any]) -> None:
        self.environment = environment
        self.created = created
        """What the seeds of the `seed` marker created, merged in order."""

    def seed(self, name: str) -> dict[str, Any]:
        """Run one more seed inside the test; answers what it created, also merged into
        `created`."""
        created = self.environment.seed(name)
        self.created.update(created)
        return created

    @property
    def flow(self) -> FlowRecord:
        """Every use case the test set going so far, in the order it started — the seeds'
        included."""
        return self.environment.flow()

    def flow_of(self, correlation_id: str) -> FlowRecord:
        """One request's flow — the `x-correlation-id` it carried."""
        return self.environment.flow(correlation_id)


@pytest.fixture(scope="session")
def _prepared_test_environment(test_environment: TestEnvironment) -> TestEnvironment:
    """The project's environment, its schema built once for the session."""
    test_environment.prepare()
    test_environment.reset()
    return test_environment


@pytest.fixture
def testing(request: pytest.FixtureRequest, _prepared_test_environment: TestEnvironment):
    """A clean database, the marked seeds run, every flow recorded; the invariants checked
    after."""
    environment = _prepared_test_environment
    environment.begin_test()
    broken: dict[str, Any] = {}
    try:
        created: dict[str, Any] = {}
        marker = request.node.get_closest_marker("seed")
        for name in marker.args if marker is not None else ():
            created.update(environment.seed(name))
        yield TestRun(environment, created)
    finally:
        leaving = request.node.get_closest_marker("without_invariants")
        broken = environment.end_test(leaving.args if leaving is not None else ())
    if broken:
        pytest.fail(f"invariants broken by this test: {broken}", pytrace=False)
