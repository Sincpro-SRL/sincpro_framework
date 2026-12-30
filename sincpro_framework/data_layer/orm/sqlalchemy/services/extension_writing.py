"""Writing what extends an entity: the rows an extension holds, apart from the entity's own.

    unsaved_values        what was changed on a record that is to be one of its extensions
    as_extension          a stored record as one of its extensions, given the rows it lacks
    hand_over             what the record held and was never stored, on the one that takes its place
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
from sqlalchemy import Table, delete, insert, or_, select, update
from sqlalchemy.orm import Session, attributes, make_transient_to_detached

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.domain.relations import HeldRelations
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.in_place_changes import (
    changed_in_place,
    copy_values,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_before_commit import (
    CHUNK,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services import extension_typing
from sincpro_framework.data_layer.orm.sqlalchemy.services.cascade import unsaved_relations
from sincpro_framework.data_layer.orm.sqlalchemy.services.data_filtering import filters_of
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.sql_translator import (
    column_attribute,
)
from sincpro_framework.ddd.editing.form_record import blank
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity import RECORDED
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.repositories.data_filters import DataFilters


def _missing_levels(record: Any, extension: type) -> list[type]:
    """The extensions between the class of a record and `extension`, itself included, from the
    nearest to the record: what it lacks to be one.

    _missing_levels(move, MoveTracking)       ->  [MoveDelivery, MoveTracking]
    _missing_levels(delivery, MoveTracking)   ->  [MoveTracking]
    _missing_levels(delivery, MoveFiscal)     ->  [MoveFiscal]
    """
    return [
        level
        for level in reversed(extension.__mro__)
        if level in extension_typing.STORED_IN and not isinstance(record, level)
    ]


def _extensions_stored(session: Session, record: Any, extension: type) -> list[type]:
    """The extensions a record is stored as already, of its own class and those it lacks to be
    `extension`: a move read before another module, or somebody else, made it a delivery is one.

    `StaleAggregate` when its row is not there for this caller — the filters in play read the
    core as it is stored, whatever was changed on the record —, or not at the version the record
    was read at.
    """
    core = extension_typing.ROOT_OF[extension]
    identity = getattr(record, identity_name(core))
    key = column_attribute(core, identity_name(core))
    is_versioned = sqlalchemy.inspect(core).version_id_col is not None
    checked = column_attribute(core, "version") if is_versioned else key
    asked = [
        one
        for one in (type(record), *_missing_levels(record, extension))
        if one in extension_typing.PROOFS
    ]
    proofs = [extension_typing.PROOFS[one] for one in asked]
    row = session.execute(select(checked, *proofs).where(key == identity)).first()
    if row is None or (is_versioned and row[0] != record.version):
        raise exceptions.StaleAggregate(
            f"{type(record).__name__} {identity} changed since it was read (version "
            f"{getattr(record, 'version', None)}, stored {None if row is None else row[0]}); "
            "read it again before extending it"
        )
    return [one for one, is_one in zip(asked, row[1:]) if is_one]


def _refuse_left_out(session: Session, record: Any, kind: type) -> None:
    """A record the filters in play leave out as `kind` is refused as any write of it is, judged
    as it is stored."""
    key = column_attribute(kind, identity_name(kind))
    identity = getattr(record, identity_name(kind))
    if session.scalar(select(key).where(key == identity)) is None:
        filters_of(session).check_write(record, False)


def type_as(session: Session, extension: type, identity: Any) -> None:
    """A core whose table stores the type of its rows says the record is now `extension`; one that
    says it is something that extends it already does."""
    stored = extension_typing.STORED_TYPE.get(
        extension_typing.ROOT_OF.get(extension, extension)
    )
    if stored is None:
        return
    says_it = [
        qualified_name(extension),
        *(one.identity for one in extensions.under(extension)),
    ]
    session.execute(
        update(stored.table)
        .where(
            list(stored.table.primary_key.columns)[0] == identity,
            or_(stored.is_(None), stored.not_in(says_it)),
        )
        .values({stored.name: qualified_name(extension)})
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


def _insert_missing(
    session: Session, extension: type, rows: Mapping[Any, dict[str, Any]]
) -> list[Any]:
    """The rows an extension does not have yet, by their key: asked once for all and inserted
    together. Answers whose they are."""
    table, key = extension_typing.STORED_IN[extension]
    assert key is not None  # an extension with a table of its own has a key of its own
    missing = dict(rows)
    for chunk in batched(rows, CHUNK):
        for present in session.scalars(select(key).where(key.in_(chunk))).all():
            missing.pop(present, None)
    if missing:
        session.execute(
            insert(table), [{key.name: one, **row} for one, row in missing.items()]
        )
    return list(missing)


def give_rows(session: Session, record: Any, extension: type) -> None:
    """Gives a stored record what it lacks of an extension, one level at a time from the one that
    extends its class: a row with the defaults of its fields.

        give_rows(session, move, MoveDelivery)    # the Move `get` returned, no delivery
            ->  INSERT INTO move_delivery (id, route) VALUES (move.id, NULL)
        give_rows(session, move, MoveTracking)    # MoveTracking extends MoveDelivery
            ->  a move_delivery row, then a move_tracking row; the move itself not touched
        give_rows(session, move, MoveDelivery)    # one another module gave it since
            ->  nothing

    A level whose columns are in the table of what it extends writes its defaults there, on a row
    where none of them holds a value. A core that stores the type of its rows is told the record is
    `extension` now.
    """
    identity = getattr(record, identity_name(type(record)))
    for level in _missing_levels(record, extension):
        table, key = extension_typing.STORED_IN[level]
        added = next(
            one.fields for one in extensions.under(level.__mro__[1]) if one.entity is level
        )
        defaults = defaults_of(level, added)
        if key is not None:
            _insert_missing(session, level, {identity: defaults})
        elif any(value is not None for value in defaults.values()):
            its_row = list(table.primary_key.columns)[0] == identity
            empty = [table.c[name].is_(None) for name in added]
            session.execute(update(table).where(its_row, *empty).values(defaults))
    type_as(session, extension, identity)


def _unrecognised(session: Session, extension: type, identity: Any) -> Any:
    """A record as an extension its row is not recognised as yet: the columns are in the table of
    the core, none holds a value, and no column stores the type. What the row holds is put in an
    object of the extension; saved with a value in one of those columns, the row is recognised.
    """
    core = extension_typing.ROOT_OF[extension]
    key = column_attribute(core, identity_name(core))
    stored = session.scalars(select(core).where(key == identity)).one()
    session.expunge(stored)
    record = blank(extension)
    names = {one.name for one in dataclasses.fields(extension)}
    for one in sqlalchemy.inspect(type(stored)).column_attrs:
        if one.key in names:
            setattr(record, one.key, getattr(stored, one.key))
    make_transient_to_detached(record)
    copy_values(attributes.instance_state(record))
    session.add(record)
    return record


def unsaved_values(session: Session, record: Any, extension: type) -> dict[str, Any]:
    """What was changed on a record and never saved, by field — and the record let go of, for a
    session holds one object per row and another is to take its place.

        order.state = "sent"; unsaved_values(session, order, OrderDelivery)
            ->  {"state": "sent"}
        delivery.route = "north"; unsaved_values(session, delivery, OrderFiscal)
            ->  raises ProgrammingError: OrderFiscal has no such field, the change would be lost;
                a relation of its own changed and never saved, the same
    """
    session.add(record)
    changed_in_place(session, [record])
    changed = {
        one.key: one.value
        for one in sqlalchemy.inspect(record).attrs
        if one.history.has_changes()
    }
    fields = {one.name for one in dataclasses.fields(extension)}
    apart = sorted({*changed, *unsaved_relations(record)} - fields)
    if apart:
        raise exceptions.ProgrammingError(
            f"{type(record).__name__} {getattr(record, identity_name(type(record)))} was changed "
            f"and never saved ({', '.join(apart)}), and {extension.__name__} has no such field: "
            "save it first"
        )
    session.expunge(record)
    return changed


def as_extension(session: Session, record: Any, extension: type) -> Any:
    """A stored record as one of its extensions, given the rows of it that it lacks.

        as_extension(session, move, MoveDelivery)       # no delivery yet
            ->  MoveDelivery(number="F-1", route=None), a move_delivery row inserted
        as_extension(session, delivery, MoveFiscal)     # read as the class of another module
            ->  MoveFiscal(number="F-1", cufd=None); its move_delivery row as it was
        as_extension(session, move, MoveDelivery)       # saved elsewhere since it was read
            ->  raises StaleAggregate, no row inserted
        as_extension(session, move, MoveDelivery)       # a delivery a filter leaves out here
            ->  raises the filter's refusal, as saving it does

    1. Its row is there, at the version the record was read at; the extensions it is stored as
       already (`_extensions_stored`).
    2. The rows it lacks given (`give_rows`).
    3. Its row read as the extension, recognised as one or not yet (`_unrecognised`) — past the
       filters: the one given its row now answers them once it is saved.
    Final: one that was an extension already is judged as that one (`_refuse_left_out`).
    """
    identity = getattr(record, identity_name(type(record)))
    stored_as = _extensions_stored(session, record, extension)
    give_rows(session, record, extension)
    active = [one.key for one in filters_of(session).active()]
    key = column_attribute(extension, identity_name(extension))
    with DataFilters.disabled(*active):
        found = session.scalars(select(extension).where(key == identity)).first()
        if found is None:
            found = _unrecognised(session, extension, identity)
    extension_typing.refuse_another_class(extension, [found])
    if active and stored_as:
        _refuse_left_out(session, found, stored_as[-1])
    return found


def hand_over(record: Any, found: Any, unsaved: Mapping[str, Any]) -> None:
    """What a record held and was never stored, on the object that takes its place: the relations
    it had read or changed, the events it recorded and the values nobody saved."""
    HeldRelations(record).handed_to(found)
    if RECORDED in vars(record):
        vars(found)[RECORDED] = list(vars(record)[RECORDED])
    for name, value in unsaved.items():
        setattr(found, name, value)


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
            given = _insert_missing(session, extension, changed)
            retype(session, extension_typing.ROOT_OF[entity], given)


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
            given = _insert_missing(session, extension, dict.fromkeys(identities, defaults))
            retype(session, extension_typing.ROOT_OF[entity], given)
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
    read_from = {*entity.__mro__, *extensions.MADE_OF.get(entity, ())}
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
