"""Each difference Alembic finds between a store and what a chain declares, as a sentence."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Constraint, Dialect, Index

CREATED = ("add_index", "add_constraint", "add_fk")
DROPPED = ("remove_index", "remove_constraint", "remove_fk")


def _named(item: Index | Constraint) -> str:
    """How an index or a constraint is named to a human: by its name, or by the columns it covers
    when it has none.

        "constraint ck_invoice_state of invoice"      "the constraint of invoice over partner_id"
    """
    kind = "index" if isinstance(item, Index) else "constraint"
    table: Any = item.table
    if item.name is not None:
        return f"{kind} {item.name} of {table.name}"
    columns: Any = getattr(item, "columns", ())
    return f"the {kind} of {table.name} over {', '.join(column.name for column in columns)}"


def _default(default: Any) -> str:
    """A default the store fills, as it is written: `'0'`, `now()`, or `none`."""
    return str(getattr(default, "arg", default)) if default is not None else "none"


def _column_difference(difference: tuple[Any, ...], dialect: Dialect) -> str:
    """One changed property of a column that is on both sides."""
    kind, _, table, column, _, stored, declared = difference
    name = f"{table}.{column}"
    if kind == "modify_type":
        return (
            f"the type of {name} is {stored.compile(dialect=dialect)} in the store and is "
            f"declared {declared.compile(dialect=dialect)}"
        )
    if kind == "modify_nullable" and stored:
        return f"{name} accepts NULL in the store and is declared NOT NULL"
    if kind == "modify_nullable":
        return f"{name} is NOT NULL in the store and is declared to accept NULL"
    if kind == "modify_default":
        return (
            f"the default of {name} is {_default(stored)} in the store and is declared "
            f"{_default(declared)}"
        )
    return f"the comment of {name} is {stored!r} in the store and is declared {declared!r}"


def _table_difference(difference: tuple[Any, ...]) -> str:
    """Something a store lacks, or has in excess."""
    kind = difference[0]
    if kind == "add_table":
        return f"table {difference[1].name} is declared but no step creates it"
    if kind == "remove_table":
        return f"table {difference[1].name} is in the store but not declared"
    if kind == "add_column":
        return f"column {difference[2]}.{difference[3].name} is declared but no step adds it"
    if kind == "remove_column":
        return f"column {difference[2]}.{difference[3].name} is in the store but not declared"
    if kind in CREATED:
        return f"{_named(difference[1])} is declared but no step creates it"
    if kind in DROPPED:
        return f"{_named(difference[1])} is in the store but not declared"
    return f"the comment of {difference[1].name} is not the one declared"


def sentences(differences: Sequence[Any], dialect: Dialect) -> list[str]:
    """What `compare_metadata` answers, one sentence per difference: Alembic lists the changed
    properties of one column together, and everything else on its own.

    An index or a constraint dropped and created again under one name is one difference.

        [("remove_constraint", ck_invoice_state), ("add_constraint", ck_invoice_state)]
            ->  ["constraint ck_invoice_state of invoice is not the one declared"]
    """
    whole = [one for one in differences if not isinstance(one, list)]
    created = {_named(one[1]) for one in whole if one[0] in CREATED}
    replaced = {_named(one[1]) for one in whole if one[0] in DROPPED} & created
    found: list[str] = []
    for one in differences:
        if isinstance(one, list):
            found += [_column_difference(each, dialect) for each in one]
        elif one[0] in DROPPED and _named(one[1]) in replaced:
            found.append(f"{_named(one[1])} is not the one declared")
        elif one[0] not in CREATED or _named(one[1]) not in replaced:
            found.append(_table_difference(one))
    return found
