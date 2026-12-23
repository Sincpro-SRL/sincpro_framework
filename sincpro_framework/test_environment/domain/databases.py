"""What the environment asks of each database of the application, and how a test leaves it.
`TestDatabase` is the one that does it, on SQLAlchemy — an extra, so nothing here loads it."""

from contextlib import AbstractContextManager
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from sincpro_framework.data_layer.orm import Database


class Isolation(StrEnum):
    """How a test leaves the database as it found it."""

    EMPTY_TABLES = "empty_tables"
    """Every commit happens; every table is emptied after the test."""
    ROLLBACK = "rollback"
    """Everything runs in one transaction, rolled back after the test."""


class IsolatedDatabase(Protocol):
    """One database of the application, as the environment uses it."""

    database: "Database"
    schema: Any
    isolation: Isolation

    def prepare(self) -> None: ...
    def begin_test(self) -> None: ...
    def end_test(self) -> None: ...
    def empty(self) -> None: ...
    def has(self, table: str) -> bool: ...
    def reading(self) -> AbstractContextManager[Any]: ...
    def contents(self) -> dict[str, list[dict[str, Any]]]: ...
