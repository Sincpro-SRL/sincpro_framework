"""`TestProxy`: everything a test sees of the running application, and may change of it — one facade over
its dependencies, its executions and what the framework keeps.

    proxy = environment.proxy
    proxy.dependencies.payments.payment_gateway.charge_payment(…)  the dependency, as the application has it
    proxy.apply_monkey_patch(MonkeyPatch(method=…, behavior=…))    what one of its methods does instead
    proxy.get_dependency_calls(gateway.charge_payment)             what the use cases asked of it
    proxy.executions.payments.count_executions(CommandCharge)      what ran, by bounded context
    proxy.context.get_last_context()                               who and in what language
    proxy.cache, proxy.sessions, proxy.drafts, proxy.interactions  what the framework stores
    proxy.domain_events.get_events("payments.paid")                what was announced

Context: the same facade serves a test in this process and one in another. In this one a dependency
is the object itself; from another it is what a generated client writes of it.
"""

import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Protocol

from sincpro_framework.common.naming import snake
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.executions import (
    DependencyCall,
    Execution,
    ExecutionContext,
    ExecutionStatus,
)
from sincpro_framework.test_environment.domain.monkey_patches import (
    MethodReference,
    MonkeyPatch,
    Outage,
)
from sincpro_framework.test_environment.domain.operations import (
    StoredSection,
    TestEnvironmentOperations,
)
from sincpro_framework.test_environment.domain.reports import (
    AppliedMonkeyPatch,
    StoredDomainEvent,
)

type UseCase[Name: str] = type[Any] | Name
"""A use case: the class of its Command, or its name."""

DEFAULT_TIMEOUT = timedelta(seconds=10)
LOOKS_EVERY = 0.05
ANNOUNCED_WITHIN = timedelta(seconds=1)
"""How long the end of an execution that is over may take to be announced."""


class CurrentTestRun(Protocol):
    """Which test run the facade speaks of."""

    @property
    def test_run_id(self) -> str: ...


def use_case_name(use_case: UseCase[str]) -> str:
    """The name of a use case, without its bounded context."""
    name = use_case if isinstance(use_case, str) else use_case.__name__
    return name.rpartition(".")[2]


class BoundedContextExecutions[Name: str]:
    """The executions of one bounded context in this test."""

    def __init__(
        self,
        operations: TestEnvironmentOperations,
        current: CurrentTestRun,
        bounded_context: str | None,
        use_cases: frozenset[str] | None = None,
    ) -> None:
        self._operations = operations
        self._current = current
        self._bounded_context = bounded_context
        # `None`: nobody said which there are — a client written by hand —, so any name goes.
        self._use_cases = use_cases

    def _name(self, use_case: UseCase[Name] | None) -> str | None:
        """Its name; refused when the context has no such use case — a test that counts zero
        executions of a name nobody has would pass for ever."""
        if use_case is None:
            return None
        name = use_case_name(use_case)
        if self._use_cases is not None and name not in self._use_cases:
            raise exceptions.ExecutionNotFound(
                f"{self._bounded_context or 'no bounded context'} has no use case {name}: it has "
                f"{', '.join(sorted(self._use_cases))}"
            )
        return name

    def get_executions(self, use_case: UseCase[Name] | None = None) -> list[Execution]:
        """Every execution of a use case, or of all of them, in the order they started."""
        return self._operations.get_executions(
            self._current.test_run_id, self._bounded_context, self._name(use_case)
        )

    def count_executions(self, use_case: UseCase[Name]) -> int:
        return len(self.get_executions(use_case))

    def was_executed(self, use_case: UseCase[Name]) -> bool:
        return self.count_executions(use_case) > 0

    def _asked(self, use_case: UseCase[Name] | None) -> str:
        return use_case_name(use_case) if use_case is not None else "any use case"

    def _what_ran(self) -> str:
        """What ran, for an error to say it."""
        ran = [
            f"{one.bounded_context}.{one.use_case} ({one.status})"
            for one in self._operations.get_executions(self._current.test_run_id)
        ]
        return f"what ran: {', '.join(ran) or 'nothing'}"

    def get_last_execution(self, use_case: UseCase[Name] | None = None) -> Execution:
        """The last one that started; an assertion error naming what ran when there is none."""
        found = self.get_executions(use_case)
        if not found:
            raise exceptions.ExecutionNotFound(
                f"{self._asked(use_case)} was not executed; {self._what_ran()}"
            )
        return found[-1]

    def get_execution_order(self) -> list[str]:
        """The use cases in the order they started — with their bounded context when the
        executions are of all of them."""
        return [
            one.use_case if self._bounded_context else f"{one.bounded_context}.{one.use_case}"
            for one in self.get_executions()
        ]

    def _stays_interrupted(self, execution: Execution) -> bool:
        time.sleep(LOOKS_EVERY)
        again = self._operations.get_executions(
            self._current.test_run_id, execution.bounded_context, execution.use_case
        )
        return any(
            one.execution_id == execution.execution_id and one.status is execution.status
            for one in again
        )

    def _is_over(self, execution: Execution) -> bool:
        """An interrupted one only once its end had time to be announced: it may be about to say
        how it ended."""
        if execution.status is ExecutionStatus.INTERRUPTED:
            return execution.finished_at is not None or self._stays_interrupted(execution)
        return execution.status is not ExecutionStatus.RUNNING

    def wait_until_completed(
        self,
        use_case: UseCase[Name],
        timeout: timedelta = DEFAULT_TIMEOUT,
        number_of_executions: int = 1,
    ) -> Execution:
        """The last of `number_of_executions` of a use case, once all of them are over — completed
        or failed: what runs in a queue or in another service. Raises `ExecutionNotFound`,
        naming what ran, when they are not in time."""
        deadline = time.monotonic() + timeout.total_seconds()
        while True:
            found = self.get_executions(use_case)
            over = [one for one in found if self._is_over(one)]
            if len(over) >= number_of_executions:
                return over[number_of_executions - 1]
            if time.monotonic() > deadline:
                raise exceptions.ExecutionNotFound(
                    f"{len(over)} of {number_of_executions} executions of {self._asked(use_case)} "
                    f"were over within {timeout.total_seconds()} s; {self._what_ran()}"
                )
            time.sleep(LOOKS_EVERY)


class ApplicationExecutions(BoundedContextExecutions[str]):
    """The executions of the application: one attribute per bounded context, by its name in
    snake_case — `executions.payments` —, and, asked directly, those of all of them in the order they started.
    """

    def __init__(
        self,
        operations: TestEnvironmentOperations,
        current: CurrentTestRun,
        use_cases: dict[str, frozenset[str]],
    ) -> None:
        every_one = frozenset(one for names in use_cases.values() for one in names)
        super().__init__(operations, current, None, every_one if use_cases else None)
        self._contexts = {
            snake(name): BoundedContextExecutions(operations, current, name, names)
            for name, names in use_cases.items()
        }

    def __getattr__(self, name: str) -> BoundedContextExecutions[str]:
        contexts = self.__dict__.get("_contexts", {})
        if name not in contexts:
            raise AttributeError(
                f"no bounded context is named {name!r}: there are {', '.join(contexts)}"
            )
        return contexts[name]


class ContextProxy:
    """What the use cases of this test had in their context."""

    def __init__(self, executions: BoundedContextExecutions[str]) -> None:
        self._executions = executions

    def get_last_context(self, use_case: UseCase[str] | None = None) -> ExecutionContext:
        """The context of the last execution of a use case, or of the last of all."""
        return self._executions.get_last_execution(use_case).context

    def get_value(self, name: str, use_case: UseCase[str] | None = None) -> Any:
        """One of its values; an error naming those it held when it is not one of them."""
        values = self.get_last_context(use_case).values
        if name not in values:
            raise KeyError(f"the context held no {name!r}: it held {', '.join(values)}")
        return values[name]


class StoredValuesProxy:
    """What the framework keeps of one kind: the cache, the sessions, the drafts or the open
    interactions."""

    def __init__(self, operations: TestEnvironmentOperations, section: StoredSection) -> None:
        self._operations = operations
        self._section = section

    def get_values(self) -> dict[str, Any]:
        """Everything it holds, by key."""
        return self._operations.get_stored_values(self._section)

    def clear(self) -> None:
        """Forget everything; refused where the data is preserved."""
        self._operations.clear_stored_values(self._section)


class DomainEventsProxy:
    """The domain events this test stored."""

    def __init__(
        self, operations: TestEnvironmentOperations, current: CurrentTestRun
    ) -> None:
        self._operations = operations
        self._current = current

    def get_events(self, name: str | None = None) -> list[StoredDomainEvent]:
        """Those of one name, or all of them, in the order they were stored."""
        return [
            one
            for one in self._operations.get_domain_events(self._current.test_run_id)
            if name in (None, one.name)
        ]

    def count_events(self, name: str) -> int:
        return len(self.get_events(name))


class TestProxy[Dependencies, Executions: ApplicationExecutions]:
    """The facade of the application under test."""

    __test__ = False

    def __init__(
        self,
        operations: TestEnvironmentOperations,
        current: CurrentTestRun,
        dependencies: Dependencies,
        executions: Executions,
        reference_of: Callable[[Callable[..., Any]], MethodReference],
        references_of: Callable[[Any], list[MethodReference]],
        apply_replacement: Callable[..., None] | None = None,
    ) -> None:
        """`apply_replacement` patches a method with a function; only the environment of this
        process has one."""
        self._operations = operations
        self._current = current
        self._reference_of = reference_of
        self._references_of = references_of
        self._apply_replacement = apply_replacement
        self.dependencies = dependencies
        self.executions = executions
        self.context: ContextProxy = ContextProxy(self.executions)
        self.cache: StoredValuesProxy = StoredValuesProxy(operations, StoredSection.CACHE)
        self.sessions: StoredValuesProxy = StoredValuesProxy(
            operations, StoredSection.SESSIONS
        )
        self.drafts: StoredValuesProxy = StoredValuesProxy(operations, StoredSection.DRAFTS)
        self.interactions: StoredValuesProxy = StoredValuesProxy(
            operations, StoredSection.INTERACTIONS
        )
        self.domain_events: DomainEventsProxy = DomainEventsProxy(operations, current)

    def apply_monkey_patch(self, monkey_patch: MonkeyPatch[Any]) -> None:
        """What a method does from its next call on, for this test alone; refused when it could
        not work: another response type, an error the dependency does not raise."""
        reference = self._reference_of(monkey_patch.method)
        if monkey_patch.replacement is not None:
            if monkey_patch.behavior is not None:
                raise exceptions.InvalidMonkeyPatch("a patch has a behavior or a replacement")
            if self._apply_replacement is None:
                raise exceptions.InvalidMonkeyPatch(
                    "a replacement is a function of the application's own process: from another "
                    "one use a behavior — PythonExpression, PythonFunction"
                )
            self._apply_replacement(
                self._current.test_run_id,
                reference,
                monkey_patch.replacement,
                monkey_patch.maximum_calls,
                monkey_patch.must_be_used,
            )
            return
        if monkey_patch.behavior is None:
            raise exceptions.InvalidMonkeyPatch("a patch has a behavior or a replacement")
        self._operations.apply_monkey_patch(
            self._current.test_run_id,
            reference,
            monkey_patch.behavior,
            monkey_patch.maximum_calls,
            monkey_patch.must_be_used,
        )

    def apply_outage(self, outage: Outage) -> None:
        """A whole bounded context, or one dependency, down for this test alone: each of its methods
        raises, until `remove_monkey_patches`. A test in which nothing met it fails."""
        self._operations.apply_outage(
            self._current.test_run_id,
            self._references_of(outage.dependencies),
            str(outage.error),
            outage.message,
        )

    def remove_monkey_patches(self) -> None:
        """Every method back to its own."""
        self._operations.remove_monkey_patches(self._current.test_run_id)

    def get_monkey_patches(self) -> list[AppliedMonkeyPatch]:
        """Every patch this test applied, with how many calls each stood for."""
        return self._operations.get_monkey_patches(self._current.test_run_id)

    def get_dependency_calls(self, method: Callable[..., Any]) -> list[DependencyCall]:
        """Every call the use cases of this test made on a method, in order."""
        return self._operations.get_dependency_calls(
            self._current.test_run_id, self._reference_of(method)
        )

    def count_dependency_calls(self, method: Callable[..., Any]) -> int:
        return len(self.get_dependency_calls(method))

    def wait_until_paused(
        self, pause_name: str, timeout: timedelta = DEFAULT_TIMEOUT
    ) -> None:
        """Return once a call stopped at the `PauseCall` of that name; `TimeoutError` after."""
        deadline = time.monotonic() + timeout.total_seconds()
        while not self._operations.is_call_paused(self._current.test_run_id, pause_name):
            if time.monotonic() > deadline:
                raise exceptions.PauseExpired(
                    f"no call stopped at {pause_name!r} within {timeout.total_seconds()} s"
                )
            time.sleep(LOOKS_EVERY)

    def resume_call(self, pause_name: str) -> None:
        """Let the call that stopped at `pause_name` go on."""
        self._operations.resume_call(self._current.test_run_id, pause_name)
