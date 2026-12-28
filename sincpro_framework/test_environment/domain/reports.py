"""What the environment says of itself before the tests, and of a test run after it."""

from collections import Counter
from datetime import datetime
from typing import Any

from pydantic import Field

from sincpro_framework.sincpro_abstractions import DataTransferObject
from sincpro_framework.test_environment.domain.executions import Execution


class ReadinessCheck(DataTransferObject):
    """One thing the tests need, and whether it is there."""

    name: str
    is_ready: bool
    detail: str = ""


class ReadinessReport(DataTransferObject):
    """Whether the tests can start, and what is missing."""

    checks: list[ReadinessCheck]

    @property
    def is_ready(self) -> bool:
        return all(check.is_ready for check in self.checks)

    @property
    def missing(self) -> list[str]:
        """What is not ready, one line each."""
        return [f"{one.name}: {one.detail}" for one in self.checks if not one.is_ready]


class TestRun(DataTransferObject):
    """One test, from its beginning to its end — told apart from any other by its identity."""

    __test__ = False

    test_run_id: str
    holder: str = ""
    """Who runs it, for whoever reads the report."""
    started_at: datetime

    @property
    def request_headers(self) -> dict[str, str]:
        """What a request sends to be part of this test run: an HTTP client, a browser."""
        return {"x-correlation-id": self.test_run_id}


class AppliedMonkeyPatch(DataTransferObject):
    """A patch as the audit keeps it."""

    bounded_context: str
    dependency: str
    method: str
    behavior: str
    applied_by: str
    applied_at: datetime
    number_of_calls: int = 0
    must_be_used: bool = True


class StoredDomainEvent(DataTransferObject):
    """A domain event as the database keeps it."""

    event_id: str
    name: str
    entity_type: str
    entity_id: str
    user_id: str | None = None
    created_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class BusinessRuleViolation(DataTransferObject):
    """A business rule the stored data breaks, and what breaks it."""

    rule: str
    detail: Any = None


class DataSnapshot(DataTransferObject):
    """What every table and every file held at one moment, to compare it with another."""

    contents: dict[str, list[str]] = Field(default_factory=dict)
    """The digest of each row of a table, and of each file, by what holds them: `table payments`,
    `file receipts/1.pdf`."""

    def changes_since(self, before: "DataSnapshot") -> list[str]:
        """What is not as it was, each place with how much came and went. A changed row is one
        that went and one that came.

            now.changes_since(before)   ->  ["table payments: 1 added or changed, 1 no longer as it was"]
        """
        found = []
        for name in sorted({*before.contents, *self.contents}):
            was = Counter(before.contents.get(name, ()))
            now = Counter(self.contents.get(name, ()))
            came, went = (now - was).total(), (was - now).total()
            if came or went:
                found.append(f"{name}: {came} added or changed, {went} no longer as it was")
        return found


class TestReport(DataTransferObject):
    """The evidence of a test run."""

    __test__ = False

    test_run: TestRun
    target: str
    data_policy: str
    finished_at: datetime
    executions: list[Execution] = Field(default_factory=list)
    monkey_patches: list[AppliedMonkeyPatch] = Field(default_factory=list)
    business_rule_violations: list[BusinessRuleViolation] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    """What the environment found wrong: a patch never used, an answer of another type…"""

    @property
    def is_successful(self) -> bool:
        return not self.problems and not self.business_rule_violations

    def summary(self) -> str:
        """The report in a few lines, for the output of a failed test: what the test did one by one,
        what created its data as a number for each dataset — but for what failed in it."""
        created = Counter(one.dataset for one in self.executions if one.dataset)
        lines = [f"test run {self.test_run.test_run_id}"]
        lines += [f"  {name}: {count} executions" for name, count in created.items()]
        for one in self.executions:
            if one.dataset and one.error is None:
                continue
            error = f" — {one.error.type}: {one.error.message}" if one.error else ""
            user = one.context.user_id or "nobody"
            lines.append(
                f"  {one.bounded_context}.{one.use_case} {one.status} by {user}{error}"
            )
            for call in one.dependency_calls:
                patched = " (monkey patched)" if call.was_monkey_patched else ""
                failed = f" raised {call.error}" if call.error else ""
                lines.append(f"    {call.dependency}.{call.method}{patched}{failed}")
        lines += [f"  problem: {problem}" for problem in self.problems]
        lines += [
            f"  business rule broken: {one.rule}: {one.detail}"
            for one in self.business_rule_violations
        ]
        return "\n".join(lines)
