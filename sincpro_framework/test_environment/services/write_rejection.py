"""`WriteRejection`: the tables that take nothing of what a test run writes, in every process.

Context: what proves that a use case writes everything or nothing is a write that fails half way, and a
database seldom does when it is asked. The statement is refused before it reaches the database, with the
error of one that went away; what the application had written before it is there, for the application to
undo. Which run a statement is of is read as a patched call reads it: from the execution that makes it.
"""

from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.databases import IsolatedDatabase
from sincpro_framework.test_environment.domain.writing_statements import writing_statement
from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage

WRITES = writing_statement()


class WriteRejection:
    """What the databases of an environment refuse to write, by test run."""

    def __init__(
        self,
        databases: Sequence[IsolatedDatabase],
        storage: TestRunStorage,
        current_test_run: Callable[[], str],
    ) -> None:
        self.databases = databases
        self.storage = storage
        self.current_test_run = current_test_run

    def _executing(
        self,
        _connection: Any,
        _cursor: Any,
        statement: str,
        parameters: Any,
        _context: Any,
        _many: bool,
    ) -> None:
        test_run_id = self.current_test_run() if WRITES.match(statement) else ""
        if not test_run_id:
            return
        for table in self.storage.marked(test_run_id, "rejecting:"):
            if writing_statement(table).match(statement):
                self.storage.mark(test_run_id, f"rejected:{table}")
                failure = ConnectionError(f"writes to {table} are rejected by the test")
                raise OperationalError(statement, parameters, failure)

    def start(self) -> None:
        for database in self.databases:
            event.listen(database.database.engine, "before_cursor_execute", self._executing)

    def stop(self) -> None:
        for database in self.databases:
            engine = database.database.engine
            if event.contains(engine, "before_cursor_execute", self._executing):
                event.remove(engine, "before_cursor_execute", self._executing)

    def reject(self, test_run_id: str, table: str) -> None:
        """Refused when no database has the table: nothing would ever be rejected."""
        tables = sorted({name for one in self.databases for name in one.contents()})
        if table not in tables:
            raise exceptions.InvalidConfiguration(
                f"{table} is no table of this environment: there are {', '.join(tables)}"
            )
        self.storage.unmark(test_run_id, f"rejected:{table}")
        self.storage.mark(test_run_id, f"rejecting:{table}")

    def accept(self, test_run_id: str, table: str) -> None:
        """A table nothing was written to is a problem of the run: the test proves nothing."""
        self.storage.unmark(test_run_id, f"rejecting:{table}")
        if not self.storage.is_marked(test_run_id, f"rejected:{table}"):
            self.storage.add_problem(
                test_run_id,
                f"nothing was written to {table} while it rejected writes: the test does not "
                "prove what it says",
            )
