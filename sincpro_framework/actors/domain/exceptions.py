"""What an actor refuses, beside the framework's own errors its code raises."""

from sincpro_framework.context import EntryConflict
from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError


class ActorNotFound(ClientError):
    """The id names no actor of this owner: never started, another owner's, or expired."""

    failure_kind = FailureKind.NOT_FOUND


class ActorRefused(ClientError):
    """`may_join` said no: this caller does not take part in this actor."""

    failure_kind = FailureKind.PERMISSION_DENIED


class TransitionNotAllowed(ClientError):
    """The class's `transitions` do not list this method for the status the state is in."""

    failure_kind = FailureKind.CONFLICT


class ActorBusy(ClientError):
    """Another write of this actor held its turn longer than the class's `turn_timeout`: retry
    once it ends."""

    failure_kind = FailureKind.IN_PROGRESS
