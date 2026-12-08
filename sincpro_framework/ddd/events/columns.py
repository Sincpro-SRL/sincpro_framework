"""Names of columns a module adds to a context's event table.

The envelope is `event_table`'s. A module that stores one of its own fields as a column — so a
criteria can filter it — declares the name here, and the context passes the columns when it
builds the table. The memory store reads the same names, so it agrees with SQL. The core does
not import the module to learn them.
"""

_EXTRA: set[str] = set()


def declare_event_columns(*names: str) -> None:
    """Remember `names` as columns a module's events filter by."""
    _EXTRA.update(names)


def declared_event_columns() -> frozenset[str]:
    """The names modules have declared. Empty until one of them is imported."""
    return frozenset(_EXTRA)
