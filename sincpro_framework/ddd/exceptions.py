"""What the vocabulary refuses, in its own words — each on the base that says who caused it.

    DomainError           a rule of the business says no                   (domain, 422)
      StaleAggregate        a write lost to a newer version                  (conflict, 409)
      DuplicateAggregate    a write collided with a unique value             (conflict, 409)
      TransactionConflict   the transaction lost to another one              (conflict, 409)
      ConstraintViolation   the database refused the write by a rule of its own
    InvalidCriteria       the caller asked what cannot be answered          (invalid, 400)
    InvalidValue          a form's value its field cannot take, and where   (invalid, 422)
      ChecksFailed          every `@check` a save found broken, each where it points
      ImportRefused         every record a file could not import, each at its cell
    CurrencyMismatch      two currencies added, subtracted or compared      (invalid, 422)
    AggregateNotFound     the record the caller named is not there          (not found, 404)
    CommentRefused        a note or a change to a comment the caller may not make
                                                                            (permission denied, 403)
    TimedOut              the engine stopped at a bound it was given        (unavailable, 503)
    RelationNotResolved   the code read a relation nobody asked for         (internal, 500)

A stale version and a lost transaction are the ones worth running again. A project's own error
declares another kind with `failure_kind = FailureKind...` on its class.
"""

from sincpro_framework.common.failures.problem import FieldError, NextStep, Problem, pointer
from sincpro_framework.context import DraftConflict
from sincpro_framework.exceptions import (
    ClientError,
    DependencyNotRegistered,
    FailureKind,
    FrameworkError,
    ProgrammingError,
    ServiceUnavailableError,
)


class DomainError(FrameworkError):
    """A rule of the business says no — the request was well formed, and the answer is a refusal.
    Its message is the answer, written for whoever asked, and told to them."""

    failure_kind = FailureKind.DOMAIN


class InvalidCriteria(ClientError):
    """What was asked cannot be answered: an ordering that would lose rows, a cursor from
    another ordering, a field that is not there."""


class InvalidValue(ClientError):
    """A value the caller sent that its field cannot take, with where it is — a line of an
    invoice included — so the answer points at it and a screen marks that cell.

        InvalidValue("InvoiceLine.quantity cannot take 'two': …", ("lines", 3, "quantity"))
        ->  Problem(errors=[FieldError(pointer="#/values/lines/3/quantity", detail="…")])
        InvalidValue("not a valid RUC", ("tax_id",), field="customer")
        ->  Problem(errors=[FieldError(pointer="#/customer/tax_id", detail="…")])

    `path` is where the value is inside the record, empty when the value is wrong as a whole — a
    line that cannot be built — and then the pointer is the line itself. `field` is the field of
    the request that carries the record: `values` in an `Edit` and a `PreviewEntity`, which is what
    `apply_values` refuses into; a project's own rule — a hook, a Feature — raises it with its own.
    """

    def __init__(
        self,
        message: str,
        path: tuple[str | int, ...] = (),
        field: str = "values",
        rule: str | None = None,
    ) -> None:
        """`message` is what the caller reads; `path` and `field` say where it points. An
        `@check` that raises it with no `path` points at the first field it watches."""
        super().__init__(message)
        self.path = path
        self.field = field
        self.rule = rule

    def within(self, *outer: str | int) -> "InvalidValue":
        """The same refusal seen from the record that holds it: `outer` before its path.

            InvalidValue("…", ("qty",)).within("lines", 3).path    ->  ("lines", 3, "qty")

        What a list of lines raises when one of them refuses a value, so the pointer reaches
        the cell and the message stays the one the line wrote.
        """
        return InvalidValue(str(self), (*outer, *self.path), self.field, self.rule)

    def refine_problem(self, problem: Problem) -> Problem:
        """The problem with the value it points at: `#/<field>/<path>`."""
        return problem.model_copy(
            update={
                "errors": [
                    FieldError(
                        pointer=pointer((self.field, *self.path)),
                        detail=str(self),
                        rule=self.rule,
                    )
                ]
            }
        )


class ChecksFailed(InvalidValue):
    """Every `@check` a save found broken in one aggregate — its lines' included — so the caller
    fixes them all in one round and a screen marks each field.

        ChecksFailed((InvalidValue("needs a deadline", ("deadline",)),
                      InvalidValue("price below cost", ("lines", 2, "price"))))
        ->  Problem(errors=[FieldError(pointer="#/values/deadline", …),
                            FieldError(pointer="#/values/lines/2/price", …)])

    It is an `InvalidValue`: whoever handles one handles this; `failures` holds each, in the
    order the save found them — the lines first, then the aggregate.
    """

    def __init__(self, failures: tuple[InvalidValue, ...]) -> None:
        """`failures` are the checks that failed, at least one; the message reads them all."""
        first = failures[0]
        super().__init__("; ".join(str(one) for one in failures), first.path, first.field)
        self.failures = failures

    def within(self, *outer: str | int) -> "ChecksFailed":
        """The same failures seen from the record that holds the aggregate."""
        return ChecksFailed(tuple(one.within(*outer) for one in self.failures))

    def refine_problem(self, problem: Problem) -> Problem:
        """The problem with one error per failure, each pointing at its value."""
        return problem.model_copy(
            update={
                "errors": [
                    FieldError(
                        pointer=pointer((one.field, *one.path)),
                        detail=str(one),
                        rule=one.rule,
                    )
                    for one in self.failures
                ]
            }
        )


class ImportRefused(InvalidValue):
    """A file an import does not take: every record it could not read, find or judge, each
    pointing at its cell, so the file is fixed in one round. A store that transacts wrote
    nothing of it; one that does not kept the batches before the first failure.

        ImportRefused((InvalidValue("no Country has code 'BX'", (12, "country_id"), "content"),
                       InvalidValue("must be > 0", (14, "lines", 0, "quantity"), "content")))
        ->  Problem(errors=[FieldError(pointer="#/content/12/country_id", …),
                            FieldError(pointer="#/content/14/lines/0/quantity", …)])

    An `InvalidValue`: whoever handles one handles this; `failures` holds each, in the file's
    order.
    """

    def __init__(self, failures: tuple[InvalidValue, ...]) -> None:
        """`failures` are the cells refused, at least one; the message counts them and reads
        the first."""
        first = failures[0]
        super().__init__(
            f"{len(failures)} problem{'s' if len(failures) > 1 else ''} in the file; the "
            f"first: {first}",
            first.path,
            first.field,
            first.rule,
        )
        self.failures = failures

    def refine_problem(self, problem: Problem) -> Problem:
        """The problem with one error per failure, each pointing at its cell."""
        return problem.model_copy(
            update={
                "errors": [
                    FieldError(
                        pointer=pointer((one.field, *one.path)),
                        detail=str(one),
                        rule=one.rule,
                    )
                    for one in self.failures
                ]
            }
        )


class StaleAggregate(DomainError):
    """A save found a newer version of the aggregate than the one it was handed.

    Somebody else wrote between this caller's read and its write. The caller's fix is to
    read again and decide over the current state, never to retry the same write.
    """

    failure_kind = FailureKind.CONFLICT


class DuplicateAggregate(DomainError):
    """A save collided with a value the storage holds unique — an identity, a fingerprint.

    Reported as the vocabulary's own word so a use case can resolve the race it was written
    for, without importing the driver's exception to do it.
    """

    failure_kind = FailureKind.CONFLICT
    next_step = NextStep.DO_NOT_RETRY
    guidance = "It already exists: read it instead of writing it again."


class ConstraintViolation(DomainError):
    """The database refused a write a rule of its own forbids: a reference to a row that does
    not exist, an empty value where one is required, a check.

    Unlike a race, running it again changes nothing — the write itself is wrong. The engine's
    message, naming the constraint, is carried in this one.
    """


class TransactionConflict(DomainError):
    """The transaction lost to another one running at the same time: a serialization failure,
    a deadlock, a row lock it would not wait for.

    The one failure that is cured by running the whole unit of work again on a fresh read —
    which is what `Repository.retrying` does by default.
    """

    failure_kind = FailureKind.CONFLICT


class TimedOut(ServiceUnavailableError):
    """The engine stopped at a bound the unit of work set: a row lock it was told not to wait
    for (`nowait`), or a statement past `timeout`.

    Not retried by `Repository.retrying` — the bound was the caller's choice, and running into it
    again at once is what it was set to avoid. A worker that wants the next free row asks
    `skip_locked`.
    """


class RelationNotResolved(ProgrammingError):
    """A relation was read that nobody asked for, outside a unit of work.

    Inside `context()` a relation resolves on first touch. Outside, the record is detached and
    a loop over two hundred rows would be two hundred queries hidden in an attribute access;
    name the relation in the criteria's specification instead.
    """


class CurrencyMismatch(ClientError):
    """Two amounts of different currencies added, subtracted, compared or converted by a rate
    of neither — BOB + USD is never a number; a rate converts them."""

    failure_kind = FailureKind.INVALID


class AggregateNotFound(ClientError):
    """A read named one record by its identity and there is none: never stored, archived, or
    outside the scope the repository was narrowed to.

    What `Get` answers instead of an empty record, so every wire says «not found» its own way.
    """

    failure_kind = FailureKind.NOT_FOUND


class CommentRefused(ClientError):
    """A discussion's write the caller may not make: a note without the right to write notes, or
    an edit, a deletion or a restoration of a comment that is somebody else's.

    Not a missing record — the caller reads it —, so not `AggregateNotFound`: a screen keeps the
    comment and says why it cannot be changed.
    """

    failure_kind = FailureKind.PERMISSION_DENIED


class Unreadable(ValueError):
    """A value that will not become the type its field holds."""
