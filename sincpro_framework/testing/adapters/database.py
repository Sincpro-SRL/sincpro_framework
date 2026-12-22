"""`TestDatabase`: the project's real database, its schema built once and its data gone after
every test.

    TestDatabase(database, migrations)                         the schema by the project's steps
    TestDatabase(database, [members_tables, payments_tables])  or by its tables' metadata
    TestDatabase(database, migrations, Isolation.ROLLBACK)     undone instead of emptied

Context: a test on the real engine fails where production would — a constraint, a lock, a
query only Postgres refuses. Two ways to leave nothing behind, both the project's choice:

- `Isolation.EMPTY_TABLES` (the default) lets every commit happen and empties every table after
  the test — children first; on Postgres in one `TRUNCATE`. It holds whatever runs the test: a
  server in another thread, a pool, a second connection.
- `Isolation.ROLLBACK` binds every session of the database to one connection inside a
  transaction that is rolled back after the test; a commit of the code releases a savepoint.
  Faster, and correct only while everything runs on that one connection, in this process.

The tables of the migrations' bookkeeping (`alembic_version…`) are never emptied.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import MetaData, Table, event, select, text
from sqlalchemy.exc import OperationalError

from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.writing_statements import writing_statement
from sincpro_framework.testing.infrastructure.configuration import declared_test_target

if TYPE_CHECKING:
    from sqlalchemy import Connection

    from sincpro_framework.data_layer.migrations import Migrations
    from sincpro_framework.data_layer.orm import Database

BOOKKEEPING = "alembic_version"
"""What the name of every table of the migrations' bookkeeping starts with."""


def _transactions_sqlite_honours(engine: Any) -> None:
    """Make SQLite's Python driver begin a transaction when SQLAlchemy says so, and keep its
    savepoints — SQLAlchemy's documented recipe ("Serializable isolation / Savepoints / Transactional
    DDL"); without it the driver commits on its own and a rollback undoes nothing. Connections
    already open are dropped, so each new one follows it."""

    def without_its_own_transactions(driver_connection: Any, _record: Any) -> None:
        driver_connection.isolation_level = None

    def beginning(connection: Any) -> None:
        connection.exec_driver_sql("BEGIN")

    event.listen(engine, "connect", without_its_own_transactions)
    event.listen(engine, "begin", beginning)
    engine.dispose()


class Isolation(StrEnum):
    """How a test leaves the database as it found it."""

    EMPTY_TABLES = "empty_tables"
    """Every commit happens; every table is emptied after the test."""
    ROLLBACK = "rollback"
    """Everything runs in one transaction, rolled back after the test."""


class TestDatabase:
    """One database of the project, as its tests use it."""

    __test__ = False

    def __init__(
        self,
        database: "Database",
        schema: "Migrations | MetaData | Sequence[MetaData]",
        isolation: Isolation = Isolation.EMPTY_TABLES,
    ) -> None:
        """`schema` is how its tables come to exist: the project's `Migrations` — every step,
        as production gets them — or the metadata of its tables."""
        self.database = database
        self.schema = schema
        self.isolation = isolation
        self._tables: list[str] | None = None
        self._connection: Any = None
        self._transaction: Any = None
        if isolation is Isolation.ROLLBACK and database.engine.dialect.name == "sqlite":
            _transactions_sqlite_honours(database.engine)

    def prepare(self) -> None:
        """Build the schema — once, before the first test."""
        if isinstance(self.schema, MetaData):
            self.schema.create_all(self.database.engine)
        elif isinstance(self.schema, Sequence):
            for metadata in self.schema:
                metadata.create_all(self.database.engine)
        else:
            self.schema.upgrade()
        self._tables = None

    def _tables_now(self) -> list[str]:
        """Every table of the database but the bookkeeping, children before their parents."""
        if self._tables is None:
            reflected = MetaData()
            reflected.reflect(self.database.engine)
            self._tables = [
                table.name
                for table in reversed(reflected.sorted_tables)
                if not table.name.startswith(BOOKKEEPING)
            ]
        return self._tables

    def empty_tables(self) -> None:
        """What `empty` does, for who already asked where it runs."""
        tables = self._tables_now()
        if not tables:
            return
        preparer = self.database.engine.dialect.identifier_preparer
        with self.database.engine.begin() as connection:
            if self.database.engine.dialect.name == "postgresql":
                quoted = ", ".join(preparer.quote(name) for name in tables)
                connection.execute(text(f"TRUNCATE {quoted} RESTART IDENTITY CASCADE"))
                return
            for name in tables:
                connection.execute(text(f"DELETE FROM {preparer.quote(name)}"))

    def empty(self) -> None:
        """Every row of every table gone — on Postgres in one `TRUNCATE`, elsewhere children
        first. Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        self.empty_tables()

    def has(self, table: str) -> bool:
        """Whether `table` is one of its tables."""
        return table in self._tables_now()

    @contextmanager
    def reading(self) -> "Generator[Connection, None, None]":
        """A connection that sees what the test wrote: its own transaction's when the isolation is
        `ROLLBACK`, else a new one."""
        if self._connection is not None:
            yield self._connection
            return
        with self.database.engine.connect() as connection:
            yield connection

    def rows(self, table: str) -> list[dict[str, Any]]:
        """Every row of `table`, by its primary key."""
        with self.reading() as connection:
            read = Table(table, MetaData(), autoload_with=connection)
            found = connection.execute(select(read).order_by(*read.primary_key.columns))
            return [dict(row) for row in found.mappings()]

    def contents(self) -> dict[str, list[dict[str, Any]]]:
        """Every row of every table but the migrations' bookkeeping, by table."""
        return {table: self.rows(table) for table in self._tables_now()}

    @contextmanager
    def refusing_writes(
        self, table: str, failure: BaseException | None = None
    ) -> Generator[None, None, None]:
        """Every write to `table` fails inside the block, after what the use case wrote before
        it — how a test proves that a use case writes everything or nothing. `failure` is what is
        raised; none, and it is the `OperationalError` a database that went away gives.

            with orders.refusing_writes("stock"), pytest.raises(OperationalError):
                shop(CommandApproveOrder(order_id=order))
            assert order_status(order) == "waiting"
        """
        writing = writing_statement(table)

        def refused(
            _connection: Any,
            _cursor: Any,
            statement: str,
            parameters: Any,
            _context: Any,
            _many: bool,
        ) -> None:
            if writing.match(statement):
                raise failure or OperationalError(
                    statement, parameters, ConnectionError(f"writes to {table} are refused")
                )

        if table not in self._tables_now():
            raise exceptions.ProgrammingError(
                f"{table} is no table of this database: {', '.join(sorted(self._tables_now()))}"
            )
        event.listen(self.database.engine, "before_cursor_execute", refused)
        try:
            yield
        finally:
            event.remove(self.database.engine, "before_cursor_execute", refused)

    def begin_test(self) -> None:
        """What a test starts from: with `ROLLBACK`, every session bound to one connection
        inside a transaction of the test."""
        if self.isolation is not Isolation.ROLLBACK:
            return
        self._connection = self.database.engine.connect()
        self._transaction = self._connection.begin()
        self.database.open_session.configure(
            bind=self._connection, join_transaction_mode="create_savepoint"
        )

    def end_test(self) -> None:
        """Leave nothing behind: the transaction rolled back, or every table emptied."""
        if self.isolation is not Isolation.ROLLBACK:
            self.empty()
            return
        try:
            self._transaction.rollback()
        finally:
            self._connection.close()
            self.database.open_session.configure(
                bind=self.database.engine, join_transaction_mode="conservative_savepoint"
            )
            self._connection = self._transaction = None
