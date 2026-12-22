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

Services in processes of their own are tested with `system` instead, the project's `TestSystem`:

    @pytest.fixture(scope="session")
    def test_system():
        with TestSystem.start({"billing": ServiceProcess(…), "members": ServiceProcess(…)}) as system:
            yield system

    def test_registering_opens_an_account(system):
        system.http("members").post("/members", json={"name": "Ana"}).raise_for_status()
        assert system.flow().use_cases == ["members.CommandRegisterMember", …]

`system` resets every service before each test, runs the seeds its marker names
(`@pytest.mark.seed("billing.an_account")`) and checks their invariants after it.

`testing` gives each test a clean database, the seeds its `seed` marker names already run, and
the record of every use case it set going. After the test, every invariant is checked on what it
left — a test that breaks one fails, naming it — and the database is left empty again. A test
that breaks a rule on purpose names it: `@pytest.mark.without_invariants("every_member_covers_their_dues")`.
"""

from collections.abc import Collection, Generator
from contextlib import AbstractContextManager, contextmanager
from typing import TYPE_CHECKING, Any

import pytest

from sincpro_framework.sincpro_abstractions import DataTransferObject
from sincpro_framework.testing.domain.flows import FlowRecord
from sincpro_framework.testing.domain.messages import StoredEvent
from sincpro_framework.testing.domain.simulation import Simulation
from sincpro_framework.testing.entrypoint.environment import TestEnvironment
from sincpro_framework.testing.entrypoint.system import TestSystem

if TYPE_CHECKING:
    from sincpro_framework.use_bus import UseFramework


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

    def __init__(self, environment: TestEnvironment) -> None:
        self.environment = environment
        self.created: dict[str, Any] = {}
        """What the seeds created, by name — the marker's first, then those of the test."""

    def seed(self, name: str, /, **arguments: Any) -> Any:
        """Run one more seed inside the test, with its arguments; answers what it created, also
        merged into `created`: a mapping as it is, a DTO field by field."""
        created = self.environment.seed(name, arguments)
        if isinstance(created, DataTransferObject):
            self.created.update(
                {one: getattr(created, one) for one in type(created).model_fields}
            )
        elif isinstance(created, dict):
            self.created.update(created)
        return created

    def simulate(
        self, bus: "UseFramework", dependency: str, method: str, simulation: Simulation
    ) -> None:
        """What a dependency `bus` watches does until this test ends (`TestEnvironment.simulate`)."""
        self.environment.simulate(bus, dependency, method, simulation)

    @property
    def flow(self) -> FlowRecord:
        """Every use case the test set going so far, in the order it started — the seeds'
        included."""
        return self.environment.flow()

    def stored_events(self, correlation_id: str | None = None) -> list[StoredEvent]:
        """The domain events the databases hold, in the order they were stored — the seeds'
        included, or one correlation's."""
        return self.environment.stored_events(correlation_id)

    def rows(self, table: str) -> list[dict[str, Any]]:
        """Every row of `table`, by its primary key."""
        return self.environment.database_with(table).rows(table)

    def files(self) -> dict[str, bytes]:
        """What the environment's object storages hold, by key (`TestEnvironment(files=…)`)."""
        return self.environment.stored_files()

    @contextmanager
    def recording(self) -> Generator[FlowRecord, None, None]:
        """The flow of what runs inside the block alone, without the seeds and the reads around it
        — complete once the block ends, however it ends.

            with testing.recording() as approving:
                shop(CommandApproveOrder(order_id=order))
            assert approving.use_cases == ["shop.CommandApproveOrder", "billing.CommandInvoice"]
        """
        before = {step.execution_id for step in self.flow.steps}
        recorded = FlowRecord()
        try:
            yield recorded
        finally:
            recorded.steps = [
                step for step in self.flow.steps if step.execution_id not in before
            ]

    def refusing_writes(
        self, table: str, failure: BaseException | None = None
    ) -> AbstractContextManager[None]:
        """Every write to `table` fails inside the block, after what was written before it
        (`TestDatabase.refusing_writes`)."""
        return self.environment.database_with(table).refusing_writes(table, failure)

    @contextmanager
    def nothing_changes(self) -> Generator[None, None, None]:
        """Every table and every file, after the block, as it was before it; else the test fails
        naming what changed. What a use case that fails half way must leave.

            with testing.nothing_changes():
                with testing.refusing_writes("stock"), pytest.raises(OperationalError):
                    shop(CommandApproveOrder(order_id=order))
        """
        before = self.environment.contents()
        try:
            yield
        finally:  # what the block raises is the failure under test: checked all the same
            after = self.environment.contents()
            changed = [
                f"{name}: {str(before.get(name))[:500]} -> {str(after.get(name))[:500]}"
                for name in sorted({*before, *after})
                if before.get(name) != after.get(name)
            ]
            assert not changed, "something changed:\n" + "\n".join(changed)

    def flow_of(self, correlation_id: str) -> FlowRecord:
        """One request's flow — the `x-correlation-id` it carried."""
        return self.environment.flow(correlation_id)


def _seeds(request: pytest.FixtureRequest) -> tuple[str, ...]:
    """The seeds the test's `seed` marker names."""
    marker = request.node.get_closest_marker("seed")
    return marker.args if marker is not None else ()


def _left_out(request: pytest.FixtureRequest) -> tuple[str, ...]:
    """The invariants the test's `without_invariants` marker names."""
    leaving = request.node.get_closest_marker("without_invariants")
    return leaving.args if leaving is not None else ()


def _checked(broken: Collection[Any]) -> None:
    """The test failed when an invariant does not hold after it."""
    if broken:
        pytest.fail(f"invariants broken by this test: {broken}", pytrace=False)


@pytest.fixture
def system(request: pytest.FixtureRequest, test_system: TestSystem):
    """The project's running services — its `test_system` — from zero: every database and store
    empty, no flow recorded, nothing simulated; the invariants of each checked after the test.
    """
    test_system.reset()
    for name in _seeds(request):
        test_system.seed(name)
    yield test_system
    leaving = _left_out(request)
    found = {
        service: {name: found for name, found in broken.items() if name not in leaving}
        for service, broken in test_system.broken_invariants().items()
    }
    _checked({service: broken for service, broken in found.items() if broken})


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
        run = TestRun(environment)
        for name in _seeds(request):
            run.seed(name)
        yield run
    finally:
        broken = environment.end_test(_left_out(request))
    _checked(broken)
