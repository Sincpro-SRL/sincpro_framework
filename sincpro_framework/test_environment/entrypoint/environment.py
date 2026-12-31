"""`TestEnvironment`: where a test plans, does, checks and acts.

    environment = TestEnvironment(configuration)

    environment.check_readiness()                                      Plan
    with environment.test_run("a payment is charged once"):
        payment = environment.data.populate(PendingPaymentDataset())
        environment.proxy.apply_monkey_patch(MonkeyPatch(…))
        …use the application…                                          Do
        assert environment.proxy.executions.payments.was_executed(…)   Check
                                                                       Act: on its own, always

Context: pytest writes the `with` and the last step for every test (`sincpro_framework.test_environment.plugin`).
"""

from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sincpro_framework.context import carrying
from sincpro_framework.test_environment.adapters.evidence_files import write_evidence
from sincpro_framework.test_environment.adapters.introspection import (
    DependencyDescription,
    DependencyIntrospection,
)
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.configuration import (
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.domain.datasets import Dataset
from sincpro_framework.test_environment.domain.monkey_patches import MethodReference
from sincpro_framework.test_environment.domain.operations import TestEnvironmentOperations
from sincpro_framework.test_environment.domain.reports import (
    BusinessRuleViolation,
    ReadinessReport,
    TestReport,
    TestRun,
)
from sincpro_framework.test_environment.entrypoint.proxy import (
    ApplicationExecutions,
    TestProxy,
)
from sincpro_framework.test_environment.services.environment_operations import (
    EnvironmentOperations,
)


class CurrentRun:
    """The test run an environment is in, one at a time."""

    def __init__(self) -> None:
        self.test_run: TestRun | None = None

    @property
    def test_run_id(self) -> str:
        """Its identity; refused outside one."""
        if self.test_run is None:
            raise exceptions.TestRunNotOpen(
                "no test run is open: ask inside `with environment.test_run():`, or use the "
                "`environment` fixture"
            )
        return self.test_run.test_run_id


@contextmanager
def data_unchanged(operations: TestEnvironmentOperations) -> Generator[None]:
    """`StoredDataChanged` when a row or a file is not, after the block, as it was before it."""
    before = operations.get_data_snapshot()

    def verify() -> None:
        changes = operations.get_data_changes(before)
        if changes:
            raise exceptions.StoredDataChanged("; ".join(changes))

    try:
        yield
    except BaseException as error:
        try:
            verify()
        except exceptions.StoredDataChanged as changed:
            raise changed from error
        raise
    verify()


@contextmanager
def writes_rejected(
    operations: TestEnvironmentOperations, test_run_id: str, table: str
) -> Generator[None]:
    """A table that takes nothing of what the test run writes, inside the block."""
    operations.reject_writes(test_run_id, table)
    try:
        yield
    finally:
        operations.accept_writes(test_run_id, table)


class TestDataManager:
    """The data of a test: created before it, cleaned after."""

    __test__ = False

    def __init__(self, operations: EnvironmentOperations, current: CurrentRun) -> None:
        self._operations = operations
        self._current = current

    def populate[Result](self, dataset: "Dataset[Result]") -> Result:
        """Create a dataset, as the system; answers what it created."""
        with carrying({"correlation_id": self._current.test_run_id}):
            return self._operations.create_data(dataset)

    def clean(self) -> None:
        """Every database, store and file empty; refused where the data is preserved."""
        self._operations.clean_data()

    def verify_unchanged(self) -> AbstractContextManager[None]:
        """Every row and every file, after the block, as it was before it — what a use case that is
        refused, or fails half way, must leave. What the block raises goes on when nothing changed.

            with environment.data.verify_unchanged(), pytest.raises(PermissionDenied):
                payments(CommandChargePayment(…))
        """
        return data_unchanged(self._operations)

    def reject_writes(self, table: str) -> AbstractContextManager[None]:
        """Every write of this test to `table` fails inside the block, after what the use case wrote
        before it: how a test proves that everything is written, or nothing.

            with environment.data.verify_unchanged(), environment.data.reject_writes("stock"):
                with pytest.raises(OperationalError):
                    shop(CommandApproveOrder(…))
        """
        return writes_rejected(self._operations, self._current.test_run_id, table)


class TestClock:
    """The day and the hour of the application, for one test: every process goes on from the moment it
    is told, and is back at the real one after the test."""

    __test__ = False

    def __init__(self, operations: TestEnvironmentOperations, current: CurrentRun) -> None:
        self._operations = operations
        self._current = current

    def travel_to(self, moment: datetime) -> datetime:
        """It is `moment`, which says its time zone. What was created before keeps its dates.

        environment.clock.travel_to(datetime(2027, 1, 31, 23, 50, tzinfo=ZoneInfo("America/La_Paz")))
        """
        return self._operations.travel_to(self._current.test_run_id, moment)

    def advance(self, duration: timedelta) -> datetime:
        """So much later: a session that ends, a due date that passes."""
        return self._operations.advance_time(
            self._current.test_run_id, duration.total_seconds()
        )


class BoundedContextDependencies:
    """The dependencies one bounded context registers, each under its name."""

    def __init__(
        self, bounded_context: str, found: Mapping[str, DependencyDescription]
    ) -> None:
        self._bounded_context = bounded_context
        self._found = found

    def __getattr__(self, name: str) -> Any:
        found = self.__dict__.get("_found", {})
        if name not in found:
            raise AttributeError(
                f"{self.__dict__.get('_bounded_context')} has no dependency {name!r}: it has "
                f"{', '.join(found) or 'none'}"
            )
        return found[name].instance

    def __dir__(self) -> list[str]:
        return [*self._found]

    def references(self) -> list[MethodReference]:
        """Every method of every dependency the context registers."""
        return [
            method.reference
            for one in self._found.values()
            for method in one.methods.values()
        ]


class Dependencies:
    """The dependencies of the application by bounded context, as `executions` — and, by its name
    alone, each additional one."""

    def __init__(self, introspection: DependencyIntrospection) -> None:
        self._introspection = introspection
        self._bounded_contexts = {
            name: BoundedContextDependencies(name, found)
            for name, found in introspection.by_bounded_context.items()
        }

    def __getattr__(self, name: str) -> Any:
        bounded_contexts = self.__dict__.get("_bounded_contexts", {})
        if name in bounded_contexts:
            return bounded_contexts[name]
        additional = self.__dict__["_introspection"].additional
        if name in additional:
            return additional[name].instance
        raise AttributeError(
            f"no bounded context nor additional dependency is named {name!r}: there are "
            f"{', '.join([*bounded_contexts, *additional])}"
        )

    def __dir__(self) -> list[str]:
        return [*self._bounded_contexts, *self._introspection.additional]


def note_the_end(
    error: BaseException, finish: Callable[[], TestReport], evidence_folder: Path | None
) -> None:
    """End the run of a test that failed with `error`, its report noted on it. An end that fails too
    is another note: what the test found is what is raised."""
    try:
        report = finish()
        if evidence_folder is not None:
            write_evidence(report, evidence_folder)
        error.add_note(report.summary())
    except Exception as failure:
        error.add_note(
            f"and the test run did not end well: {type(failure).__name__}: {failure}"
        )


class TestEnvironment:
    """The application under test, in this process."""

    __test__ = False

    def __init__(self, configuration: TestEnvironmentConfiguration) -> None:
        """The application instrumented: each of its dependencies behind a wrapper that passes every
        call on. Refused where `SINCPRO_TEST_TARGET` does not say the configuration's target.
        """
        self.configuration = configuration
        self.operations: EnvironmentOperations = EnvironmentOperations(configuration)
        self._current = CurrentRun()
        self.data: TestDataManager = TestDataManager(self.operations, self._current)
        self.clock: TestClock = TestClock(self.operations, self._current)
        self.proxy: TestProxy[Dependencies, ApplicationExecutions] = TestProxy(
            self.operations,
            self._current,
            Dependencies(self.operations.introspection),
            ApplicationExecutions(self.operations, self._current, self.use_cases()),
            self.operations.introspection.reference_of,
            self._references_of,
            self.operations.apply_replacement,
        )

    def _references_of(self, dependencies: Any) -> list[MethodReference]:
        """The methods of a bounded context's dependencies, or of one dependency."""
        if isinstance(dependencies, BoundedContextDependencies):
            return dependencies.references()
        return self.operations.introspection.references_of(dependencies)

    def use_cases(self) -> dict[str, frozenset[str]]:
        """The name of each use case, by bounded context."""
        return {
            bounded_context.name: frozenset(
                name.rpartition(".")[2] for name in bounded_context.dto_registry
            )
            for bounded_context in self.configuration.bounded_contexts
        }

    def get_dependency[Dependency](self, dependency_type: type[Dependency]) -> Dependency:
        """The dependency of a type, typed: `environment.get_dependency(PaymentGateway)`; refused
        when there is none, or more than one."""
        found = {
            name: one.instance
            for name, one in self.operations.introspection.dependencies.items()
            if isinstance(one.instance, dependency_type)
        }
        if len(found) != 1:
            raise exceptions.InvalidConfiguration(
                f"{len(found)} dependencies are a {dependency_type.__name__}: "
                f"{', '.join(found) or 'none'}. Read one by its name, environment.proxy.dependencies"
            )
        return next(iter(found.values()))

    @property
    def current_test_run(self) -> TestRun:
        """The test run this environment is in; its `request_headers` make an HTTP request part of
        it."""
        self._current.test_run_id
        assert self._current.test_run is not None
        return self._current.test_run

    def check_readiness(self) -> ReadinessReport:
        """Whether the tests can start, and what is missing."""
        return self.operations.check_readiness()

    def start_test_run(self, holder: str = "", test_run_id: str = "") -> TestRun:
        """Begin a test. What runs in this process outside `test_run()` is not part of it: only
        that context manager carries its identity."""
        if self._current.test_run is not None:
            raise exceptions.EnvironmentInUse(
                f"{self._current.test_run.holder or 'a test run'} is still open here"
            )
        self._current.test_run = self.operations.start_test_run(holder, test_run_id)
        return self._current.test_run

    def finish_test_run(self) -> TestReport:
        """End the test: evidence, patches removed, data cleaned."""
        try:
            return self.operations.finish_test_run(self._current.test_run_id)
        finally:
            self._current.test_run = None

    @contextmanager
    def test_run(
        self, holder: str = "", evidence_folder: Path | None = None
    ) -> Generator[TestRun]:
        """One test, whatever happens in it. What the block runs is part of it.

        1. The run begins, and its identity is carried by everything the block calls.
        2. The block.
        3. The run ends, even when the block failed: its report goes to `evidence_folder` when
           it failed and one is given.
        Final: a block that passed fails when the environment found something wrong.
        """
        test_run = self.start_test_run(holder)
        try:
            with carrying({"correlation_id": test_run.test_run_id}):
                yield test_run
        except BaseException as error:
            note_the_end(error, self.finish_test_run, evidence_folder)
            raise
        report = self.finish_test_run()
        if not report.is_successful:
            if evidence_folder is not None:
                write_evidence(report, evidence_folder)
            raise exceptions.TestRunFailed(report.summary())

    def verify_business_rules(self) -> list[BusinessRuleViolation]:
        """The rules this test broke."""
        return self.operations.verify_business_rules(self._current.test_run_id)

    def create_report(self) -> TestReport:
        """The evidence of the test so far."""
        return self.operations.create_report(self._current.test_run_id)

    def close(self) -> None:
        """Record nothing more."""
        self.operations.close()
