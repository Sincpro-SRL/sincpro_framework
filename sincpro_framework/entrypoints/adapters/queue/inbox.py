"""The inbox: each delivery claimed before the bus runs, so a redelivered message that already
completed is acknowledged without running again (PRD_15 §5.2).

    inbox:{binding}:{source}:{id}      the delivery — its producer and its CloudEvents id

Context: the same port `@idempotency.once` stands on (`IdempotencyRecords`), at another stage and
keyed by something else — the inbox keys the *delivery* in the wire, `once` keys the *business
request* in the bus. The delivery is marked done on the thread that runs the bus, after the run
(`InboxCompletion.AFTER_THE_RUN`) — a replica that dies between the two runs the message again
once the claim expires, best effort — or inside the records' unit of work
(`InboxCompletion.WITH_THE_RUN`): `DatabaseIdempotencyRecords` on the use case's own database
make the write and the mark one commit, exactly once within that database.
"""

import asyncio
import hashlib
import threading
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from enum import StrEnum
from uuid import uuid4

from sincpro_framework.data_layer.caching import (
    IdempotencyRecord,
    IdempotencyRecords,
    RecordState,
)


class InboxCompletion(StrEnum):
    """When the inbox marks a delivery done — both are valid, the project chooses.

    QueueOptions(inbox=records)                                              AFTER_THE_RUN
    QueueOptions(inbox=database_records, inbox_completion=InboxCompletion.WITH_THE_RUN)
    """

    AFTER_THE_RUN = "after_the_run"
    """A commit of its own once the run ended: the run opens its units of work as it says — any
    isolation, any database. A replica that dies between the two runs the message again once
    the claim expires."""
    WITH_THE_RUN = "with_the_run"
    """In the records' unit of work, the run's joining it: with `DatabaseIdempotencyRecords` on
    the use case's database, the write and the mark are one commit — exactly once there. A use
    case that asks its unit of work for other options (an isolation) is refused: it joins."""


class Claimed(StrEnum):
    """What claiming a delivery in the inbox answered — the wire turns each into a verdict."""

    WON = "won"
    """This delivery runs."""
    COMPLETED = "completed"
    """A delivery of the same message completed: acknowledge, do not run."""
    IN_PROGRESS = "in_progress"
    """Another delivery of it is running right now: retry later."""
    KEY_REUSED = "key_reused"
    """The same producer and id with another body: not the same message — dead-letter."""


def inbox_key(binding: str, source: str | None, message_id: str) -> str:
    """The key one context's run of one message is claimed under — a message id is unique
    only per producer, so the producer is part of it.

        inbox_key("billing.IssueInvoice", "urn:svc:sales", "m-1")
        ->  "inbox:billing.IssueInvoice:urn:svc:sales:m-1"
        inbox_key("billing.IssueInvoice", None, "m-1")  ->  "inbox:billing.IssueInvoice::m-1"
    """
    return f"inbox:{binding}:{source or ''}:{message_id}"


def fingerprint_of(body: bytes) -> str:
    """The SHA-256 of a body — how a redelivery is told from a message reusing its id."""
    return hashlib.sha256(body).hexdigest()


class Inbox:
    """The wire's inbox over an `IdempotencyRecords` — claim before the bus, complete with it,
    release on failure.

        claimed, owner = await inbox.claim(key, body)     ->  (Claimed.WON, "3f2a…")
        with inbox.completing(key, body, owner, abandoned):   # on the thread of the bus
            bus(dto)                                      # a redelivery is now COMPLETED
    """

    def __init__(
        self,
        records: IdempotencyRecords,
        in_progress_for: timedelta,
        retain_for: timedelta,
        completion: InboxCompletion = InboxCompletion.AFTER_THE_RUN,
    ) -> None:
        """`in_progress_for` is how long a claim holds a run; `retain_for` how long a completed
        delivery is remembered; `completion` whether the mark commits with the run."""
        self.records = records
        self.in_progress_for = in_progress_for
        self.retain_for = retain_for
        self.completion = completion

    def _claim(self, key: str, fingerprint: str, owner: str) -> Claimed:
        """1. Claim the key, held `in_progress_for`.
        2. Lost: what holds it decides — the same body completed, running, or another body.
           2.1 Gone between the claim and the read (it expired): claim once more.
        """
        record = IdempotencyRecord(
            state=RecordState.IN_PROGRESS, fingerprint=fingerprint, owner=owner
        )
        for _ in range(2):
            if self.records.claim(key, record, self.in_progress_for):
                return Claimed.WON
            held = self.records.read(key)
            if held is None:
                continue
            if held.fingerprint != fingerprint:
                return Claimed.KEY_REUSED
            if held.state == RecordState.COMPLETED:
                return Claimed.COMPLETED
            return Claimed.IN_PROGRESS
        return Claimed.IN_PROGRESS

    async def claim(self, key: str, body: bytes) -> tuple[Claimed, str]:
        """The claim and its owner — the store is called off the loop."""
        owner = uuid4().hex
        claimed = await asyncio.to_thread(self._claim, key, fingerprint_of(body), owner)
        return claimed, owner

    @contextmanager
    def completing(
        self, key: str, body: bytes, owner: str, abandoned: threading.Event
    ) -> Generator[None]:
        """The run inside, and the delivery marked done as it ends — stored for `retain_for`,
        every redelivery of it until then replayed: acked without running.

            with inbox.completing(key, body, owner, abandoned):
                bus(dto)                     on the thread that runs the bus

        1. `WITH_THE_RUN`: inside the records' unit of work (`records.transaction()`) — records
           on the write's own database open the one every repository there joins, so what the
           run wrote and the delivery marked done are one commit. `AFTER_THE_RUN`: nothing
           opened; the mark is a commit of its own once the run ended.
        2. The run raises: nothing is marked, and the error goes on.
        3. The wire stopped waiting (`abandoned`, past `time_limit`) before the run ended:
           nothing is marked — the claim is left to expire, so a delivery that came after it
           is never overwritten. Under `WITH_THE_RUN` the run's own writes are rolled back with
           it, so the retry makes them once. Abandoned while the mark is being written, the
           mark and the writes still commit together: the retry is replayed, never run again.
        Final: marked done — in the run's unit of work, or right after it.
        """
        opened = (
            self.records.transaction()
            if self.completion == InboxCompletion.WITH_THE_RUN
            else nullcontext()
        )
        with opened:
            yield
            if abandoned.is_set():
                if self.completion == InboxCompletion.WITH_THE_RUN:
                    raise TimeoutError(
                        f"{key} finished past the time limit: rolled back, its retry runs it"
                    )
                return
            record = IdempotencyRecord(
                state=RecordState.COMPLETED, fingerprint=fingerprint_of(body), owner=owner
            )
            self.records.complete(key, record, self.retain_for)

    async def release(self, key: str, owner: str) -> None:
        """Drop `owner`'s claim after a failure, so the retry runs at once — never a claim
        another delivery won after this one expired."""
        await asyncio.to_thread(self.records.release, key, owner)
