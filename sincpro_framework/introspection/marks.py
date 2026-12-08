"""Marks a module puts on an event in the contract.

The metamodel reads them. It does not import the module: the module declares the mark when it
is imported, and an event that extends the class gains the key.
"""

_MARKS: list[tuple[type, str]] = []


def mark_event(cls: type, key: str) -> None:
    """An event that extends `cls` publishes `key: true` in the contract."""
    _MARKS.append((cls, key))


def event_marks() -> tuple[tuple[type, str], ...]:
    """The marks declared so far."""
    return tuple(_MARKS)
