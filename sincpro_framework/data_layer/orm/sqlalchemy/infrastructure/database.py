"""A database: one engine, one session factory, and what every statement reports.

`session()` commits when the block ends and rolls back when it raises, so nothing above this
line can write a half-finished change.

Two things every database does without being asked. It stamps the write: `updated_at` on
whatever it is about to update, and `created_by` / `updated_by` when the provider said who is
writing, so those are true through every write path, including a raw session somebody opens by
hand. And it observes itself: every statement goes to the logger at DEBUG, to a span when the
process is collecting, and every failure to the error tracker; see `observability.py`.
"""

import re
import weakref
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from datetime import UTC
from typing import Any

from sincpro_log.logger import LoggerProxy
from sqlalchemy import DateTime, Dialect, Engine, create_engine, event
from sqlalchemy.dialects import sqlite
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import TextClause

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.change_tracking import (
    record_flushed_changes,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.engine_errors import named
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.flushing import goes_out
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.in_place_changes import (
    IN_PLACE,
    watch_in_place,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.observability import observe
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_after_rollback import (
    read_after_rollback,
    records_put_back,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_before_commit import (
    read_before_commit,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_tracking import (
    note_statement_reads,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.transaction_hooks import (
    install as hooks_per_transaction,
)
from sincpro_framework.ddd.criteria.domain.accents import FOLDING_FUNCTION, fold
from sincpro_framework.ddd.criteria.domain.local_time import (
    LOCAL_TIME_FUNCTION,
    local_text,
    local_time,
)
from sincpro_framework.ddd.editing.preview import is_read_only
from sincpro_framework.ddd.entity import utc_now
from sincpro_framework.ddd.repositories.data_filters import DataFilter, DataFilters
from sincpro_framework.ddd.repositories.repository import refuse_writing_in_preview


def _stamping(actor: Callable[[], str | None] | None) -> Callable[[Session], None]:
    """The `before_flush` hook that writes when, and who, without a use case remembering to.

        an updated record  →  updated_at, and updated_by when an actor is configured
        a new record       →  updated_at = created_at, and created_by when an actor is configured

    An insert is the first write, so `updated_at` is when it was last written from the start and
    "untouched since" is one column. `is_modified` and not membership in `dirty` alone: an
    attribute set to the value it already held marks the object dirty without changing a column,
    and stamping that would record a write that never happened. The actor is read per flush and
    never raises: a request with no user behind it writes `None` rather than failing the
    transaction.
    """

    def who() -> str | None:
        """The actor, or `None` when there is none or it raised."""
        if actor is None:
            return None
        try:
            return actor()
        except Exception:
            return None

    def stamp(session: Session) -> None:
        """One flush stamped; only the records this flush writes (`goes_out`).

        1. Each dirty record whose columns really changed: `updated_at`, and `updated_by`
           when an actor answered.
        2. Each new record: `updated_at` from `created_at` when unset, and `created_by` when
           an actor answered and nobody set it.
        """
        now = utc_now()
        acting = who()
        for record in session.dirty:
            if not goes_out(session, record):
                continue
            if hasattr(record, "updated_at") and session.is_modified(record):
                record.updated_at = now
                if acting is not None and hasattr(record, "updated_by"):
                    record.updated_by = acting
        for record in session.new:
            if not goes_out(session, record):
                continue
            if hasattr(record, "updated_at") and record.updated_at is None:
                record.updated_at = getattr(record, "created_at", now)
            if (
                acting is not None
                and hasattr(record, "created_by")
                and record.created_by is None
            ):
                record.created_by = acting

    return stamp


def _enforcing_foreign_keys(connection: Any, _record: Any) -> None:
    """SQLite leaves foreign keys unenforced unless each connection asks — so a test on SQLite
    would write the orphan Postgres refuses in production. Asked on every new connection, as
    Django and Rails do."""
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _durable_commits(connection: Any, _record: Any) -> None:
    """What was committed is on the disk, whatever the power does next: SQLite's own default, except
    on macOS, where the disk itself has to be asked. Said on every new connection, because the
    setting lives on it.

    Context: asking takes some 4 ms for each commit, 12 in the mode a new file has. A database that
    is used for real is in write-ahead mode; the one of a test is not, and does not pay for it. The
    SQLite of macOS, which some Pythons use, asks for the order alone: a cut may take the last
    commits, and never damages the file.
    """
    cursor = connection.cursor()
    cursor.execute("PRAGMA synchronous=FULL")
    if cursor.execute("PRAGMA journal_mode").fetchone() == ("wal",):
        cursor.execute("PRAGMA fullfsync=ON")
    cursor.close()


def _folding_text(connection: Any, _record: Any) -> None:
    """SQLite has no `translate`, so the text read without case or accents is a function this
    connection is given: `fold`, the same one the in-memory evaluator uses — `NULL` for a `NULL`,
    as a function over a column answers. Given on every new connection, because a function lives
    on the connection that registered it."""
    connection.create_function(
        FOLDING_FUNCTION,
        1,
        lambda value: None if value is None else fold(str(value)),
        deterministic=True,
    )


def _local_time(connection: Any, _record: Any) -> None:
    """SQLite has no time zones, so reading an instant on the caller's clock is a function this
    connection is given: `local_text`, the conversion the in-memory store uses, over the IANA
    database Python carries — daylight saving included. Django gives SQLite its date truncation
    with time zones the same way. Given on every new connection, as `fold` is."""
    connection.create_function(LOCAL_TIME_FUNCTION, 2, local_text, deterministic=True)


class _SqliteInstant(sqlite.DATETIME):
    """SQLite writes a date-time as text with no zone, and what it holds is read as UTC: one that
    carries another zone is written as UTC reads it, the same instant every other engine stores.

        2026-01-09T20:00-04:00    ->  "2026-01-10 00:00:00.000000", in a row and in a filter
                                  ->  2026-01-10T00:00Z, read from a `DateTime(timezone=True)`
                                  ->  2026-01-10T00:00, read from a `DateTime`

    Context: SQLAlchemy writes the clock it was given and leaves the offset out — 20:00, four
    hours before —, and reads it with none: a screen takes that for the hour of its own clock.
    """

    def bind_processor(self, dialect: Dialect) -> Any:
        written: Any = super().bind_processor(dialect)
        return lambda value: written(local_time(value, UTC))

    def result_processor(self, dialect: Dialect, coltype: Any) -> Any:
        read: Any = super().result_processor(dialect, coltype)
        if not self.timezone:
            return read

        def with_its_zone(value: Any) -> Any:
            moment = read(value)
            return None if moment is None else moment.replace(tzinfo=UTC)

        return with_its_zone


ENGINES: "weakref.WeakSet[Engine]" = weakref.WeakSet()
"""Every engine built here: what has to forget its compiled statements when a mapper changes."""


FILTERS = "sincpro_data_filters"
"""The key of `Session.info` that holds a database's own data filters."""


class Database:
    """One engine, its pool and its session factory — and the rules every write through it
    follows, whoever opens the session.

        database = Database("postgresql+psycopg://…", actor=lambda: current_user())
        with database.session() as session:          commits at the end, rolls back on error
            session.add(row)
        database.after_commit(lambda session: cache.clear())

    Context: the stamping, the change tracking, the preview guard and the read tracking hang
    on the session factory rather than on a repository, so a plain session a script opens by
    hand follows them too.
    """

    def __init__(
        self,
        url: str,
        echo: bool = False,
        logger: LoggerProxy | None = None,
        actor: Callable[[], str | None] | None = None,
        enforce_foreign_keys: bool = False,
        filters: "DataFilters | Iterable[DataFilter]" = (),
        **engine_options: Any,
    ):
        """One engine, one connection pool, one session factory.

            Database("sqlite:///catalog.sqlite3")
            Database("postgresql+psycopg://…", pool_size=10, pool_pre_ping=True)
            Database(url, logger=bus.logger)      →  the queries land in that bus's log

        `engine_options` go straight to `create_engine`: the provider decides the pool, the
        driver arguments and everything else about how this process reaches its database.
        The framework picks no driver and no pool.

        `logger` is where every statement is reported at DEBUG; without one, the layer logs
        as `sincpro_framework.sql`. Tracing and error reporting need no argument: they follow
        what the process already configured.

        `actor` answers who is writing, for an `AuditedMixin` aggregate:
        `Database(url, actor=lambda: bus.current_context().get("user_id"))`. It is read on
        every flush, so one database serves every request of a process.

        `filters` are its data filters — global query filters every read of its sessions applies
        and every write is checked against, whoever opens the session
        (`ddd.repositories.data_filters`); more are added with `database.filters.add(...)`.

        `enforce_foreign_keys` makes SQLite refuse an orphan, as Postgres does — off by default
        while one flush can still insert a child before its parent of another aggregate type
        (see the review log); on, a test on SQLite fails where production would.

        1. The URL, the database's name from it, and the engine — registered among `ENGINES`
           and observed (statements logged, traced) under that name.
        2. On SQLite, every new connection given the text and time functions it lacks and commits
           that are on the disk — and its foreign keys turned on with `enforce_foreign_keys` —,
           and an instant written as UTC reads it, and read with its zone.
        3. The session factory: nothing expires on commit, autoflush on, in-place changes
           watched — first, so the next hooks see them as changes.
        4. Before each flush, in this order: the stamping, the change tracking, the preview
           guard.
        5. On each ORM statement: the preview guard and the note of what it reads.
        6. Before each commit, the columns a flush left expired on what it wrote read again
           (`read_before_commit.py`); after a rollback, the records put back as they were
           (`read_after_rollback.py`).
        Final: the hooks a transaction runs on commit and rollback attached to the factory.
        """
        self.url = url
        self.name: str = make_url(url).database or ""
        self.engine: Engine = create_engine(url, echo=echo, **engine_options)
        ENGINES.add(self.engine)
        observe(self.engine, self.name, logger)
        if enforce_foreign_keys and self.engine.dialect.name == "sqlite":
            event.listen(self.engine, "connect", _enforcing_foreign_keys)
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine, "connect", _durable_commits)
            event.listen(self.engine, "connect", _folding_text)
            event.listen(self.engine, "connect", _local_time)
            dialect = self.engine.dialect
            dialect.colspecs = {**dialect.colspecs, DateTime: _SqliteInstant}

        self.filters: DataFilters = (
            filters if isinstance(filters, DataFilters) else DataFilters(*filters)
        )
        """The data filters of this database: read by every statement, checked on every write."""
        self.open_session: sessionmaker[Session] = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            autoflush=True,
            info={IN_PLACE: True, FILTERS: self.filters},
        )
        self.actor = actor
        # First of what a write runs: a value changed inside is a change like any other by the
        # time the stamping and the change tracking look.
        watch_in_place(self.open_session)
        # A record answers after its unit of work was undone: seen before the stamping moves it.
        read_after_rollback(self.open_session)
        # The two things the framework guarantees about a write, through the same door anybody
        # else uses. On the moment that sees every write, rather than on the repository, because
        # a use case holding a plain session must not be able to step around them.
        self.before_flush(_stamping(actor))
        self.before_flush(record_flushed_changes)
        # A preview stores nothing, whichever door a write takes: a repository call, a unit of
        # work committing what it tracks, a plain session.
        self.before_flush(_refused_in_preview)
        event.listen(self.open_session, "do_orm_execute", _statement_refused_in_preview)
        event.listen(self.open_session, "do_orm_execute", note_statement_reads)
        # A record answers what a flush expired — a computed field — after its session closed.
        read_before_commit(self.open_session)
        hooks_per_transaction(self.open_session)

    def before_flush(self, run: "Callable[[Session], None]") -> "Database":
        """Runs before this database writes anything, for every session it ever opens.

            database.before_flush(lambda session: ...)

        The moment that sees **every** write — through a repository, through a plain session, a
        script, a migration. A rule on a repository runs for whoever goes through that
        repository; this runs for whoever touches this database, which is why the stamping and
        the change tracking are registered here and not there.

        The session is what the block is handed: `session.new`, `session.dirty` and
        `session.deleted` are what is about to happen, and the records can still be changed —
        which is what makes this the moment to stamp one.

        **Not the place to publish.** The transaction has not committed and can still be undone.

        Answers the database, so several read as one wiring.
        """
        event.listen(
            self.open_session,
            "before_flush",
            lambda session, _context, _instances: run(session),
        )
        return self

    def after_flush(self, run: "Callable[[Session], None]") -> "Database":
        """Runs once the statements have gone out, before the transaction commits.

            database.after_flush(lambda session: ...)

        What a record looks like now that the database has seen it — a generated id, a default
        the engine filled. Still inside the transaction, so this is not where the world is told
        either; a rollback after this leaves nothing behind.
        """
        event.listen(self.open_session, "after_flush", lambda session, _context: run(session))
        return self

    def after_commit(self, run: "Callable[[Session], None]") -> "Database":
        """Runs once the transaction committed: what was written is final.

            database.after_commit(lambda session: ...)

        The moment to let go of what a write made stale — a held read, a cached answer. At
        `after_flush` it is a race: a read between the flush and the commit holds the rows the
        commit is about to change. The session can no longer write here.
        """
        event.listen(self.open_session, "after_commit", run)
        return self

    def after_rollback(self, run: "Callable[[Session], None]") -> "Database":
        """Runs once the transaction was undone: nothing it flushed was written.

            database.after_rollback(lambda session: ...)

        What was noted at a flush to act on at the commit is forgotten here.
        """
        event.listen(self.open_session, "after_rollback", run)
        return self

    @contextmanager
    def session(self) -> Generator[Session]:
        """A unit of work.

            with database.session() as session:   →  commits when the block ends
            an exception inside                   →  rolls back, then re-raises

        Nothing above this line can write a half-finished change. What the engine refuses — a
        lock it would not wait for, a serialization failure at the commit — leaves named by
        what happened (`engine_errors.py`), and the records in hand are left as they were when
        the unit first had them.
        """
        session = self.open_session()
        try:
            with named("the unit of work"):
                yield session
                session.commit()
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()
            records_put_back(session)


def _refused_in_preview(session: Session) -> None:
    """A flush with something to write, inside `read_only()`, is refused: `record_changes`,
    the commit of a unit of work tracking changes, a record added to the session by hand.

    Outside the guard: a statement sent on a raw connection, and a thread started without the
    framework's context (`ContextExecutor`), which does not see the preview at all.
    """
    if session.new or session.dirty or session.deleted:
        refuse_writing_in_preview("a flush")


def reads_only(sql: str) -> bool:
    """Whether a text statement is one read and nothing else.

        SELECT … / WITH … SELECT … / -- a note\nSELECT …          →  True
        WITH … UPDATE … / SELECT … FOR UPDATE / SELECT 1; DELETE …  →  False

    Conservative on purpose: a single statement, starting with SELECT, or with WITH and no word
    that writes anywhere in it, and no row lock. A rare read that trips it — a column named
    `update` inside a WITH — is refused inside a preview; outside one nothing is asked.
    """
    body = LEADING_NOISE.sub("", sql).rstrip().rstrip(";")
    if ";" in body or LOCKING.search(body):
        return False
    first = body.split(None, 1)[0].upper() if body else ""
    if first == "SELECT":
        return True
    return first == "WITH" and WRITING.search(body) is None


def _statement_refused_in_preview(state: Any) -> None:
    """A statement sent through a session inside `read_only()` that writes or locks is refused:
    an INSERT, UPDATE or DELETE, a text statement that is not a read, a read that locks rows.

        UPDATE … / text("DELETE …")             →  ProgrammingError
        SELECT … FOR UPDATE                      →  ProgrammingError
        SELECT … / text("SELECT …")             →  runs, without an autoflush
    """
    if not is_read_only():
        return
    if state.is_select:
        # A read inside a preview never flushes what the unit of work holds pending: that
        # flush would be a write, refused, and the read would fail for nothing. The preview
        # sees what is stored, not the unit of work's unflushed changes.
        state.update_execution_options(autoflush=False)
    if state.is_insert or state.is_update or state.is_delete:
        refuse_writing_in_preview("a statement that writes")
    statement = state.statement
    if isinstance(statement, TextClause) and not reads_only(statement.text):
        refuse_writing_in_preview("a text statement that is not a read")
    if getattr(statement, "_for_update_arg", None) is not None:
        refuse_writing_in_preview("a read that locks rows")


LEADING_NOISE = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/|\()*", re.DOTALL)
"""Whitespace, comments and opening parentheses before a statement's first word."""
LOCKING = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+)?(?:UPDATE|SHARE|KEY\s+SHARE)\b", re.IGNORECASE)


WRITING = re.compile(r"\b(?:INSERT|UPDATE|DELETE|MERGE)\b", re.IGNORECASE)
