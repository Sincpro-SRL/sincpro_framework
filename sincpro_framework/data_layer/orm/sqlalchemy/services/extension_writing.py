"""Writing what extends an entity: the rows an extension holds, apart from the entity's own.

    give_rows             a stored record gets the rows of an extension it does not have
    type_as               a core that stores the type of its rows says what a record is now
    complete_consolidated a consolidated record gets the row of an extension it changed and lacks
    update_rows           values set by criteria, in whichever table holds each
    remove_rows           a removed record takes every row of its own with it
    reclassify_rows       the stored type of every row, worked out from the extension rows

`Writing` opens the unit of work and refuses what must not be written; these write inside it.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from itertools import batched
from typing import Any

import sqlalchemy
from sqlalchemy import Table, delete, insert, select, update
from sqlalchemy.orm import Session

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_before_commit import (
    CHUNK,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services import extension_typing
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.extensions import identity_of


def type_as(session: Session, extension: type, identity: Any) -> None:
    """A core whose table stores the type of its rows says the record is now `extension`."""
    stored = extension_typing.STORED_TYPE.get(
        extension_typing.ROOT_OF.get(extension, extension)
    )
    if stored is None:
        return
    session.execute(
        update(stored.table)
        .where(list(stored.table.primary_key.columns)[0] == identity)
        .values({stored.name: identity_of(extension)})
    )


def retype(connection: Any, root: type, identities: Sequence[Any]) -> None:
    """A core whose table stores the type of its rows works it out again for these records, from
    the extension rows they have now: after a consolidated record wrote several at once."""
    stored = extension_typing.STORED_TYPE.get(root)
    if stored is None:
        return
    key = list(stored.table.primary_key.columns)[0]
    for chunk in batched(identities, CHUNK):
        connection.execute(
            update(stored.table)
            .where(key.in_(chunk))
            .values({stored.name: extension_typing.derived(root)})
        )


def defaults_of(level: type, names: tuple[str, ...]) -> dict[str, Any]:
    """The default of each of these fields of a class: what a new row of the extension starts with."""
    return {
        one.name: (
            one.default_factory()
            if one.default_factory is not dataclasses.MISSING
            else None if one.default is dataclasses.MISSING else one.default
        )
        for one in dataclasses.fields(level)
        if one.name in names
    }


def give_rows(session: Session, record: Any, extension: type) -> None:
    """Gives a stored record the rows of an extension it does not have: one per level between its
    class and `extension`, the shallowest first, each with the defaults of its fields.

        give_rows(session, move, MoveDelivery)    # the Move `get` returned, no delivery
            ->  INSERT INTO move_delivery (id, route) VALUES (move.id, NULL)
        give_rows(session, move, MoveTracking)    # MoveTracking extends MoveDelivery
            ->  a move_delivery row, then a move_tracking row; the move itself not touched

    An extension that stores its columns in the entity's own table has nothing to insert. A
    core that stores the type of its rows is told the record is `extension` now.
    """
    missing = sorted(
        (
            level
            for level in extension.__mro__
            if level in extension_typing.STORED_IN and not isinstance(record, level)
        ),
        key=lambda level: len(level.__mro__),
    )
    identity = getattr(record, ModelIntrospection.describe(type(record)).identity)
    for level in missing:
        table, key = extension_typing.STORED_IN[level]
        if key is None:
            continue
        added = next(
            one.fields for one in extensions.under(level.__mro__[1]) if one.entity is level
        )
        session.execute(
            insert(table).values({key.name: identity, **defaults_of(level, added)})
        )
    type_as(session, extension, identity)


def _insert_missing(
    session: Session, extension: type, rows: Mapping[Any, dict[str, Any]]
) -> None:
    """The rows an extension does not have yet, by their key: asked once for all, inserted
    together, and the stored type of those records worked out again."""
    table, key = extension_typing.STORED_IN[extension]
    assert key is not None  # a consolidated class reads extensions with a table of their own
    missing = dict(rows)
    for chunk in batched(rows, CHUNK):
        for present in session.scalars(select(key).where(key.in_(chunk))).all():
            missing.pop(present, None)
    if missing:
        session.execute(
            insert(table), [{key.name: one, **row} for one, row in missing.items()]
        )
        retype(session, extension_typing.ROOT_OF.get(extension, extension), list(missing))


def complete_consolidated(session: Session, records: list[Any]) -> None:
    """A stored consolidated record that changed a field of an extension it has no row of gets the
    row first, holding what the record says: the update that follows finds it.

        consolidated (move with no move_fiscal row), record.cufd = "A1"
        complete_consolidated(session, [record])
            ->  INSERT INTO move_fiscal (id, cufd) VALUES (record.id, 'A1'); type redone
        record.route changed and its move_delivery row exists   ->  nothing inserted

    1. The records of each stored consolidated class together — anything else is skipped.
    2. Per extension it spans: the ones where a field that table holds changed, and which of
       them the table has a row of, asked once for all.
    3. The others get a row under their identity, with their values of those fields.
    Final: the root's stored type of those records worked out again, when it stores one.
    """
    by_class: dict[type, list[Any]] = {}
    for record in records:
        consolidated = type(record) in extension_typing.CONSOLIDATED
        if consolidated and sqlalchemy.inspect(record).has_identity:
            by_class.setdefault(type(record), []).append(record)
    for entity, its_records in by_class.items():
        identity = ModelIntrospection.describe(entity).identity
        for _, _, names, extension in extension_typing.CONSOLIDATED[entity]:
            changed = {
                getattr(record, identity): {name: getattr(record, name) for name in names}
                for record in its_records
                if any(
                    sqlalchemy.inspect(record).attrs[name].history.has_changes()
                    for name in names
                )
            }
            _insert_missing(session, extension, changed)


def update_rows(
    session: Session, entity: type, identities: Sequence[Any], values: Mapping[str, Any]
) -> None:
    """These values on the records of a class read from several tables: one `UPDATE` per table
    that holds any of them.

        update_rows(session, MoveDelivery, ["m1", "m2"], {"route": "north", "version": …})
            ->  UPDATE move SET version = … WHERE id IN ('m1', 'm2')
                UPDATE move_delivery SET route = 'north' WHERE id IN ('m1', 'm2')

    A consolidated record with no row of the extension a value is of gets it first, with the
    defaults of its other fields.
    """
    mapper = sqlalchemy.inspect(entity)
    by_table: dict[Table, dict[str, Any]] = {}
    for name, value in values.items():
        column = mapper.get_property(name).columns[0]
        by_table.setdefault(column.table, {})[column.name] = value
    for table, _, names, extension in extension_typing.CONSOLIDATED.get(entity, ()):
        if table in by_table:
            defaults = defaults_of(extension, names)
            _insert_missing(session, extension, dict.fromkeys(identities, defaults))
    for table, its_values in by_table.items():
        key = list(table.primary_key.columns)[0]
        for chunk in batched(identities, CHUNK):
            session.execute(update(table).where(key.in_(chunk)).values(its_values))


def tables_beside(entity: type) -> list[Table]:
    """The tables where the extensions a record is not read as hold their rows of it — what
    extends its class, and its siblings —, the deepest first, because each points up the chain.

        tables_beside(Move)           ->  [move_tracking, move_delivery, move_fiscal]
        tables_beside(MoveDelivery)   ->  [move_tracking, move_fiscal]
        tables_beside(MoveAll)        ->  [move_tracking], when it consolidates the other two

    An extension that stores its columns in the entity's own table has no row apart.
    """
    read_from = {*entity.__mro__, *extension_typing.MADE_OF.get(entity, ())}
    beside = [
        extension_typing.STORED_IN[one]
        for one in extension_typing.classes_of_row(entity)
        if one in extension_typing.STORED_IN and one not in read_from
    ]
    return list(dict.fromkeys(table for table, key in beside if key is not None))


def remove_rows(session: Session, tables: Sequence[Table], identities: Sequence[Any]) -> None:
    """The rows these tables hold of the records being removed, table by table as given.

    remove_rows(session, tables_beside(Move), ["m1", "m2"])
        ->  DELETE FROM move_delivery WHERE id IN (…); DELETE FROM move_fiscal WHERE …
    """
    for table in tables:
        key = list(table.primary_key.columns)[0]
        for chunk in batched(identities, CHUNK):
            session.execute(delete(table).where(key.in_(chunk)))


def reclassify_rows(session: Session, entity: type) -> int:
    """Writes the stored type of every row of a core that stores it, from the extension rows that
    exist. Answers how many rows it set.

        reclassify_rows(session, Move)          ->  1200, every row of move
        reclassify_rows(session, MoveDelivery)  ->  1200 as well: its root's rows are written
        reclassify_rows(session, Partner)       ->  ProgrammingError, no extension_type column

    One `UPDATE` of the whole table, the type worked out per row by `derived`.
    """
    root = extension_typing.ROOT_OF.get(entity, entity)
    stored = extension_typing.STORED_TYPE.get(root)
    if stored is None:
        raise exceptions.ProgrammingError(
            f"{root.__name__} stores no type for its rows: its table has no "
            f"{extension_typing.STORED_ATTRIBUTE} column"
        )
    result = session.execute(
        update(stored.table).values({stored.name: extension_typing.derived(root)})
    )
    return result.rowcount  # type: ignore[attr-defined]
