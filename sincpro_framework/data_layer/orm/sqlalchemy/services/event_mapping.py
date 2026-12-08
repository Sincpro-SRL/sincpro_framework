"""Domain events mapped as entities: a bounded context's base event class to its one table, and
every subclass of it to the same table — SQLAlchemy's single-table inheritance, the wire name as
the discriminator.

    events = event_table("billing_events", metadata)
    map_events(mapper, BillingDomainEvent, events)

    repository.save([DayClosed(), InvoicePaid(invoice_id="F-1", amount=10)])
    repository.search(InvoicePaid, criteria)       → [InvoicePaid, …]; only that class's rows
    repository.search(BillingDomainEvent, criteria) → every event of the context, each as its class

**The envelope is columns, what a class adds is `payload`.** `id`, `entity_type`, `entity_id`,
`entity_version`, `correlation_id`, `causation_id`, `label` and `created_at` are filtered like
any column; the fields a subclass declares are written into `payload` on insert and set back on
the event when it is loaded. A deliverable event's `delivered_at` and `delivery` are columns too,
beside the fact, and never sent.

**Identified and ordered by its id** — a UUID v7, so ordering by it is ordering by time —
`get(InvoicePaid, event_id)` works like any entity.

**A subclass is mapped the first time it is used** — declared after `map_events`, imported late
— so a project maps its base once and never lists its events.
"""

import dataclasses
import json
from typing import Any, cast

import sqlalchemy
from sqlalchemy import Table, and_
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.orm import registry

from sincpro_framework.data_layer import exceptions
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.entity.utils.annotations import own_annotations
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.events.domain_event import NAME
from sincpro_framework.ddd.events.mixins.deliverable import DELIVERY_FIELDS
from sincpro_framework.sincpro_logger import logger

ENVELOPE = frozenset(one.name for one in dataclasses.fields(DomainEvent))
"""What every event carries; what a subclass declares on top is its payload."""

UNUSED = frozenset(one.name for one in dataclasses.fields(Entity)) - frozenset(
    own_annotations(DomainEvent)
)
"""What an event inherits from `Entity` and never uses — `updated_at`, `version`: an event is
written once. Neither a column nor its payload."""

COLUMNS_OF_DELIVERY = DELIVERY_FIELDS
"""A deliverable event's delivery fields are columns of their own, never its payload."""

bases: dict[type, tuple[registry, Table]] = {}
"""Each mapped base event class, with the registry and table its subclasses go to."""

_named: dict[Table, dict[str, type]] = {}
"""Per event table, which class each stored `name` is read as — the name is the event's identity,
so one name is one class."""

UNKNOWN_EVENT = "unknown_event"
"""How a read reports rows it left out because no class of this process is named like them."""


def _is_mapped(cls: type) -> bool:
    """Whether SQLAlchemy already maps `cls` — inspected, since a class mapped elsewhere
    carries no attribute of ours to look for."""
    try:
        sqlalchemy.inspect(cls)
    except NoInspectionAvailable:
        return False
    return True


def packed(mapper: Any, _connection: Any, target: Any) -> None:
    """Before an event is inserted: what has no column of its own goes to `payload` — what its
    class adds, and a field of the envelope the table was made before (`actor`, say): a table
    made by an older release goes on storing every event whole, and gains the column when its
    migration adds it. Its `name` and a deliverable one's delivery are never part of the
    payload."""
    columns = set(mapper.columns.keys())
    written = json.loads(target.as_json())
    target.payload_of_class = {
        key: value
        for key, value in written.items()
        if key not in columns
        and key not in UNUSED
        and key not in COLUMNS_OF_DELIVERY
        and key != NAME
    }


def unpacked(target: Any, _context: Any) -> None:
    """After an event is loaded: the fields its class adds, from `payload`, typed as the class
    declares them — the mapper builds the event without calling `__init__`.

        row: name "InvoicePaid", payload {"invoice_id": "F-1", "amount": "10.50"}
        unpacked(event, context)   ->  None; event.invoice_id == "F-1",
                                       event.amount == Decimal("10.50") as the class declares

    The envelope the row already set is preserved; the fields missing from the event, and those
    the row holds empty, are taken from the event rebuilt out of envelope and payload. An empty
    column is one a migration added to rows already stored: such a row carried the field in its
    payload while the table had no column for it, or was written before the field existed and
    reads its default.

        row: entity_display NULL, payload {"entity_display": "mug"}   ->  event.entity_display == "mug"
        row: entity_display NULL, payload {}                          ->  event.entity_display == ""
    """
    known = target.__dict__
    whole = {name: known[name] for name in ENVELOPE if known.get(name) is not None}
    whole.update(known.get("payload_of_class") or {})
    rebuilt = cast(Any, type(target)).from_json(whole)
    for one in dataclasses.fields(type(target)):
        if known.get(one.name) is None:
            known[one.name] = getattr(rebuilt, one.name)


def claim(table: Table, cls: type) -> None:
    """`cls` is what `cls.name` reads as in `table` — refused when another class holds the name.

        in      Posted (name "Posted") then Reposted (name "Posted"), one table
        out     ProgrammingError naming both

    Two classes under one name would make the second the reading of every row the first wrote:
    its fields lost, the wrong class answered, and nothing said.
    """
    held = _named.setdefault(table, {})
    other = held.get(cls.name)  # type: ignore[attr-defined]
    if other is not None and other is not cls:
        raise exceptions.ProgrammingError(
            f"{other.__name__} and {cls.__name__} are both named '{cls.name}' in the event "  # type: ignore[attr-defined]
            f"table {table.name}: a name is the event's identity, so each class needs its own "
            f'— name = "<context>.<aggregate>.<event>"'
        )
    held[cls.name] = cls  # type: ignore[attr-defined]


def needs_columns(table: Table, cls: type) -> None:
    """Refuses `cls` when a field it stores as a column of its event table
    (`field(metadata={"column": True})`) has no column in `table`.

        in      ShopComment, whose `internal` is a column; a table made without `internal`
        out     ProgrammingError naming the field and the table

    A field without its column rides in the payload, where no read filters: a filter on it is
    dropped (`unknown_field`) and the read answers as if it were not there — the whole table.
    It cannot work, so it is refused when the class is mapped, before any read. The module that
    declares the field ships its columns (`comment_columns()`).
    """
    missing = [
        one.name
        for one in dataclasses.fields(cls)
        if one.metadata.get("column") and one.name not in table.c
    ]
    if missing:
        raise exceptions.ProgrammingError(
            f"{cls.__name__} stores {', '.join(missing)} as columns of its event table and "
            f'{table.name} has none: pass them to event_table("{table.name}", metadata, '
            "*columns) — the module that declares them ships the columns"
        )


def map_new_event_classes() -> None:
    """Maps every subclass of a mapped base that is not mapped yet, parents before children.

        class RefundIssued(BillingDomainEvent): ...     declared after map_events
        map_new_event_classes()   ->  None; RefundIssued mapped to billing_events under its
                                      name, inheriting BillingDomainEvent's mapping

    Each new class claims its name in the table first — a name another class holds refuses —
    and inherits from its nearest mapped ancestor.
    """
    for base, (mapper_registry, table) in list(bases.items()):
        pending = list(base.__subclasses__())
        while pending:
            cls = pending.pop(0)
            if not _is_mapped(cls):
                claim(table, cls)
                needs_columns(table, cls)
                parent = next(one for one in cls.__mro__[1:] if _is_mapped(one))
                mapper_registry.map_imperatively(
                    cls, inherits=parent, polymorphic_identity=cls.name
                )
            pending.extend(cls.__subclasses__())


def mapped_before_built(cls: type, *_args: Any, **_kwargs: Any) -> Any:
    """An event class declared after its base was mapped is mapped before its first instance
    is built: SQLAlchemy cannot build an instance of a class it has not mapped."""
    if not _is_mapped(cls):
        map_new_event_classes()
    return object.__new__(cls)


def readable_names(model: type) -> list[str] | None:
    """The names a read of `model` can turn into events, when `model` is a mapped base whose
    table may hold rows no class of this process is named like; `None` for anything else.

        in      LedgerEvent (mapped base)      →  out  ["Posted", "t.ledger.v1.event", …]
        in      Posted, Account                →  out  None

    A subclass needs nothing: its read is already narrowed to its own names.
    """
    if model not in bases:
        return None
    map_new_event_classes()
    return sorted(_named.get(bases[model][1], {}))


def is_mapped_event(cls: type) -> bool:
    """Whether events of `cls` have a table: it is, or descends from, a mapped base."""
    return any(issubclass(cls, base) for base in bases)


UNREADABLE_SHOWN = 20
"""How many unknown names one read looks up to log; the report itself is one `Dropped`."""

_warned: set[tuple[str, str]] = set()
"""(event base, name) pairs already logged, so a periodic read does not repeat itself."""


def readable_clause(model: type, clause: Any) -> Any:
    """`clause`, narrowed to the names this process can read when `model` is a mapped event base.

        readable_clause(LedgerEvent, entity_id = 'a1')
            ->  entity_id = 'a1' AND name IN ('Posted', 't.ledger.v1.event', …)
        readable_clause(LedgerEvent, None)   ->  name IN ('Posted', 't.ledger.v1.event', …)
        readable_clause(Posted, entity_id = 'a1')   ->  entity_id = 'a1', as given

    A subclass, or anything that is not a mapped base, retains its clause: its read is narrowed
    to its own names already.
    """
    readable = readable_names(model)
    if readable is None:
        return clause
    known = cast(Any, model).wire_name.in_(readable)
    return known if clause is None else and_(clause, known)


def warn_unreadable(model: type, names: list[str]) -> None:
    """Each unknown name once per process: which event base holds rows nobody can read.

        warn_unreadable(LedgerEvent, ["t.ledger.v2.event"])
            ->  None; WARNING "LedgerEvent holds events named 't.ledger.v2.event' and no
                class of this process is named like them: …"
        warn_unreadable(LedgerEvent, ["t.ledger.v2.event"])   ->  None, nothing logged again

    Remembered by the base's class name and the event name, for the life of the process.
    """
    for name in names:
        if (model.__name__, name) in _warned:
            continue
        _warned.add((model.__name__, name))
        logger.warning(
            f"{model.__name__} holds events named '{name}' and no class of this process is "
            "named like them: they are left out of every read until that class is imported"
        )
