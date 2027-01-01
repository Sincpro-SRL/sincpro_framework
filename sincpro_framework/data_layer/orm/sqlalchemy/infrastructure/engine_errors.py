"""What the engine reported, named by what happened.

    with named("one of 3 records (Invoice)"):
        session.flush()

    23505 · 1062 · UNIQUE, PRIMARYKEY                →  DuplicateAggregate     resolve the twin
    23503 · 1451, 1452 · FOREIGNKEY                  →  ConstraintViolation    a foreign key
    23502, 23514 · 1048, 3819 · NOTNULL, CHECK       →  ConstraintViolation    a rule of the table
    40001, 40P01 · 1213, 1205 · BUSY, LOCKED         →  TransactionConflict    run it again
    55P03, 57014 · 3572                              →  TimedOut               the bound it was given
    a newer version than the one written over        →  StaleAggregate         read again
    a block that goes on after a refused write       →  ProgrammingError       savepoint()

Read in the order the drivers make reliable: the SQLSTATE Postgres drivers carry, the error
number MySQL ones carry, the name SQLite gives since Python 3.11, and the message last. An error
that matches none is not translated: a driver failure nobody can name is better seen as it is.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.exc import DBAPIError, PendingRollbackError
from sqlalchemy.orm.exc import StaleDataError

from sincpro_framework.data_layer import exceptions

Fact = tuple[type[exceptions.DomainError] | type[exceptions.TimedOut], str]

DUPLICATE: Fact = (exceptions.DuplicateAggregate, "collides with a record already stored")
FOREIGN_KEY: Fact = (exceptions.ConstraintViolation, "breaks a foreign key")
RULE: Fact = (exceptions.ConstraintViolation, "breaks a rule the table holds")
CONFLICT: Fact = (
    exceptions.TransactionConflict,
    "lost to another transaction; run the unit of work again on a fresh read",
)
BOUND: Fact = (
    exceptions.TimedOut,
    "stopped at a bound it was given — a lock it was told not to wait for, or its timeout",
)

SQLSTATES: dict[str, Fact] = {
    "23505": DUPLICATE,
    "23503": FOREIGN_KEY,
    "23502": RULE,
    "23514": RULE,
    "40001": CONFLICT,
    "40P01": CONFLICT,
    "55P03": BOUND,
    "57014": BOUND,
}
MYSQL_ERRORS: dict[int, Fact] = {
    1062: DUPLICATE,
    1451: FOREIGN_KEY,
    1452: FOREIGN_KEY,
    1048: RULE,
    3819: RULE,
    1213: CONFLICT,
    1205: CONFLICT,
    3572: BOUND,
}
SQLITE_ERRORS: dict[str, Fact] = {
    "SQLITE_CONSTRAINT_UNIQUE": DUPLICATE,
    "SQLITE_CONSTRAINT_PRIMARYKEY": DUPLICATE,
    "SQLITE_CONSTRAINT_FOREIGNKEY": FOREIGN_KEY,
    "SQLITE_CONSTRAINT_NOTNULL": RULE,
    "SQLITE_CONSTRAINT_CHECK": RULE,
    "SQLITE_BUSY": CONFLICT,
    "SQLITE_LOCKED": CONFLICT,
}
MESSAGES: dict[str, Fact] = {
    "UNIQUE constraint failed": DUPLICATE,
    "FOREIGN KEY constraint failed": FOREIGN_KEY,
    "NOT NULL constraint failed": RULE,
    "CHECK constraint failed": RULE,
    "database is locked": CONFLICT,
}


def _fact_of(error: Any) -> Fact | None:
    """What a driver's error means, read from what that driver carries; `None` when unknown.

    1. The SQLSTATE (`sqlstate`, or psycopg2's `pgcode`) — Postgres and any standard driver.
    2. MySQL's error number, the first of the error's `args`.
    3. SQLite's extended error name (`sqlite_errorname`, Python 3.11+).
    Final: the start of the message, for a SQLite older than that.

        IntegrityError(sqlstate="23505")             ->  DUPLICATE
        sqlite3.IntegrityError("UNIQUE constraint failed: …")  ->  DUPLICATE
    """
    sqlstate = getattr(error, "sqlstate", None) or getattr(error, "pgcode", None)
    if sqlstate in SQLSTATES:
        return SQLSTATES[sqlstate]
    number = error.args[0] if getattr(error, "args", None) else None
    if isinstance(number, int) and number in MYSQL_ERRORS:
        return MYSQL_ERRORS[number]
    name = getattr(error, "sqlite_errorname", None)
    if name in SQLITE_ERRORS:
        return SQLITE_ERRORS[name]
    message = str(error)
    return next(
        (fact for prefix, fact in MESSAGES.items() if message.startswith(prefix)), None
    )


@contextmanager
def named(subject: str) -> Generator[None]:
    """Runs a block against the engine and re-raises what it refused as the vocabulary's own
    exception about `subject`.

        with named("Invoice F-1"): session.flush()     # a second F-1 on Postgres
            ->  DuplicateAggregate("Invoice F-1 collides with a record already stored")
        with named("the unit of work"): session.commit()   # a version written over
            ->  StaleAggregate("the unit of work changed since it was read; read it again …")

    The exception answers whoever asked, so what the engine said — its statement, the
    constraint, the value that collided — is a note on it: the log and the traceback show it,
    and no wire does.

    A driver error none of the tables names is re-raised as SQLAlchemy raised it. A refused
    write undoes its unit of work whole, so what the block asks after catching it is a mistake in
    the block, and named as one.
    """
    try:
        yield
    except PendingRollbackError as error:
        raise exceptions.ProgrammingError(
            "a write of this unit of work was refused, and undid all of it: nothing more runs "
            "in it. Let that error leave the block, or give the write that may be refused a "
            "savepoint() of its own"
        ) from error
    except StaleDataError as error:
        stale = exceptions.StaleAggregate(
            f"{subject} changed since it was read; read it again before writing"
        )
        stale.add_note(str(error))
        raise stale from error
    except DBAPIError as error:
        fact = _fact_of(error.orig)
        if fact is None:
            raise
        exception, phrase = fact
        refused = exception(f"{subject} {phrase}")
        refused.add_note(str(error.orig))
        raise refused from error
