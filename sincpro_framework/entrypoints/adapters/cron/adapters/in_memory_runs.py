"""`InMemoryRuns`: the record of runs held in the process — enough for crons that run on one
replica. Crons that run on several replicas need a record those replicas share: the project
implements `CronRuns` on its own storage."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import takewhile
from threading import Lock

from sincpro_framework.entrypoints.adapters.cron.domain.runs import CronRuns, Run, RunOutcome


@dataclass
class _HeldRuns:
    """What the process holds of one cron: the runs a tick is claimed against, and beside them
    the answers a gateway asks for at every tick."""

    by_tick: dict[datetime, dict[str, Run]] = field(default_factory=dict)
    """Of each tick, the cron's own run under `""` and the steps `Tick.once` claimed inside it."""
    unfinished: set[datetime] = field(default_factory=set)
    """The ticks whose own run is still going."""
    last: Run | None = None
    last_success: Run | None = None


class InMemoryRuns(CronRuns):
    """The record of runs in a dict, behind a lock — the default of a `CronGateway` given no
    `runs`.

        CronGateway([cron_payments])                       # InMemoryRuns: one replica
        CronGateway([cron_payments], runs=KeyValueRuns(store))   # several replicas

    Context: a restart forgets the runs, so a cron starts again from now — fine on one replica,
    wrong on several, where each would run every tick.
    """

    def __init__(self, retention: timedelta = timedelta(days=1)) -> None:
        """`retention` is how long before a cron's latest tick a finished run is remembered, so
        that nobody claims its tick again: a process that runs for months holds a day of each
        cron, never every tick it ever ran.

            InMemoryRuns()                               ->  a cron of every minute: 1 440 runs
            InMemoryRuns(retention=timedelta(days=30))   ->  the same month `KeyValueRuns` retains

        The latest run, the latest success and a run still going are held however old."""
        self.retention = retention
        self._crons: dict[str, _HeldRuns] = {}
        self._lock = Lock()

    def _let_go(self, held: _HeldRuns, latest: datetime) -> None:
        """The finished runs of the ticks `retention` before `latest` or older dropped, each with
        the steps claimed inside it. Called under the lock."""
        oldest = latest - self.retention
        for tick in list(takewhile(lambda one: one < oldest, held.by_tick)):
            if tick not in held.unfinished:
                del held.by_tick[tick]

    def claim(self, name: str, scheduled_for: datetime, key: str = "") -> bool:
        """Atomic under the process's lock: the first claim of the key stores its `Run`.

            claim("billing.Reconcile", datetime(2026, 3, 2, 6, tzinfo=UTC))  ->  True
            claim("billing.Reconcile", datetime(2026, 3, 2, 6, tzinfo=UTC))  ->  False

        The key is the cron, the tick and the step (`key`), so each `Tick.once` step of the
        same tick is claimed on its own.
        """
        with self._lock:
            held = self._crons.setdefault(name, _HeldRuns())
            runs = held.by_tick.setdefault(scheduled_for, {})
            if key in runs:
                return False
            run = Run(
                name=name, scheduled_for=scheduled_for, key=key, started_at=datetime.now(UTC)
            )
            runs[key] = run
            if key == "":
                held.unfinished.add(scheduled_for)
                if held.last is None or held.last.scheduled_for <= scheduled_for:
                    held.last = run
                self._let_go(held, held.last.scheduled_for)
            return True

    def finish(
        self, name: str, scheduled_for: datetime, key: str, outcome: RunOutcome
    ) -> None:
        """Replace the claimed `Run` with a copy that has `finished_at` and `outcome` — a run
        never claimed here raises `KeyError`."""
        with self._lock:
            held = self._crons[name]
            finished = held.by_tick[scheduled_for][key].model_copy(
                update={"finished_at": datetime.now(UTC), "outcome": outcome}
            )
            held.by_tick[scheduled_for][key] = finished
            if key != "":
                return
            held.unfinished.discard(scheduled_for)
            if held.last is not None and held.last.scheduled_for == scheduled_for:
                held.last = finished
            succeeded = held.last_success
            if outcome == RunOutcome.SUCCEEDED and (
                succeeded is None or succeeded.scheduled_for <= scheduled_for
            ):
                held.last_success = finished

    def _held(self, name: str) -> _HeldRuns:
        """What is held of the cron — nothing yet for one that never ran."""
        return self._crons.get(name, _HeldRuns())

    def running(self, name: str, since: datetime) -> bool:
        """Any unfinished run of a tick at or after `since` — unlike `KeyValueRuns`, an older
        unfinished one under a newer finished one still counts."""
        with self._lock:  # another cron's thread claims while this one reads
            return any(tick >= since for tick in self._held(name).unfinished)

    def last(self, name: str) -> Run | None:
        """The run of the latest tick, by `scheduled_for`."""
        with self._lock:
            return self._held(name).last

    def last_success(self, name: str) -> Run | None:
        """The latest tick whose run ended `SUCCEEDED`."""
        with self._lock:
            return self._held(name).last_success
