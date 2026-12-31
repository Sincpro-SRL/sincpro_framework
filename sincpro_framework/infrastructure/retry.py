"""`Retry`: how many times what failed is run again, after how long, and for which kinds of failure —
the same policy whatever is retried: a step of a pipeline, a call to another service — and the wait
before each time (`backoff`), which a queue waits too."""

import random
from datetime import timedelta

from sincpro_framework import exceptions
from sincpro_framework.common.failures import RETRYABLE
from sincpro_framework.common.failures.classification import DEFAULT_RETRY_AFTER
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


def backoff(
    attempt: int, declared: timedelta | None, factor: float, longest: timedelta, jitter: bool
) -> timedelta:
    """How long to wait before running again a call that failed on attempt `attempt`: what
    the failure declared, as it is — nothing when it declared nothing — and on top a wait of
    its own, a second `factor` times longer each attempt; never longer than `longest`. With
    `jitter` the wait of its own falls at random up to what it grew to (AWS's full jitter):
    callers that failed together never come back together, even when all of them were told
    the same `retry_after`.

        backoff(1, None, 2.0, 30s, jitter=False)          ->  1s
        backoff(3, None, 2.0, 30s, jitter=False)          ->  4s
        backoff(9, None, 2.0, 30s, jitter=False)          ->  30s        the bound
        backoff(2, 18s, 2.0, 60s, jitter=False)           ->  20s        18s declared, 2s its own
        backoff(1, 1s, 2.0, 30s, jitter=True)             ->  at random from 1s to 2s
        backoff(3, None, 2.0, 30s, jitter=True)           ->  at random from 0s to 4s

    Context: one rule for a pipeline's `Retry` and a queue's retry. What a failure declared —
    a `CircuitOpen`'s time left, a `RateLimited`'s turn — is when it may work again, so it is
    waited as it is, never multiplied. The wait of its own grows no further than `longest`
    before it is spread, so the retries at the bound are spread too; its exponent stops at 32,
    so no attempt overflows.
    """
    grown = DEFAULT_RETRY_AFTER.total_seconds() * factor ** min(attempt - 1, 32)
    own = min(grown, longest.total_seconds()) * (random.random() if jitter else 1)
    return min((declared or timedelta(0)) + timedelta(seconds=own), longest)


class Retry(ImmutableDataTransferObject):
    """Running again what failed in a way worth running again as it is.

    Retry()                                           3 attempts: what the error says, and 1s, 2s
    Retry(attempts=5, max_wait=timedelta(minutes=1))  more, and longer
    Retry(jitter=True)                                each wait of its own at random
    """

    attempts: int = 3
    """How many times it is run at most, the first included."""
    backoff: float = 2.0
    """Its own wait — on top of what the error declared — is this many times the one before,
    from a second."""
    max_wait: timedelta = timedelta(seconds=30)
    """No wait is longer: a step of a pipeline that needs more is a run to continue later."""
    on: frozenset[exceptions.FailureKind] = RETRYABLE | {exceptions.FailureKind.CONFLICT}
    """The kinds of failure retried — unavailable, in progress, exhausted, a conflict."""
    jitter: bool = False
    """Its own wait at random up to what it grew to: what failed together does not come back
    together."""

    def wait_before(self, attempt: int, declared: timedelta | None) -> timedelta:
        """The wait before `attempt` + 1, by the one rule of the framework (`backoff`)."""
        return backoff(attempt, declared, self.backoff, self.max_wait, self.jitter)
