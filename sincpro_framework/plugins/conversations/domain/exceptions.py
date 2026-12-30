"""What a conversation refuses, and the errors of other contexts it raises: the catalog every
file of the package reads them from.
"""

from sincpro_framework.ddd.exceptions import AggregateNotFound, InvalidValue, StaleAggregate
from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError


class MessageRefused(ClientError):
    """A write the caller may not make on a conversation — the project's `may` said no.

    Not a missing message — the caller reads it —, so not `MessageNotFound`: a screen shows the
    message and says why it cannot be changed.
    """

    failure_kind = FailureKind.PERMISSION_DENIED
    guidance = "The caller may not do this on the message: the project's `may` says who may."


class MessageNotFound(ClientError):
    """The id names no message of this record the caller reads."""

    failure_kind = FailureKind.NOT_FOUND
