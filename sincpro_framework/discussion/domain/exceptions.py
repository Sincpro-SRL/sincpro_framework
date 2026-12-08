"""What a record's discussion refuses, and the errors of other contexts it raises: the catalog
every file of the package reads them from.
"""

from sincpro_framework.ddd.exceptions import AggregateNotFound, InvalidValue
from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError


class CommentRefused(ClientError):
    """A discussion's write the caller may not make: a note without the right to write notes, or
    a change to a comment the project does not let this caller make (`may_amend`).

    Not a missing record — the caller reads it —, so not `AggregateNotFound`: a screen shows the
    comment and says why it cannot be changed.
    """

    failure_kind = FailureKind.PERMISSION_DENIED
    guidance = (
        "The caller may not write this on the record: a note needs the right to write notes, "
        "and a change to a comment the right the project gives for it."
    )
