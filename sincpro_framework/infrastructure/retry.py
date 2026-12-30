"""`Retry`: how many times what failed is run again, after how long, and for which kinds of failure —
the same policy whatever is retried: a step of a pipeline, a call to another service."""

from datetime import timedelta

from sincpro_framework import exceptions
from sincpro_framework.common.failures import classification
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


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
    on: frozenset[exceptions.FailureKind] = classification.RETRYABLE | {
        exceptions.FailureKind.CONFLICT
    }
    """The kinds of failure retried — unavailable, in progress, exhausted, a conflict."""
    jitter: bool = False
    """Its own wait at random up to what it grew to: what failed together does not come back
    together."""

    def wait_before(self, attempt: int, declared: timedelta | None) -> timedelta:
        """The wait before `attempt` + 1 — the framework's one rule (`backoff`): what the error
        declared, as it is, and its own wait on top, grown by `backoff` each attempt and spread at
        random with `jitter`; never above `max_wait`."""
        return classification.backoff(
            attempt, declared, self.backoff, self.max_wait, self.jitter
        )
