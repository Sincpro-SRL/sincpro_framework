"""Every write the repository makes: the aggregate whole through `save`, `remove` and `archive`,
and the doors named for what they skip — `upsert`, `update_all`, `remove_all` — which keep the
aggregate's rules where they can and refuse where they cannot (`ddd/editing/bulk_rules.py`).
"""

from collections.abc import Mapping, Sequence
from itertools import batched
from typing import Any, cast

import sqlalchemy
from sqlalchemy import CursorResult, Table, delete, insert, select, update
from sqlalchemy.orm import Mapper, Session, attributes
from sqlalchemy.schema import sort_tables

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.domain.transaction import Writes
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.engine_errors import named
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.flushing import (
    flush_only,
    only,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.in_place_changes import (
    changed_in_place,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_after_rollback import (
    remember,
    remember_each,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_before_commit import (
    CHUNK,
    read_now,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.transaction_hooks import (
    register,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services import (
    data_filtering,
    extension_typing,
    extension_writing,
    upsert,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.cascade import (
    Plan,
    owners_of,
    planned_removal,
    planned_save,
    unsaved_relations,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.event_mapping import (
    is_mapped_event,
    map_new_event_classes,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.extension_typing import (
    HIDDEN,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.workflows.repository_state import (
    RepositoryState,
)
from sincpro_framework.ddd.criteria import (
    Criteria,
    Node,
)
from sincpro_framework.ddd.editing import bulk_rules
from sincpro_framework.ddd.editing.editing import recompute_row
from sincpro_framework.ddd.entity import EventSourcedMixin, utc_now
from sincpro_framework.ddd.entity.entity_collection import (
    identity_of,
    model_and_collection,
)
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.repositories.capabilities import (
    Extends,
    Increment,
    Upserted,
    refuse_increments_of_non_numbers,
)
from sincpro_framework.ddd.repositories.repository import (
    records_of,
    refuse_never_stored,
    refuse_unarchivable,
    refuse_writing_in_preview,
)


def _named(records: list[Any]) -> str:
    """What a batch is called in an error: the aggregate when they are all one kind, and every
    kind in it when they are not. One flush writes them together and the engine does not say
    which one lost the race, so a single name would be a guess."""
    kinds = sorted({type(one).__name__ for one in records})
    if not kinds:
        return "the batch"
    if len(kinds) == 1:
        return kinds[0] if len(records) == 1 else f"one of {len(records)} {kinds[0]}"
    return f"one of {len(records)} records ({', '.join(kinds)})"


def _stored_columns(model: type) -> dict[str, str]:
    """The attributes of `model` that a row stores, each with its column's name — what a
    statement written by hand may set.

        _stored_columns(Bill)   ->  {"id": "id", "total": "total", "paid": "paid", …}

    Context: a `computed(sql=…)` field is mapped as an expression over the table
    (`column_property`), so it is a column attribute too, with no column behind it: an upsert
    that took it wrote `INSERT … (balance)` and SQLAlchemy refused an anonymous name. The ORM's
    own flush never writes it; neither may a statement of ours.
    """
    return {
        prop.key: prop.columns[0].name
        for prop in sqlalchemy.inspect(model).column_attrs
        if prop.key not in HIDDEN and isinstance(prop.columns[0], sqlalchemy.Column)
    }


def _computed_columns(model: type) -> list[str]:
    """The attributes of `model` the database works out from the others, which nothing sets: a
    `computed(sql=…)` field, a generated column.

        _computed_columns(Bill)   ->  ["balance"]
    """
    return [
        prop.key
        for prop in sqlalchemy.inspect(model).column_attrs
        if prop.key not in HIDDEN
        and (
            not isinstance(prop.columns[0], sqlalchemy.Column)
            or prop.columns[0].computed is not None
        )
    ]


def _in_hand(session: Session, model: type) -> list[Any]:
    """The records of a class a unit of work holds, remembered as they are: a statement is about
    to write their rows, and undone with the block they answer as they did."""
    records = [one for one in session if isinstance(one, model)]
    remember_each(session, records)
    return records


def _by_dependency(records: list[Any]) -> list[list[Any]]:
    """The records grouped by entity, each group before the ones whose foreign keys point at it.

        [address, zone]                    ->  [[zone], [address]]
        [entry, move delivered, move]      ->  [[move delivered, move], [entry]]

    Context: SQLAlchemy orders a flush by the relationships a mapping declares, and the
    framework's relations are its own, so without this one `save` of a zone and an address
    wrote them in class-name order — the address first, an orphan Postgres refuses. An entity is
    one group with whatever extends it: the common save is still one flush. Two that point at
    each other come in the order given.
    """
    by_entity: dict[Mapper[Any], list[Any]] = {}
    for one in records:
        by_entity.setdefault(sqlalchemy.inspect(one).mapper.base_mapper, []).append(one)
    if len(by_entity) == 1:
        return list(by_entity.values())
    tables = {
        entity: {table for level in entity.self_and_descendants for table in level.tables}
        for entity in by_entity
    }
    points_at = {
        entity: {
            constraint.referred_table
            for written in {type(one) for one in group}
            for table in sqlalchemy.inspect(written).tables
            for constraint in table.foreign_key_constraints
        }
        for entity, group in by_entity.items()
    }
    ordered: dict[Mapper[Any], list[Any]] = {}
    met: set[Mapper[Any]] = set()

    def place(entity: Mapper[Any]) -> None:
        """An entity after every one its rows point at."""
        met.add(entity)
        for other in by_entity:
            if other not in met and not tables[other].isdisjoint(points_at[entity]):
                place(other)
        ordered[entity] = by_entity[entity]

    for entity in by_entity:
        if entity not in met:
            place(entity)
    return list(ordered.values())


class Writing(RepositoryState, Extends):
    """Writes take the aggregate, whole with the children it owns, because a write that skips the
    aggregate skips its rules; the two that skip it on purpose say so in their name."""

    def _written(self, session: Session, records: list[Any]) -> None:
        """Flushes the batch and names what the engine refused (`engine_errors.py`).

        **Named for the whole batch, not for its first record.** One flush writes all of them
        and the engine does not say which one lost, so naming a guess sends somebody to read
        the wrong aggregate. The engine's own message does name the table; it is carried
        through rather than summarised away.
        """
        changed_in_place(session, records)
        with named(_named(records)):
            if self._transaction.writes is Writes.SAVED and self._bound is not None:
                # Only what this save named: a record changed beside it is not written in passing.
                with only(session, records):
                    flush_only(session, records)
            else:
                session.flush()

    def record_changes(self, record: Any) -> Any:
        """Flushes what is pending for this aggregate and hands back the fact that was written.

            with repository.context() as unit:
                invoice.post()
                event = unit.record_changes(invoice)     # settled here, and handed over

        **The same path the automatic mode takes**, asked for now rather than when the unit of
        work happens to end. Going around it with a second diff would record the change twice —
        once here and once at the flush — which is exactly what the one-event promise forbids.

        It closes one chapter: whatever moves after this call is a change of its own, with its
        own event, rather than being folded back into this one.
        """
        if self._bound is None:
            raise exceptions.ProgrammingError(
                "record_changes needs the unit of work holding this aggregate — outside "
                "context() there is nothing pending to write down, and a plain save() is "
                "what settles it"
            )
        seen = len(record.recorded_events()) if hasattr(record, "recorded_events") else 0
        self._written(self._bound, [record])
        after: tuple[Any, ...] = (
            record.recorded_events() if hasattr(record, "recorded_events") else ()
        )
        return after[-1] if len(after) > seen else None

    def _not_stored(self, session: Session, events: list[Any]) -> list[Any]:
        """The events not stored yet, each once — by id, in the order given.

        Context: an event-sourced entity hands its unsaved events on every save; one already
        in the event table (or twice in the batch) would break its primary key. The ones a
        session wrote are known; the others are looked for together.

            [e1, e2, e1] with e1 stored   ->  [e2]
        """
        map_new_event_classes()
        fresh = {
            event.id: event
            for event in reversed(events)
            if sqlalchemy.inspect(event).key is None
        }
        by_key: dict[Any, list[str]] = {}
        for identity, event in fresh.items():
            [key] = sqlalchemy.inspect(type(event)).primary_key
            by_key.setdefault(key, []).append(identity)
        with session.no_autoflush:
            for key, identities in by_key.items():
                for chunk in batched(identities, CHUNK):
                    for stored in session.scalars(select(key).where(key.in_(chunk))).all():
                        del fresh[stored]
        return [fresh.pop(event.id) for event in events if event.id in fresh]

    def _store_facts(self, session: Session, records: list[Any]) -> None:
        """What the records of this write recorded, stored in their context's event table in the
        same session — after the flush, so the events recorded while flushing (change tracking's
        `EntityUpdated`) are among them. An event whose class has no event table stays in memory.

        **Read, never taken.** The aggregate still holds its events — `pull_events()` still hands
        them to whoever wants them. An event is stored once by its id, so saving the same
        aggregate again stores only what is new.
        """
        events = [
            event
            for one in records
            if not isinstance(one, DomainEvent) and hasattr(one, "recorded_events")
            for event in one.recorded_events()
            if is_mapped_event(type(event))
        ]
        fresh = self._not_stored(session, events)
        if fresh:
            session.add_all(fresh)
            with named(_named(fresh)):
                flush_only(session, fresh)

    def _let_go_of_others(self, session: Session, records: Sequence[Any]) -> None:
        """The other objects a unit of work read of the records it is handed to write, let go of: a
        session holds one object per row, and the one handed over is the one to write.

            order read before the block, saved in one that read it too   ->  the one saved is
                                                                             written
            … which had changed the one it read, and not saved it        ->  ProgrammingError

        Context: the version still says whether somebody wrote the row since the one handed over
        was read (`StaleAggregate`). Under `Writes.CHANGED` a change of the one the unit read is
        to be written too, so neither may be let go of.
        """
        others: dict[int, Any] = {}
        for one in records:
            state = attributes.instance_state(one)
            if state.key is not None and state.session_id != session.hash_key:
                held = session.identity_map.get(state.key)
                if held is not None:
                    others[id(held)] = held
        if not others:
            return
        changed_in_place(session, others.values())
        for held in others.values():
            if (
                self._transaction.writes is Writes.CHANGED
                or session.is_modified(held)
                or unsaved_relations(held)
            ):
                raise exceptions.ProgrammingError(
                    f"this unit of work read {type(held).__name__} {identity_of(held)} and may "
                    f"still write what was changed on it: change and save that one, not another "
                    "object of the same record"
                )
        for held in others.values():
            session.expunge(held)

    def _carried_out(self, session: Session, plan: Plan) -> list[bool]:
        """Writes a plan in the one order every write needs, and answers what the before-moments
        worked out about each record.

        1. Every new record is stamped by the data filters, every record is checked against the
           scope and the filters, and the before-moments run for all of them. Another object the
           unit of work read of one of them is let go of.
        2. The detached first: a child's key is NULL before its root can go.
        3. The pairs of a many-to-many unlinked: a pair points at the root it leaves with.
        4. The removals, deepest first, and in a level what points at another before it; each
           after the rows its extensions hold: an orphan leaves before the child taking its
           unique value arrives.
        5. The rest, parents before children — a root whose parts move is updated with its
           version checked and raised.
        6. The pairs linked, once the roots they point at are rows.
        Final: the assignments carried out are marked written, and what the records recorded
        is stored.
        """
        stored, removed = plan.stored, plan.removed
        for one in stored:
            if sqlalchemy.inspect(one).key is None:
                self.database.filters.stamp(one)
        for one in [*stored, *removed]:
            self._refuse_outside(one)
        for one in removed:
            self._before_remove(one)
        newness = self._before_writes(stored)
        self._let_go_of_others(session, [*stored, *removed])
        plan.version_moves()
        for batch in _by_dependency(plan.detached):
            session.add_all(batch)
            self._written(session, batch)
        for statement in plan.unlinks:
            with session.no_autoflush, named(f"a pair of {statement.table.name}"):
                session.execute(statement)
        for level in reversed(plan.removals):
            for batch in reversed(_by_dependency(level)):
                for entity in dict.fromkeys(type(one) for one in batch):
                    extension_writing.remove_rows(
                        session,
                        extension_writing.tables_beside(entity),
                        [identity_of(one) for one in batch if type(one) is entity],
                    )
                for one in batch:
                    session.delete(one)
                self._written(session, batch)
        for batch in _by_dependency(plan.writes):
            session.add_all(batch)
            self._written(session, batch)
        for through, pairs in plan.links.items():
            with session.no_autoflush, named(f"a pair of {through.name}"):
                session.execute(insert(through), pairs)
        plan.written()
        self._store_facts(session, [*plan.stored, *plan.removed])
        return newness

    def _events_of_sourced(self, session: Session, records: list[Any]) -> list[Any]:
        """The records to write, an event-sourced entity standing for the events it recorded
        since it was rebuilt — its state has no row; its events are its state."""
        written: list[Any] = []
        for one in records:
            if isinstance(one, EventSourcedMixin):
                written.extend(self._not_stored(session, one.unsaved_events()))
            else:
                written.append(one)
        return written

    def _announced(self, plan: Plan, newness: list[bool]) -> None:
        """The after-hooks of a written plan: `after_remove` for each removed record, then
        `after_save` and `after_create` / `after_update` for each stored one."""
        for one in plan.removed:
            self._after_remove(one)
        self._after_writes(plan.stored, newness)

    def save(self, record: Any) -> None:
        """Persists one aggregate or several: an insert for what is new, an update for what was
        loaded.

            in      Note(title="x")                 never stored     →  INSERT, version 1
            in      the Note that `get` returned, changed           →  UPDATE … WHERE version = 1
            in      that same Note saved by somebody else first     →  StaleAggregate
            in      1 000 new lines, or a page      →  one flush, one INSERT

        **One or several is the same call.** Several are written as one flush, with the same
        promises paid once instead of once per record: the version check holds for every one of
        them, and a batch that fails leaves the transaction to undo as a whole. This is the door
        an import or a nightly job uses too.

        **What a batch costs, measured.** A thousand new aggregates are one `INSERT` with a
        thousand rows. A thousand *loaded* ones are a thousand `UPDATE` statements, one per row,
        and that is the price of `StaleAggregate`: the engine has to read the affected row count
        back for each one to know whether somebody moved it first, which is exactly what a
        batched statement does not report per row. Worth knowing before writing the nightly job
        — the flush is one, the round trips are not.

        The aggregate is handed over whole and already valid: its rules ran before this call,
        and nothing here can change a field the aggregate did not. `updated_at` is stamped by
        the session and `version` raised by the mapping, so the caller does neither.

        Not a merge. A record built by hand with an id that already exists is a duplicate,
        not an update — the update path is to read the record and change it.

        1. Refused in a preview, inside another write's hook, and in a read-only unit.
        2. One record or several as a list; nothing given is nothing done.
        3. In the call's session: a consolidated record first gets the extension rows it
           lacks; an event-sourced one stands for the events it recorded since it was rebuilt.
        4. The cascade planned (`planned_save`) and carried out — scope, before-hooks,
           version moves, then detached, removed and written in dependency order.
        5. A duplicate `entity_version` of an event is a writer that appended first:
           `StaleAggregate`; any other duplicate is raised as it is.
        Final: after the session closed, the after-hooks of everything removed and stored.
        """
        refuse_writing_in_preview("save")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        records = records_of(record)
        if not records:
            return
        try:
            with self._session() as session:
                extension_writing.complete_consolidated(session, records)
                plan = planned_save(session, self._events_of_sourced(session, records))
                newness = self._carried_out(session, plan)
        except exceptions.DuplicateAggregate as error:
            if "entity_version" in str(error):
                raise exceptions.StaleAggregate(
                    f"{_named(records)} changed since it was rebuilt: another writer appended "
                    "its next event first; rebuild it and try again"
                ) from error
            raise
        self._announced(plan, newness)

    def reclassify(self, entity: type) -> int:
        """Writes the type of every row of a core that stores it, worked out from the rows its
        extensions have. For a core that adopts the column once extensions already hold data, or
        after rows were written outside the framework. Answers how many rows it set.

            repository.reclassify(Move)      ->  1200, every row of move typed again
            repository.reclassify(Partner)   ->  ProgrammingError, it stores no type

        One statement in the call's session; refused in a preview, inside another write's
        hook and in a read-only unit, as any write.
        """
        refuse_writing_in_preview("reclassify")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        with self._session() as session:
            return extension_writing.reclassify_rows(session, entity)

    def remove(self, record: Any) -> None:
        """Deletes one aggregate or several, read from this database.

            in      the Note that `get` returned   →  DELETE … WHERE id = :id AND version = 1
            in      a list, or a page              →  one flush
            in      one saved by somebody since    →  StaleAggregate
            in      one never stored               →  ProgrammingError

        Takes records and not ids, so nothing is deleted that was not first loaded — and so a
        `version` check applies to a delete the way it does to an update.

        **It deletes, and only deletes.** Putting a record away without losing it is
        `archive`: a different fact, and a different method, because other records point at it
        and a name that lies about which of the two happened is worse than two names.

        1. Refused in a preview, inside another write's hook, and in a read-only unit.
        2. One record or several as a list; nothing given is nothing done, and one never stored
           is refused.
        3. In the call's session, the removal planned (`planned_removal`) — the parts each root
           owns taken along, detached or refused as its relations say — and carried out.
        Final: after the session closed, the after-hooks of everything removed and detached.
        """
        refuse_writing_in_preview("remove")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        records = records_of(record)
        if not records:
            return
        for one in records:
            if sqlalchemy.inspect(one).key is None:
                refuse_never_stored(one)
        with self._session() as session:
            for one in records:
                remember(session, one)
            plan = planned_removal(session, records)
            newness = self._carried_out(session, plan)
        self._announced(plan, newness)

    def extend[T](self, record: Any, extension: type[T]) -> T:
        """A stored record as one of its extensions, given the rows of it that it does not have:
        one per level between its class and `extension`, each with the defaults of its fields.

            move = repository.get(Move, move_id)                  no delivery yet
            delivery = repository.extend(move, MoveDelivery)      ->  MoveDelivery(…, route=None)
            delivery.route = "north"
            repository.save(delivery)

        The one it answers has the relations the record held, the events it recorded and what was
        changed on it, still to be saved; a unit of work holds it from here on in the place of the
        record. One that already has the rows is answered as the extension, with nothing written:
        how two modules that extend a record work on it in one unit of work. No hook of a write
        runs: the rows given are empty until the record is saved.

        1. Refused in a preview, inside another write's hook, in a read-only unit, outside the
           scope, for a record never stored and for a class that does not extend it.
        2. In the call's session, the record let go of and its row read as the extension, given
           the rows it lacks — `StaleAggregate` when somebody saved it since it was read.
        3. In a unit of work, let go of if a savepoint takes the rows back: the record is then
           read as it is.
        Final: what the record held and was never stored, on the one answered.
        """
        refuse_writing_in_preview("extend")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        if isinstance(record, extension):
            return record
        root = extension_typing.ROOT_OF.get(type(record))
        if extension not in extension_typing.PROOFS or (
            extension_typing.ROOT_OF[extension] is not root
        ):
            raise exceptions.ProgrammingError(
                f"{extension.__name__} is not mapped as an extension of {type(record).__name__}"
            )
        if sqlalchemy.inspect(record).key is None:
            raise exceptions.ProgrammingError(
                f"{type(record).__name__} {identity_of(record)} was never stored here, so there "
                f"is nothing to extend; save it as a {extension.__name__}"
            )
        self._refuse_outside(record)
        with self._session() as session, named(_named([record])):
            self._let_go_of_others(session, [record])
            unsaved = extension_writing.unsaved_values(session, record, extension)
            found = self._read(extension_writing.as_extension(session, record, extension))

            def let_go() -> None:
                if found in session:
                    session.expunge(found)

            if self._bound is not None:
                register(session, "after_rollback", let_go)
        extension_writing.hand_over(record, found, unsaved)
        return found

    def archive(self, record: Any) -> None:
        """Stamps when it left and leaves the row in place — one aggregate or several.

        What a business usually means by deleting: it has to stop appearing and cannot be
        lost, because invoices point at it. A search leaves it out unless its criteria asks for
        the archived; a read by its identity still answers it. Refused for an aggregate that is
        not `ArchivableMixin`, which has nowhere to write it.

            repository.archive(partner)                 ->  None; partner.archived_at = now
            repository.search(Partners)                 ->  left out
            repository.get(Partner, partner.id)         ->  partner, archived
            repository.archive(invoice_line)            ->  ProgrammingError, not archivable

        Each record's `before_archive` hook, then `archive()`, then one `save` of all of them
        — with its own hooks — and finally each `after_archive`.
        """
        refuse_writing_in_preview("archive")
        self._refuse_reentrant_write()
        records = records_of(record)
        refuse_unarchivable(records)
        for one in records:
            self._before_archive(one)
            one.archive()
        self.save(records)
        for one in records:
            self._after_archive(one)

    def _bulk_where(self, model: type, criteria: Criteria, verb: str) -> Any:
        """The WHERE a write by criteria runs under: the filter, the scope, the archived left
        out — and refused whole when any condition could not be answered, because a dropped
        condition widens a write where it only widened a read."""
        if criteria.pagination.asked:
            raise exceptions.ProgrammingError(
                f"{verb} writes every row its filter matches; a page cannot bound it — "
                "narrow the filter instead"
            )
        meta = ModelIntrospection.describe(model)
        expression, dropped = meta.accept(self._asked(model, meta, criteria))
        if dropped:
            raise exceptions.ProgrammingError(
                f"{verb} cannot answer {', '.join(one.field for one in dropped)} on "
                f"{model.__name__}; a write never runs wider than it was asked"
            )
        return self._where(model, expression)

    def _written_by_criteria(self, statement: Any, model: type, verb: str) -> int:
        """One write by criteria run in the call's session — an engine refusal named after it —, and
        how many rows it reached. The engine sets on the records in hand what it wrote on their
        rows; what the database computes from it is read again, and so is a value it wrote over a
        change never saved."""
        with self._session() as session, named(f"{verb} over {model.__name__}"):
            in_hand = _in_hand(session, model)
            reached = cast(CursorResult[Any], session.execute(statement))
            read_now(session, in_hand, _computed_columns(model))
            return reached.rowcount

    def _reached(self, session: Session, model: type, clause: Any) -> list[Any]:
        """The identities of the records a write by criteria reaches, for one whose rows are in
        several tables: once the first is written, the same filter would answer something else.
        The row of each one's root is held until the block ends, where the engine locks rows.
        """
        mapper = sqlalchemy.inspect(model)
        statement = select(getattr(model, ModelIntrospection.describe(model).identity))
        writable = data_filtering.clause_for(self.database.filters, model, writing=True)
        for one in (clause, writable):
            if one is not None:
                statement = statement.where(one)
        held = statement.select_from(model).with_for_update(of=mapper.primary_key[0].table)
        return list(session.scalars(held))

    def _updated_in_every_table(
        self, model: type, clause: Any, changes: Mapping[str, Any]
    ) -> int:
        """`update_all` over a class whose rows are in several tables — an extension, a
        consolidated one —: the records the filter reaches, then one `UPDATE` per table that holds
        any of the values. The ones in hand are read again."""
        with self._session() as session, named(f"update_all over {model.__name__}"):
            in_hand = _in_hand(session, model)
            identities = self._reached(session, model, clause)
            extension_writing.update_rows(session, model, identities, changes)
            changed = set(identities)
            read_now(
                session,
                [one for one in in_hand if identity_of(one) in changed],
                [*changes, *_computed_columns(model)],
            )
            return len(identities)

    def _removed_from_every_table(
        self, model: type, clause: Any, tables: Sequence[Table]
    ) -> int:
        """`remove_all` over records whose rows are in several tables: the ones the filter
        reaches, then one `DELETE` per table, in the order given. The session lets go of the ones
        in hand, so nothing reads them as if they were there."""
        with self._session() as session, named(f"remove_all over {model.__name__}"):
            in_hand = _in_hand(session, model)
            identities = self._reached(session, model, clause)
            extension_writing.remove_rows(session, tables, identities)
            removed = set(identities)
            for one in in_hand:
                if identity_of(one) in removed:
                    session.expunge(one)
            return len(identities)

    def update_all(self, target: type, criteria: Criteria, values: Mapping[str, Any]) -> int:
        """Sets these values on every row the filter matches, in one statement; the number of
        rows is the answer.

            repository.update_all(Session, Criteria(selection=expired), {"state": "closed"})

        **Past the aggregate, on purpose — never past its rules.** No hook runs, no cascade, no
        change tracking, no version check — what Django's `update()` and Rails' `update_all`
        skip too. For the values no rule reads: closing expired sessions, re-stamping a column
        after a migration. One statement holds no record, so a value a check watches, a
        computation reads, or a computed field set by hand is refused, and so is a write to the
        rows another aggregate owns when it has a rule over them — unless the call skips the
        checks (`ContextKey.SKIP_CHECKS`, logged). What it still does is what a stale copy needs
        to be refused later: `version` is raised and `updated_at` stamped. The scope it was
        narrowed to and the archived apply as in a read; a page, or a condition the aggregate
        cannot answer, is refused.

        1. Refused in a preview, inside another write's hook, and in a read-only unit.
        2. The WHERE: the filter, the scope, the archived left out — refused for a page or a
           condition that cannot be answered.
        3. Refused when a value names something that is not a column — a `computed(sql=…)`
           field included —, or one the framework sets — the identity, `created_at`,
           `version`, `updated_at`.
        4. Refused when a value reaches a rule of the entity, or of the aggregate that owns its
           rows (`bulk_rules`), unless the call skips the checks.
        5. The values — an `Increment` added to the column in the statement itself —, with
           `version` raised by one and `updated_at` stamped now when the table has them.
        Final: one `UPDATE` in the call's session — one per table for a class whose rows are in
        several (`_updated_in_every_table`) —, and the number of records it changed.
        """
        refuse_writing_in_preview("update_all")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        model, _ = model_and_collection(target)
        clause = self._bulk_where(model, criteria, "update_all")
        columns = set(_stored_columns(model))
        fixed = {
            ModelIntrospection.describe(model).identity,
            "created_at",
            "version",
            "updated_at",
        }
        wrong = sorted(name for name in values if name not in columns or name in fixed)
        if wrong:
            raise exceptions.ProgrammingError(
                f"update_all cannot set {', '.join(wrong)} on {model.__name__}: not a column, "
                "or one the framework sets"
            )
        refuse_increments_of_non_numbers(model, ModelIntrospection.describe(model), values)
        self.database.filters.check_values(model, values)
        bulk_rules.keep_or_skip(
            model,
            "update_all",
            (
                *bulk_rules.unjudged_by_values(model, values),
                *bulk_rules.unjudged_through(owners_of(model)),
            ),
            bulk_rules.UPDATE_REMEDY,
        )
        changes: dict[str, Any] = {
            name: getattr(model, name) + value.by if isinstance(value, Increment) else value
            for name, value in values.items()
        }
        if "version" in columns:
            changes["version"] = cast(Any, model).version + 1
        if "updated_at" in columns:
            changes["updated_at"] = utc_now()
        if len(sqlalchemy.inspect(model).tables) > 1:
            return self._updated_in_every_table(model, clause, changes)
        statement = update(model).values(changes)
        if clause is not None:
            statement = statement.where(clause)
        return self._written_by_criteria(statement, model, "update_all")

    def remove_all(self, target: type, criteria: Criteria) -> int:
        """Deletes every row the filter matches, in one statement; the number of rows is the
        answer.

            repository.remove_all(Session, Criteria(selection=expired))

        No hook, no cascade — the children a root owns are not taken with it, and a foreign key
        that still points at a row refuses the delete as a `ConstraintViolation`. For rows with
        nothing hanging from them: expired sessions, a staging table. A row removed leaves no
        record to break its own rules; the rows another aggregate owns are refused when it has
        a rule over them — a total of its lines — unless the call skips the checks. The scope
        and the archived apply as in a read; a page, or a condition that cannot be answered, is
        refused.

        A record whose rows are in several tables — one a module extends, read as the entity or
        as its extension — leaves from all of them (`_removed_from_every_table`).
        """
        refuse_writing_in_preview("remove_all")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        model, _ = model_and_collection(target)
        clause = self._bulk_where(model, criteria, "remove_all")
        bulk_rules.keep_or_skip(
            model,
            "remove_all",
            bulk_rules.unjudged_through(owners_of(model)),
            bulk_rules.REMOVE_REMEDY,
        )
        own = sort_tables(sqlalchemy.inspect(model).tables)
        tables = [*extension_writing.tables_beside(model), *reversed(own)]
        if len(tables) > 1:
            return self._removed_from_every_table(model, clause, tables)
        statement = delete(model)
        if clause is not None:
            statement = statement.where(clause)
        return self._written_by_criteria(statement, model, "remove_all")

    def _upserted_rows(self, statement: Any, model: type, overwritten: list[str]) -> int:
        """One upsert run in the call's session — an engine refusal named after it —, and how many
        rows it wrote: it answers the identity of each. It touches no record, so the ones in hand
        whose row it wrote are read again, or they would go on saying what the row held."""
        with self._session() as session, named(f"upsert of {model.__name__}"):
            in_hand = _in_hand(session, model)
            identities = set(session.scalars(statement))
            read_now(
                session,
                [one for one in in_hand if identity_of(one) in identities],
                [*overwritten, *_computed_columns(model)],
            )
            return len(identities)

    def _upserted(
        self,
        model: type,
        records: list[Any],
        on: tuple[str, ...],
        overwrite: Sequence[str] | None,
    ) -> Upserted:
        """One model's batch as one statement: refused if no upsert can write it, held inside the
        scope, one record per key, the hooks around it, and what came back counted.

        1. What cannot be upserted is refused before anything runs (`services/upsert.py`).
        2. The rules the row cannot judge — of the aggregate, and of the ones that own its rows —
           refused before anything runs, unless the call skips them (`bulk_rules`).
        3. The batch is reduced to one record per key, the last one — Postgres refuses a
           statement that touches a row twice, and SQLite would hide it.
        4. A record holding records a row never carries — lines, the pairs of a many2many — is
           refused: the upsert would drop them without a word.
        5. Each record's computations and checks over its row, as a save runs them
           (`recompute_row`), then the `before_save` hooks.
        6. A narrowed repository, and what the active data filters let write, bound the conflict
           and are never overwritten — a key another tenant holds is skipped, never taken.
        Final: the rows written back are the written; the rest of the batch was skipped.
        """
        mapper = sqlalchemy.inspect(model)
        table = cast(Table, mapper.local_table)
        dialect = self._dialect()
        names = _stored_columns(model)
        meta = ModelIntrospection.describe(model)
        identity = meta.identity
        fixed = {identity, *bulk_rules.SET_BY_FRAMEWORK}
        in_one_row = len(mapper.tables) == 1 and (
            mapper.inherits is None or model in extension_typing.STORED_IN
        )
        upsert.refuse(model, table, in_one_row, dialect, names, on, overwrite, fixed)
        scope = Node.combined(
            self._scope.expression if self._scope is not None else None,
            self.database.filters.write_expression_for(model),
        )
        scope_fields = (
            {one.field for one in scope.conditions()} if scope is not None else set()
        )
        overwritten = bulk_rules.overwritten(names, on, overwrite, identity, scope_fields)
        bulk_rules.keep_or_skip(
            model,
            "upsert",
            (
                *bulk_rules.unjudged_by_row(model, names, {*overwritten, *on}),
                *bulk_rules.unjudged_through(owners_of(model)),
            ),
            bulk_rules.UPSERT_REMEDY,
        )
        for one in records:
            self.database.filters.stamp(one)
            self._refuse_outside(one)
        latest = bulk_rules.one_per_key(records, on)
        apart = bulk_rules.kept_apart(meta)
        for one in latest:
            bulk_rules.refuse_held_apart(one, apart, "upsert")
            recompute_row(one, names)
        for one in latest:
            self._fire("before_save", one)
        bound = self._where(model, meta.accept(scope)[0]) if scope is not None else None
        now = utc_now()
        statement = upsert.statement(
            dialect,
            table,
            upsert.rows(latest, names, now),
            {names[name] for name in on},
            [names[name] for name in overwritten],
            now,
            bound,
            names[identity],
        )
        stamped = [name for name in bulk_rules.SET_BY_FRAMEWORK if name in names]
        written = self._upserted_rows(statement, model, [*overwritten, *stamped])
        for one in latest:
            self._fire("after_save", one)
        return Upserted(written=written, skipped=len(latest) - written)

    def upsert(
        self, record: Any, on: Sequence[str], update: Sequence[str] | None = None
    ) -> Upserted:
        """Inserts each record, or overwrites the stored one holding the same `on` — one
        statement per aggregate type — and answers how many were written and how many skipped.

            done = repository.upsert(lines, on=("ledger_id", "number"), update=("amount", "state"))
            done.written, done.skipped        # per distinct key: inserted or overwritten · left as is

        For the import that must be idempotent and the sync that mirrors another system: no
        read first, no race between the read and the write. **It overwrites, by definition** —
        no version check, and the records handed in are not refreshed: read them again to
        change them. `update` names the columns a conflict overwrites, every one but the key
        and the framework's own when omitted, none with `update=()`. A record is skipped when
        its conflict has nothing to overwrite, or when the stored row lies outside the scope
        this repository was narrowed to — which it never overwrites.

        **The rules of the row are kept.** Each record is computed and judged as a save would,
        over the row it writes (`recompute_row`); a rule the row cannot judge — over a field a
        conflict keeps as stored, or over records a row never carries — refuses the call before
        anything runs, unless the call skips the checks (`ContextKey.SKIP_CHECKS`, logged). A
        record holding lines is refused: the upsert would drop them.

        `before_save` and `after_save` run; `before_create`/`before_update` do not, because
        which one happened only the database knows. No cascade and no change tracking.
        Postgres and SQLite (3.35+) are spoken; another dialect is refused.
        """
        refuse_writing_in_preview("upsert")
        self._refuse_reentrant_write()
        self._refuse_read_only()
        by_model: dict[type, list[Any]] = {}
        for one in records_of(record):
            by_model.setdefault(type(one), []).append(one)
        done = [
            self._upserted(model, batch, tuple(on), update)
            for model, batch in by_model.items()
        ]
        return Upserted(
            written=sum(one.written for one in done), skipped=sum(one.skipped for one in done)
        )
