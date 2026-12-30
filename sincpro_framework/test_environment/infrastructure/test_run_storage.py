"""`TestRunStorage`: everything a test run keeps — its executions, its patches, what is paused — in
one `KeyValueStore`, each entry gone on its own when the run lasted too long.

Context: production has none of this. Nothing here is imported by the framework, only by a testing
entrypoint, and an execution that belongs to no test run is neither recorded nor patched. In one
process the store is its memory; with several replicas or workers it is the Redis they share, so a
patch applied through one of them holds in all.
"""

import json
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import timedelta

from pydantic import TypeAdapter

from sincpro_framework.data_layer.store import KeyValueStore, Leases, LeaseTaken
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.executions import Execution
from sincpro_framework.test_environment.domain.monkey_patches import (
    MethodReference,
    PlacedMonkeyPatch,
)
from sincpro_framework.test_environment.domain.reports import TestReport, TestRun
from sincpro_framework.test_environment.infrastructure.configuration import KEPT_BETWEEN_TESTS
from sincpro_framework.test_environment.infrastructure.real_time import real_datetime

TURN_LASTS = timedelta(seconds=30)
"""How long a turn outlives the process that died in it; one that works goes on renewing it."""
WAITS_FOR_ITS_TURN = timedelta(minutes=30)
REPORT_IS_KEPT = timedelta(minutes=5)
"""How long the report of a finished run can be asked for again, when its answer was lost."""
TEST_RUNS_COUNTED = 20
"""How many test runs this process counts the executions of; the oldest is forgotten first."""
PLACED = TypeAdapter(PlacedMonkeyPatch)


class TestRunStorage:
    """What every test run of one environment keeps."""

    __test__ = False

    def __init__(
        self,
        store: KeyValueStore | None,
        name: str,
        duration: timedelta,
        maximum_executions: int,
    ) -> None:
        self.store: KeyValueStore = store or InMemoryKeyValue(now=real_datetime)
        self.prefix: str = f"{KEPT_BETWEEN_TESTS}:{name}"
        self.duration = duration
        self.maximum_executions = maximum_executions
        self._lock = threading.Lock()
        self._turns = Leases(self.store, f"{self.prefix}:turn", remember_for=duration)
        self._counted: dict[str, set[str]] = {}

    def _key(self, test_run_id: str, name: str) -> str:
        return f"{self.prefix}:{test_run_id}:{name}"

    def _write(self, test_run_id: str, name: str, value: bytes) -> None:
        self.store.set(self._key(test_run_id, name), value, self.duration)

    def _values(self, test_run_id: str, name: str) -> list[bytes]:
        keys = self.store.keys(self._key(test_run_id, name))
        return [one for one in self.store.get_many(sorted(keys)) if one is not None]

    @contextmanager
    def in_turn(self, name: str) -> Generator[None]:
        """One process at a time inside the block: replicas that start together would build the
        same schema at once. The turn is renewed while the block runs, and lost by a process that
        died in it."""
        deadline = time.monotonic() + WAITS_FOR_ITS_TURN.total_seconds()
        while True:
            is_mine = False
            try:
                with self._turns.held(name, ttl=TURN_LASTS):
                    is_mine = True
                    yield
                    return
            except LeaseTaken:
                if is_mine or time.monotonic() > deadline:
                    raise
            time.sleep(0.05)

    # The test run

    def open(self, test_run: TestRun, is_exclusive: bool) -> None:
        """Begin a run; refused while another is open, when it is exclusive."""
        encoded = test_run.model_dump_json().encode()
        if is_exclusive:
            key = f"{self.prefix}:exclusive"
            if not self.store.add(key, encoded, self.duration):
                other = TestRun.model_validate_json(self.store.get(key) or encoded)
                raise exceptions.EnvironmentInUse(
                    f"{other.holder or other.test_run_id} is testing on this environment, which "
                    "is emptied before each test: one test at a time. End that one, or declare "
                    "DataPolicy.PRESERVE_EXISTING_DATA to run several"
                )
        try:
            self._write(test_run.test_run_id, "run", encoded)
        except BaseException:
            if is_exclusive:
                self.store.delete(f"{self.prefix}:exclusive")
            raise

    def is_exclusive_to(self, test_run_id: str) -> bool:
        """Whether the environment is still this run's: one that lasted too long lost it, and what
        is there now is another test's."""
        held = self.store.get(f"{self.prefix}:exclusive")
        return held is not None and (
            TestRun.model_validate_json(held).test_run_id == test_run_id
        )

    def keep_report(self, report: TestReport) -> None:
        """Let the report be asked for again once the run is forgotten."""
        self.store.set(
            f"{self.prefix}:report:{report.test_run.test_run_id}",
            report.model_dump_json().encode(),
            REPORT_IS_KEPT,
        )

    def kept_report(self, test_run_id: str) -> TestReport | None:
        found = self.store.get(f"{self.prefix}:report:{test_run_id}")
        return None if found is None else TestReport.model_validate_json(found)

    def test_run(self, test_run_id: str) -> TestRun:
        found = self.store.get(self._key(test_run_id, "run"))
        if found is None:
            raise exceptions.TestRunNotOpen(
                f"no test run {test_run_id!r} is open: it never began, it ended, or it lasted more "
                f"than {self.duration}"
            )
        return TestRun.model_validate_json(found)

    def is_open(self, test_run_id: str) -> bool:
        return self.store.get(self._key(test_run_id, "run")) is not None

    def has_room(self, test_run_id: str) -> bool:
        """Whether this process still records executions of the run."""
        with self._lock:
            return len(self._counted.get(test_run_id, ())) <= self.maximum_executions

    def keep_known_violations(self, test_run_id: str, violations: list[str]) -> None:
        self._write(test_run_id, "known_violations", json.dumps(violations).encode())

    def known_violations(self, test_run_id: str) -> list[str]:
        """The business rules already broken when the run began."""
        return json.loads(self.store.get(self._key(test_run_id, "known_violations")) or b"[]")

    def close(self, test_run_id: str) -> None:
        """Forget everything of a run."""
        if self.is_exclusive_to(test_run_id):
            self.store.delete(f"{self.prefix}:exclusive")
        for key in self.store.keys(f"{self.prefix}:{test_run_id}:"):
            self.store.delete(key)
        with self._lock:
            self._counted.pop(test_run_id, None)

    def add_problem(self, test_run_id: str, problem: str) -> None:
        number = self.store.increment(self._key(test_run_id, "problem_count"), self.duration)
        self._write(test_run_id, f"problem:{number:06}", problem.encode())

    def problems(self, test_run_id: str) -> list[str]:
        return [one.decode() for one in self._values(test_run_id, "problem:")]

    # Its executions

    def save_execution(self, test_run_id: str, execution: Execution) -> None:
        """Keep an execution as it stands; past the maximum, only that there were more."""
        with self._lock:
            counted = self._counted.setdefault(test_run_id, set())
            is_new = execution.execution_id not in counted
            counted.add(execution.execution_id)
            while len(self._counted) > TEST_RUNS_COUNTED:
                self._counted.pop(next(iter(self._counted)))
        if is_new:
            count = self.store.increment(
                self._key(test_run_id, "execution_count"), self.duration
            )
            if count == self.maximum_executions + 1:
                self.add_problem(
                    test_run_id,
                    f"more than {self.maximum_executions} executions: the later ones are not kept",
                )
            if count > self.maximum_executions:
                return
            # Not by when it started: a test may move the clock back, and replicas differ.
            self._write(test_run_id, f"order:{execution.execution_id}", str(count).encode())
        elif (
            self.store.get(self._key(test_run_id, f"execution:{execution.execution_id}"))
            is None
        ):
            return
        self._write(
            test_run_id,
            f"execution:{execution.execution_id}",
            execution.model_dump_json().encode(),
        )

    def executions(self, test_run_id: str) -> list[Execution]:
        """Every execution of a run, in the order they started."""
        found = [
            Execution.model_validate_json(one)
            for one in self._values(test_run_id, "execution:")
        ]
        prefix = self._key(test_run_id, "order:")
        order = {
            key.removeprefix(prefix): int(self.store.get(key) or 0)
            for key in self.store.keys(prefix)
        }
        return sorted(found, key=lambda one: order.get(one.execution_id, 0))

    # Its patches

    def place(self, test_run_id: str, patch: PlacedMonkeyPatch) -> None:
        encoded = PLACED.dump_json(patch)
        self._write(test_run_id, f"patch:{patch.reference}", encoded)
        number = self.store.increment(self._key(test_run_id, "patch_count"), self.duration)
        self._write(test_run_id, f"applied:{number:06}", encoded)

    def placed(
        self, test_run_id: str, reference: MethodReference
    ) -> PlacedMonkeyPatch | None:
        found = self.store.get(self._key(test_run_id, f"patch:{reference}"))
        return PLACED.validate_json(found) if found is not None else None

    def remove_patches(self, test_run_id: str) -> None:
        for key in self.store.keys(self._key(test_run_id, "patch:")):
            self.store.delete(key)

    def applied(self, test_run_id: str) -> list[PlacedMonkeyPatch]:
        """Every patch the run applied, those replaced or removed included."""
        return [PLACED.validate_json(one) for one in self._values(test_run_id, "applied:")]

    def count_patched_call(self, test_run_id: str, patch_id: str) -> int:
        """One more call of a patch, counted across every process; answers which one it is."""
        return self.store.increment(
            self._key(test_run_id, f"calls:{patch_id}"), self.duration
        )

    def patched_calls(self, test_run_id: str, patch: PlacedMonkeyPatch) -> int:
        counted = int(self.store.get(self._key(test_run_id, f"calls:{patch.patch_id}")) or 0)
        return counted if patch.maximum_calls is None else min(counted, patch.maximum_calls)

    # Its clock: one for the environment, for a process that is moved is moved for everybody

    def keep_clock(self, offset: float) -> None:
        """How many seconds away from the real time the application is."""
        self.store.set(f"{self.prefix}:clock", repr(offset).encode(), self.duration)

    def clock(self) -> float:
        return float(self.store.get(f"{self.prefix}:clock") or 0)

    def forget_clock(self) -> None:
        self.store.delete(f"{self.prefix}:clock")

    # What is paused, and the tables that reject what is written

    def mark(self, test_run_id: str, name: str) -> None:
        self._write(test_run_id, f"mark:{name}", b"1")

    def unmark(self, test_run_id: str, name: str) -> None:
        self.store.delete(self._key(test_run_id, f"mark:{name}"))

    def marked(self, test_run_id: str, beginning: str) -> list[str]:
        """The rest of the name of every mark that begins so."""
        prefix = self._key(test_run_id, f"mark:{beginning}")
        return [key.removeprefix(prefix) for key in self.store.keys(prefix)]

    def is_marked(self, test_run_id: str, name: str) -> bool:
        return self.store.get(self._key(test_run_id, f"mark:{name}")) is not None
