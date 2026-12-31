"""`EnvironmentOperations`: the test environment of this process, for every test run open on it.

1. `check_readiness`     whether the tests can start
2. `start_test_run`      the data as the policy says, and an identity of its own
3. …the test: patches, the application, what ran…
4. `finish_test_run`     patches removed, rules verified, evidence gathered, data cleaned
"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from sincpro_framework.context import ContextKey, StoreSection, carrying
from sincpro_framework.plugins.auth import security
from sincpro_framework.test_environment.adapters.introspection import DependencyIntrospection
from sincpro_framework.test_environment.adapters.stored_events import events_under
from sincpro_framework.test_environment.adapters.stores import TestStore
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.configuration import (
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.domain.databases import IsolatedDatabase, Isolation
from sincpro_framework.test_environment.domain.datasets import Dataset
from sincpro_framework.test_environment.domain.executions import (
    DATASET_VALUE,
    DependencyCall,
    Execution,
)
from sincpro_framework.test_environment.domain.json_values import json_values
from sincpro_framework.test_environment.domain.monkey_patches import (
    Behavior,
    MethodReference,
    RaiseError,
)
from sincpro_framework.test_environment.domain.operations import StoredSection
from sincpro_framework.test_environment.domain.reports import (
    AppliedMonkeyPatch,
    BusinessRuleViolation,
    DataSnapshot,
    ReadinessCheck,
    ReadinessReport,
    StoredDomainEvent,
    TestReport,
    TestRun,
)
from sincpro_framework.test_environment.infrastructure.configuration import (
    TEST_TARGET_VARIABLE,
    declared_test_target,
)
from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage
from sincpro_framework.test_environment.services.application_clock import ApplicationClock
from sincpro_framework.test_environment.services.clean_state import CleanState
from sincpro_framework.test_environment.services.execution_recording import ExecutionRecording
from sincpro_framework.test_environment.services.monkey_patching import MonkeyPatching
from sincpro_framework.test_environment.services.network_isolation import NetworkIsolation
from sincpro_framework.test_environment.services.write_rejection import WriteRejection

KEYS_OF_SECTION = {
    StoredSection.CACHE: "cache:",
    StoredSection.SESSIONS: "session:",
    StoredSection.DRAFTS: f"{ContextKey.ENTITY_DRAFT_CONTEXT}:",
    StoredSection.INTERACTIONS: f"{ContextKey.INTERACTION_CONTEXT}:",
}
"""How the keys of a section begin: a project without a store of its own for each keeps them all in
one."""
IDENTITY = re.compile(r"[A-Za-z0-9-]{16,64}")


def is_of_section(key: str, section: StoredSection) -> bool:
    return key.startswith(KEYS_OF_SECTION[section])


def _digest(stored: Any) -> str:
    """What tells a row, or the bytes of a file, from another."""
    written = (
        stored if isinstance(stored, bytes) else json.dumps(json_values(stored)).encode()
    )
    return sha256(written).hexdigest()


class EnvironmentOperations:
    """What `TestEnvironmentOperations` says, done here."""

    def __init__(self, configuration: TestEnvironmentConfiguration) -> None:
        """Every dependency behind its wrapper, nothing recorded nor emptied yet. Refused where
        the process was not told it is a test target, or was told another one."""
        declared = declared_test_target()
        if declared.value != configuration.target.value:
            raise exceptions.InvalidConfiguration(
                f"{TEST_TARGET_VARIABLE} says {declared.value} and the configuration "
                f"{configuration.target.value}: one of them is wrong"
            )
        self.configuration = configuration
        self.storage: TestRunStorage = TestRunStorage(
            configuration.storage,
            configuration.storage_name,
            configuration.test_run_duration,
            configuration.maximum_executions,
        )
        self.introspection: DependencyIntrospection = DependencyIntrospection(configuration)
        clock = ApplicationClock(self.storage)
        self.recording: ExecutionRecording = ExecutionRecording(
            self.storage, self.introspection, clock
        )
        self.patching: MonkeyPatching = MonkeyPatching(
            self.storage, self.introspection, configuration, self.recording.current_test_run
        )
        for context in configuration.bounded_contexts:
            self.introspection.wrap(
                context, self.recording.recorder, self.patching.of_dependency
            )
        self.rejecting: WriteRejection = WriteRejection(
            configuration.databases, self.storage, self.recording.current_test_run
        )
        self.network: NetworkIsolation = NetworkIsolation(
            configuration.allowed_hosts, self.storage, self.recording.current_test_run
        )
        self.clock = clock
        self._is_prepared = False
        self._clean_state = CleanState(
            databases=configuration.databases,
            bounded_contexts=lambda: configuration.bounded_contexts,
            files=configuration.object_storages if configuration.cleans_data else (),
        )

    def prepare(self) -> None:
        """The schema built — where the data may be emptied; elsewhere it is whoever deploys that
        migrates — and every use case recorded from here on. Once."""
        if self._is_prepared:
            return
        if self.configuration.cleans_data:
            with self.storage.in_turn("the schema"):
                for database in self.configuration.databases:
                    database.prepare()
        for database in self.configuration.databases:
            self.recording.recorder.watch(database.database.engine)
        self.recording.recorder.start()
        self.rejecting.start()
        self.network.start()
        self._is_prepared = True

    def close(self) -> None:
        """Record nothing more."""
        self.recording.recorder.stop()
        self.rejecting.stop()
        self.network.stop()
        self._is_prepared = False

    def _database_check(self, database: IsolatedDatabase) -> list[ReadinessCheck]:
        """Whether it answers, and whether its migrations are applied."""
        name = database.database.engine.url.database or "in memory"
        try:
            with database.database.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"
            return [ReadinessCheck(name=f"database {name}", is_ready=False, detail=detail)]
        checks = [ReadinessCheck(name=f"database {name}", is_ready=True)]
        status = getattr(database.schema, "status", None)
        if status is not None:
            pending = [step.id for step, applied in status().timeline if not applied]
            checks.append(
                ReadinessCheck(
                    name=f"migrations of {name}",
                    is_ready=not pending,
                    detail=f"not applied: {', '.join(pending)}" if pending else "",
                )
            )
        return checks

    def _check(self, name: str, asked: Callable[[], Any]) -> ReadinessCheck:
        try:
            asked()
        except Exception as error:
            return ReadinessCheck(
                name=name, is_ready=False, detail=f"{type(error).__name__}: {error}"
            )
        return ReadinessCheck(name=name, is_ready=True)

    def check_readiness(self) -> ReadinessReport:
        """Whether the tests can start: every database reachable with its migrations applied, every
        bounded context built, and the storage of the environment answering."""
        checks = [
            self._check("preparation", self.prepare),
            *(
                one
                for database in self.configuration.databases
                for one in self._database_check(database)
            ),
            *(
                self._check(
                    f"bounded context {context.name}",
                    lambda context=context: context.dto_registry,
                )
                for context in self.configuration.bounded_contexts
            ),
            self._check("storage", lambda: self.storage.is_open("readiness")),
        ]
        return ReadinessReport(checks=checks)

    def create_data[Result](self, dataset: "Dataset[Result]") -> Result:
        """What a dataset creates, as the system: no person's permissions decide what a test starts
        from. One that acts as somebody says so inside, with `security.as_identity`."""
        name = type(dataset).__name__
        with carrying({DATASET_VALUE: name}), security.as_system(f"creating {name}"):
            return dataset.create()

    def _violations(self) -> list[BusinessRuleViolation]:
        """Every rule broken now — read as the system: what a person may not see would hide it."""
        found = []
        for rule in self.configuration.business_rules:
            with security.as_system("verifying the business rules"):
                broken = rule()
            if broken:
                name = getattr(rule, "__name__", type(rule).__name__)
                detail = json_values(broken)
                found.append(BusinessRuleViolation(rule=name, detail=detail))
        return found

    def _empty_what_was_there(self) -> None:
        """The rows a test that died left behind; a database with `Isolation.ROLLBACK` is left as the
        project filled it, and undone after the test."""
        for database in self.configuration.databases:
            if database.isolation is not Isolation.ROLLBACK:
                database.empty()

    def start_test_run(self, holder: str = "", test_run_id: str = "") -> TestRun:
        """Begin a test: the data as the policy says, and what tells it apart from any other — a new
        identity, or `test_run_id`, that of the same test on another service. Refused while
        another is open on an environment that is emptied."""
        if test_run_id and not IDENTITY.fullmatch(test_run_id):
            raise exceptions.InvalidConfiguration(
                "a test_run_id is 16 to 64 letters, digits or hyphens: it is what keeps a test "
                "apart from any other"
            )
        self.prepare()
        test_run = TestRun(
            test_run_id=test_run_id or f"test-run-{uuid4().hex}",
            holder=holder,
            started_at=datetime.now(UTC),
        )
        self.storage.open(test_run, is_exclusive=self.configuration.cleans_data)
        try:
            if self.configuration.cleans_data:
                self.clock.go_back()  # where a test that died left it
                self._empty_what_was_there()
                self._clean_state.begin()
            else:
                known = [one.model_dump_json() for one in self._violations()]
                self.storage.keep_known_violations(test_run.test_run_id, known)
        except BaseException:
            self.storage.close(test_run.test_run_id)
            raise
        return test_run

    def _apply(
        self,
        test_run_id: str,
        reference: MethodReference,
        behavior: Behavior | None,
        replacement: Callable[..., Any] | None,
        maximum_calls: int | None,
        must_be_used: bool,
    ) -> None:
        applied_by = self.storage.test_run(test_run_id).holder or test_run_id
        self.patching.apply(
            test_run_id,
            reference,
            behavior,
            replacement,
            maximum_calls,
            must_be_used,
            applied_by,
        )

    def apply_monkey_patch(
        self,
        test_run_id: str,
        reference: MethodReference,
        behavior: Behavior,
        maximum_calls: int | None = None,
        must_be_used: bool = True,
    ) -> None:
        self._apply(test_run_id, reference, behavior, None, maximum_calls, must_be_used)

    def apply_replacement(
        self,
        test_run_id: str,
        reference: MethodReference,
        replacement: Callable[..., Any],
        maximum_calls: int | None = None,
        must_be_used: bool = True,
    ) -> None:
        """A patch that is a function of this process."""
        self._apply(test_run_id, reference, None, replacement, maximum_calls, must_be_used)

    def apply_outage(
        self,
        test_run_id: str,
        references: list[MethodReference],
        error: str,
        message: str = "",
    ) -> None:
        """Every one of these methods raising the same error."""
        applied_by = self.storage.test_run(test_run_id).holder or test_run_id
        failure = RaiseError(error, message)
        self.patching.apply_outage(test_run_id, references, failure, applied_by)

    def reject_writes(self, test_run_id: str, table: str) -> None:
        """Every write of the test run to a table fails from here on, in every process."""
        self.storage.test_run(test_run_id)
        self.rejecting.reject(test_run_id, table)

    def accept_writes(self, test_run_id: str, table: str) -> None:
        """The table takes what is written again."""
        self.rejecting.accept(test_run_id, table)

    def travel_to(self, test_run_id: str, moment: datetime) -> datetime:
        """The application believes it is `moment` until the test ends, or it is moved again; answers
        what it is now. Refused where the data is preserved: others are using it."""
        self.storage.test_run(test_run_id)
        if not self.configuration.cleans_data:
            raise exceptions.ExistingDataIsPreserved(
                f"{self.configuration.target.value} is used by others too: its clock is not moved"
            )
        return self.clock.travel_to(moment)

    def advance_time(self, test_run_id: str, seconds: float) -> datetime:
        """So many seconds later — or before, when negative — than the application believes it is."""
        self.clock.follow()
        return self.travel_to(test_run_id, datetime.now(UTC) + timedelta(seconds=seconds))

    def get_executions(
        self,
        test_run_id: str,
        bounded_context: str | None = None,
        use_case: str | None = None,
    ) -> list[Execution]:
        """What ran in the test run, in the order it started."""
        self.storage.test_run(test_run_id)
        return [
            one
            for one in self.storage.executions(test_run_id)
            if bounded_context in (None, one.bounded_context)
            and use_case in (None, one.use_case)
        ]

    def get_dependency_calls(
        self, test_run_id: str, reference: MethodReference
    ) -> list[DependencyCall]:
        """Every call the test run made on a method, whatever context made it."""
        self.introspection.method(reference)
        name = self.introspection.of_reference(reference).name
        return [
            call
            for execution in self.get_executions(test_run_id)
            for call in execution.dependency_calls
            if (call.dependency, call.method) == (name, reference.method)
        ]

    def get_domain_events(self, test_run_id: str) -> list[StoredDomainEvent]:
        """The domain events the test run stored, in every database."""
        self.storage.test_run(test_run_id)
        found = []
        for database in self.configuration.databases:
            with database.reading() as connection:
                found += events_under(test_run_id, "", connection)
        return [
            StoredDomainEvent(
                event_id=str(one.id),
                name=one.name,
                entity_type=one.entity_type,
                entity_id=str(one.entity_id),
                user_id=one.actor,
                created_at=one.created_at,
                payload=json_values(one.payload),
            )
            for one in sorted(found, key=lambda one: one.created_at)
        ]

    def _stores(self, section: StoredSection) -> list[TestStore]:
        found: list[Any] = []
        for context in self.configuration.bounded_contexts:
            store = context.store(StoreSection(section.value))
            if not any(store is one for one in found):
                found.append(store)
        return [TestStore(one) for one in found]

    def get_stored_values(self, section: StoredSection) -> dict[str, Any]:
        """What the application keeps in a section, by key."""
        found: dict[str, Any] = {}
        for store in self._stores(section):
            found |= {
                key: one
                for key, one in store.contents().items()
                if is_of_section(key, section)
            }
        return json_values(found)

    def _refuse_when_preserved(self, what: str) -> None:
        if not self.configuration.cleans_data:
            raise exceptions.ExistingDataIsPreserved(
                f"{self.configuration.target.value} preserves its data: {what} is not emptied. "
                "Each test creates its own and checks only that"
            )

    def clear_stored_values(self, section: StoredSection) -> None:
        """Forget what a section keeps; refused where the data is preserved."""
        self._refuse_when_preserved(f"the {section.value}")
        for store in self._stores(section):
            for key in store.contents():
                if is_of_section(key, section):
                    store.delete(key)

    def verify_business_rules(self, test_run_id: str) -> list[BusinessRuleViolation]:
        """The rules broken now that were not when the test run began."""
        known = self.storage.known_violations(test_run_id)
        return [one for one in self._violations() if one.model_dump_json() not in known]

    def is_call_paused(self, test_run_id: str, pause_name: str) -> bool:
        return self.storage.is_marked(test_run_id, f"paused:{pause_name}")

    def resume_call(self, test_run_id: str, pause_name: str) -> None:
        self.storage.mark(test_run_id, f"resumed:{pause_name}")

    def get_monkey_patches(self, test_run_id: str) -> list[AppliedMonkeyPatch]:
        """Every patch the run applied, how it was applied and how many calls it stood for."""
        return [
            AppliedMonkeyPatch(
                bounded_context=one.reference.bounded_context,
                dependency=one.reference.dependency,
                method=one.reference.method,
                behavior=one.described,
                applied_by=one.applied_by,
                applied_at=datetime.fromisoformat(one.applied_at),
                number_of_calls=self.storage.patched_calls(test_run_id, one),
                must_be_used=one.must_be_used,
            )
            for one in self.storage.applied(test_run_id)
        ]

    def remove_monkey_patches(self, test_run_id: str) -> None:
        self.patching.remove(test_run_id)

    def clean_data(self) -> None:
        """Every database, store and file empty; refused where the data is preserved."""
        self._refuse_when_preserved("the environment")
        self._clean_state.empty()

    def get_data_snapshot(self) -> DataSnapshot:
        """Every row and every file as they are now; refused where the data is preserved: it
        would read everybody's, and others change it meanwhile."""
        if not self.configuration.cleans_data:
            raise exceptions.ExistingDataIsPreserved(
                f"{self.configuration.target.value} preserves its data and others write to it: "
                "check what the test itself created"
            )
        contents: dict[str, list[str]] = {}
        for database in self.configuration.databases:
            for table, rows in database.contents().items():
                contents.setdefault(f"table {table}", []).extend(map(_digest, rows))
        for files in self._clean_state.files:
            for key in files.keys(""):
                stored = files.get(key)
                if stored is not None:
                    contents.setdefault(f"file {key}", []).append(_digest(stored.data))
        return DataSnapshot(contents=contents)

    def get_data_changes(self, before: DataSnapshot) -> list[str]:
        """What is not as `before` found it."""
        return self.get_data_snapshot().changes_since(before)

    def create_report(self, test_run_id: str) -> TestReport:
        """The evidence of the test run so far."""
        self.recording.tell_what_was_not_kept(test_run_id)
        patches = self.get_monkey_patches(test_run_id)
        unused = [
            f"the monkey patch of {one.dependency}.{one.method} was never used: the test does not "
            "prove what it says"
            for one in patches
            if one.must_be_used and one.number_of_calls == 0
        ]
        unused += [
            f"the outage of {one} was never met: the test does not prove what it says"
            for one in self.patching.unmet_outages(test_run_id)
        ]
        return TestReport(
            test_run=self.storage.test_run(test_run_id),
            target=self.configuration.target.value,
            data_policy=self.configuration.data_policy.value,
            finished_at=datetime.now(UTC),
            executions=self.get_executions(test_run_id),
            monkey_patches=patches,
            business_rule_violations=self.verify_business_rules(test_run_id),
            problems=[*self.storage.problems(test_run_id), *unused],
        )

    def _clean_after(self, test_run_id: str) -> None:
        try:
            if self.configuration.cleans_data and self.storage.is_exclusive_to(test_run_id):
                self._clean_state.end()
        finally:
            self._clean_state.resume_collection()
            self.storage.close(test_run_id)

    def finish_test_run(self, test_run_id: str) -> TestReport:
        """End a test, whatever happened in it.

        1. Its evidence is gathered, the business rules verified.
        2. Every patch is removed.
        3. The data is cleaned — left, where it is preserved, and where the run lasted too long and
           the environment is another test's by now.
        Final: the run is forgotten, whichever of these failed. Asked again within a few minutes,
        it answers the same report: the first answer may have been lost on its way.
        """
        kept = self.storage.kept_report(test_run_id)
        if kept is not None:
            return kept
        try:
            report = self.create_report(test_run_id)
            self.storage.keep_report(report)
            return report
        finally:
            try:
                if self.configuration.cleans_data and self.storage.is_exclusive_to(
                    test_run_id
                ):
                    self.clock.go_back()
                self.patching.remove(test_run_id)
            finally:
                self._clean_after(test_run_id)
