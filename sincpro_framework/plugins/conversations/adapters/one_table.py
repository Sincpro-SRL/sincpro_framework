"""Moving a deployment's messages into one table, inside a migration step — the rows already
stored, typed as the context they belong to.

    def upgrade() -> None:                                  # a step of the migrations timeline
        connection = op.get_bind()
        fold_messages(connection, "sales_messages", "messages", SalesMessage,
                      "sales_message_events", "message_events")
        type_messages(connection, "messages", {"billing": BillingMessage})

Context: one table tells each row's class by `extension_type`. A row copied from a context's own
table, or saved on the shared table before its context had a class of its own, has none, and a
context's class never reads it. These two functions write it once; afterwards every save writes
it by itself. Plain SQL over the connection the step is given, on any database the framework
maps: nothing is read into Python.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import inspect, text

from sincpro_framework.common.naming import qualified_name

TYPE_COLUMN = "extension_type"
"""Where a shared message table stores each row's class."""


def _columns(connection: Any, table: str) -> list[str]:
    """The column names of `table`, as the database has them."""
    return [one["name"] for one in inspect(connection).get_columns(table)]


def _copied(connection: Any, source: str, target: str, typed_as: str | None) -> int:
    """Every row of `source` into `target`, the columns both have; `typed_as`, when given, is
    the class each row stores in `extension_type`. A row already in `target` is not copied."""
    quote = connection.dialect.identifier_preparer.quote
    taken = set(_columns(connection, target))
    shared = [
        name for name in _columns(connection, source) if name in taken and name != TYPE_COLUMN
    ]
    into = [quote(name) for name in shared]
    picked = [f"s.{quote(name)}" for name in shared]
    if typed_as is not None:
        into.append(quote(TYPE_COLUMN))
        picked.append(":typed_as")
    statement = text(
        f"INSERT INTO {quote(target)} ({', '.join(into)}) "
        f"SELECT {', '.join(picked)} FROM {quote(source)} s "
        f"WHERE NOT EXISTS (SELECT 1 FROM {quote(target)} t WHERE t.{quote('id')} = s.{quote('id')})"
    )
    return connection.execute(statement, {"typed_as": typed_as}).rowcount


def fold_messages(
    connection: Any,
    source: str,
    target: str,
    message_class: type,
    source_events: str | None = None,
    target_events: str | None = None,
) -> int:
    """A context's own message table copied into the shared one, each row typed as
    `message_class` — and, when named, its event table into the shared events table. Run again,
    it copies only what is not there yet. The source tables are left as they are: dropping them
    is a later step of the project's, once the new reads are checked.

        fold_messages(connection, "sales_messages", "messages", SalesMessage,
                      "sales_message_events", "message_events")
        ->  1240    # messages copied
    """
    copied = _copied(connection, source, target, qualified_name(message_class))
    if source_events is not None and target_events is not None:
        _copied(connection, source_events, target_events, None)
    return copied


def type_messages(connection: Any, table: str, classes: Mapping[str, type]) -> int:
    """Rows of the shared table that store no class, typed by the bounded context of the record
    they are about: `subject_type` is `<bounded_context>.<Entity>`.

        type_messages(connection, "messages", {"sales": SalesMessage, "billing": BillingMessage})
        ->  310     # rows typed

    A row of a context not named keeps no class: it is read only as `Message`.
    """
    quote = connection.dialect.identifier_preparer.quote
    typed = 0
    for bounded_context, message_class in classes.items():
        statement = text(
            f"UPDATE {quote(table)} SET {quote(TYPE_COLUMN)} = :identity "
            f"WHERE {quote(TYPE_COLUMN)} IS NULL AND {quote('subject_type')} LIKE :prefix"
        )
        typed += connection.execute(
            statement,
            {"identity": qualified_name(message_class), "prefix": f"{bounded_context}.%"},
        ).rowcount
    return typed
