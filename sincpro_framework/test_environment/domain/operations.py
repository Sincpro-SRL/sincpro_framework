"""`TestEnvironmentOperations`: what a test environment does, whoever asks and from wherever.

The environment of this process implements it, and so does the client of one in another process:
`TestEnvironment` and `TestProxy` are written once, on this.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from sincpro_framework.test_environment.domain.executions import DependencyCall, Execution
from sincpro_framework.test_environment.domain.monkey_patches import Behavior, MethodReference
from sincpro_framework.test_environment.domain.reports import (
    AppliedMonkeyPatch,
    BusinessRuleViolation,
    DataSnapshot,
    ReadinessReport,
    StoredDomainEvent,
    TestReport,
    TestRun,
)


class StoredSection(StrEnum):
    """What the framework itself stores of an application."""

    CACHE = "cache"
    SESSIONS = "sessions"
    DRAFTS = "drafts"
    INTERACTIONS = "interactions"


class TestEnvironmentOperations(Protocol):
    """Each operation of a test environment, on the test run it names."""

    __test__ = False

    def check_readiness(self) -> ReadinessReport: ...

    def start_test_run(self, holder: str = "", test_run_id: str = "") -> TestRun: ...

    def finish_test_run(self, test_run_id: str) -> TestReport: ...

    def create_report(self, test_run_id: str) -> TestReport: ...

    def clean_data(self) -> None: ...

    def get_data_snapshot(self) -> DataSnapshot: ...

    def get_data_changes(self, before: DataSnapshot) -> list[str]: ...

    def verify_business_rules(self, test_run_id: str) -> list[BusinessRuleViolation]: ...

    def get_executions(
        self,
        test_run_id: str,
        bounded_context: str | None = None,
        use_case: str | None = None,
    ) -> list[Execution]: ...

    def get_dependency_calls(
        self, test_run_id: str, reference: MethodReference
    ) -> list[DependencyCall]: ...

    def apply_monkey_patch(
        self,
        test_run_id: str,
        reference: MethodReference,
        behavior: Behavior,
        maximum_calls: int | None = None,
        must_be_used: bool = True,
    ) -> None: ...

    def apply_outage(
        self,
        test_run_id: str,
        references: list[MethodReference],
        error: str,
        message: str = "",
    ) -> None: ...

    def reject_writes(self, test_run_id: str, table: str) -> None: ...

    def accept_writes(self, test_run_id: str, table: str) -> None: ...

    def travel_to(self, test_run_id: str, moment: datetime) -> datetime: ...

    def advance_time(self, test_run_id: str, seconds: float) -> datetime: ...

    def remove_monkey_patches(self, test_run_id: str) -> None: ...

    def get_monkey_patches(self, test_run_id: str) -> list[AppliedMonkeyPatch]: ...

    def is_call_paused(self, test_run_id: str, pause_name: str) -> bool: ...

    def resume_call(self, test_run_id: str, pause_name: str) -> None: ...

    def get_domain_events(self, test_run_id: str) -> list[StoredDomainEvent]: ...

    def get_stored_values(self, section: StoredSection) -> dict[str, Any]: ...

    def clear_stored_values(self, section: StoredSection) -> None: ...
