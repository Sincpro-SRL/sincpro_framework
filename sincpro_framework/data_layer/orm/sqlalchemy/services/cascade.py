"""What `save` and `remove` do with the children a root holds.

    workspace.repositories = [a, b]           an assignment: these are its children now
    repository.save(workspace)                →  a and b written, workspace.code on their key
                                                 the ones the last reading saw and the root no
                                                 longer holds settled: a NOT NULL key deletes
                                                 them, a nullable one is set to NULL
    repository.remove(workspace)              →  its children taken along first — the parts of an
                                                 aggregate go with it (`owned=False` excepted)
    invoice.lines[0].amount = 5; save(invoice)   →  the line written, and the invoice's version
                                                 raised with it: a part moves its aggregate
    ticket.labels = [urgent, billing]         a many-to-many: the pairs in the table in between
    repository.save(ticket)                   →  the pairs it now holds inserted, the ones the
                                                 last reading saw and it no longer holds deleted;
                                                 a label itself is never written
    repository.remove(ticket)                 →  its pairs deleted first, the labels left alone

The framework's relations are its own descriptors, not SQLAlchemy relationships, so the cascade
is planned here, before the flush, and handed to the write path every aggregate takes — hooks,
version check, stamping. SQLAlchemy writes the rows in the order planned.

**An orphan is a child that was read and is no longer held** — never a stored row nobody read.
Assigning over a whole reading settles exactly what that reading saw; a relation that was only
read removes nothing; an assignment with no whole reading behind it saves and says so in the
log. Deleting what a filter hid, or what another transaction added after the read, is the bug
every ORM that diffs a collection has shipped once.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import batched
from typing import Any, NamedTuple, cast

import sqlalchemy
from sqlalchemy import Table, delete, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.domain.relations import (
    READ_WHOLE,
    Held,
    HeldRelations,
    Orphans,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.in_place_changes import (
    changed_in_place,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.mapping_registry import (
    mapping_registry,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_after_rollback import (
    remember,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_before_commit import (
    CHUNK,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.extension_typing import (
    HIDDEN,
    classes_of_row,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.upsert import unique_on
from sincpro_framework.ddd.entity.entity_collection import (
    EntityCollection,
    identity_name,
    identity_of,
)
from sincpro_framework.ddd.entity.relations import RelationKind, key_pair
from sincpro_framework.sincpro_logger import logger

WRITTEN = {Held.ASSIGNED: Held.WHOLE, Held.BLIND: Held.CUT}
"""What an assignment becomes once written: an instruction carried out, not one to repeat."""


@dataclass(frozen=True)
class Owned:
    """One to-many a root owns, read off its declaration: the root's field, the child's field
    that holds it, and what an orphan becomes."""

    name: str
    related: type
    here: str
    there: str
    orphans: Orphans


@dataclass(frozen=True)
class Linked:
    """One many-to-many a root writes the pairs of, read off its declaration: the root's field,
    the table in between and its two keys. The pairs are the root's; the aggregate on the other
    side has a life of its own and is never written from here (Vernon: reference it by id)."""

    name: str
    through: Table
    this_key: str
    related_key: str


@dataclass
class Plan:
    """What one `save` or `remove` writes: the children detached (their key set to NULL), the
    pairs unlinked, the levels to delete — the records first, their descendants after — the
    records to insert or update, the pairs linked, the assignments it carries out, the
    many-to-manys it writes, and the stored roots whose parts it writes."""

    detached: list[Any] = field(default_factory=list)
    unlinks: list[Any] = field(default_factory=list)
    """`DELETE`s of pairs, run before the removals: a pair points at the root it leaves with."""
    removals: list[list[Any]] = field(default_factory=list)
    writes: list[Any] = field(default_factory=list)
    links: dict[Table, list[dict[str, Any]]] = field(default_factory=dict)
    """The pairs to insert in each table, after the writes: a new root's row exists before its
    pairs. One statement a table, whatever the number of roots."""
    carried_out: list[tuple[Any, str]] = field(default_factory=list)
    linked: list[tuple[Any, str]] = field(default_factory=list)
    moved: list[Any] = field(default_factory=list)

    @property
    def removed(self) -> list[Any]:
        """Every record this plan deletes, level after level."""
        return [one for level in self.removals for one in level]

    @property
    def stored(self) -> list[Any]:
        """Every record this plan inserts or updates, the detached included."""
        return [*self.detached, *self.writes]

    def version_moves(self) -> None:
        """Marks every stored root whose parts this plan writes as changed, so its row is updated
        with the version check and its version raised — even when none of its own fields moved.

        **The version is the aggregate's, not the row's** (Vernon). Without this, two requests
        editing different lines of one invoice both commit: neither touched the invoice's row, so
        neither was checked, and an invariant over the lines — a total, a limit — breaks unseen.
        The root is marked through `updated_at`, which the write stamps anyway: SQLAlchemy cannot
        be told to raise `version_id_col` alone.

            invoice (version 3) whose line 1 changed; plan.moved == [invoice]
            plan.version_moves()   ->  None; invoice.updated_at flagged modified
            after the flush        ->  UPDATE invoice … WHERE version = 3; version 4

        A root mapped without a version check is left alone; one without `updated_at` is
        marked through its first plain column — neither key, version nor hidden.
        """
        for root in self.moved:
            mapper = sqlalchemy.inspect(root).mapper
            if mapper.version_id_col is None:
                continue
            stamp = "updated_at" if "updated_at" in mapper.attrs else _plain_column(mapper)
            if stamp is not None:
                flag_modified(root, stamp)

    def written(self) -> None:
        """Marks every assignment this plan carried out as written: the set it wrote is now
        what was read, and the next `save` does not settle it again.

            workspace.repositories = [a, b]; HeldRelations(workspace).held(...) == ASSIGNED
            plan.written()   ->  None; .held("repositories") == Held.WHOLE
                                 .read_before("repositories") == {a.id, b.id}

        A blind assignment becomes `CUT` the same way; anything else is left as it is.
        """
        for record, name in self.carried_out:
            relations = HeldRelations(record)
            how = relations.held(name)
            after = WRITTEN.get(how) if how is not None else None
            if after is not None:
                value = relations.value(name)
                relations.hold(
                    name, value, after, frozenset(identity_of(child) for child in value or ())
                )
        for record, name in self.linked:
            relations = HeldRelations(record)
            how = relations.held(name)
            value = relations.value(name)
            relations.hold(
                name,
                value,
                WRITTEN.get(how, how) if how is not None else Held.WHOLE,
                frozenset(identity_of(one) for one in value or ()),
            )


def _plain_column(mapper: Any) -> str | None:
    """A column of the root that is neither its key nor its version — what marks the row
    changed when the mapping has no `updated_at`."""
    keys = {column.key for column in mapper.primary_key}
    version = mapper.version_id_col.key
    for column in mapper.column_attrs:
        if (
            column.key not in keys
            and column.columns[0].key != version
            and column.key not in HIDDEN
        ):
            return column.key
    return None


def _refused(
    owned: Owned, root: type, children: list[Any], moment: str
) -> exceptions.ProgrammingError:
    """The error for orphans a relation with `Orphans.REFUSE` would leave — naming the
    relation and the two declarations that would allow it.

        "removing it would leave 2 Line of Invoice.lines, and the relation does not say …"
    """
    return exceptions.ProgrammingError(
        f"{moment} {len(children)} {owned.related.__name__} of {root.__name__}.{owned.name}, and "
        "the relation does not say what that does — remove them first, or declare it: "
        f"Relation.foreign_key({owned.related.__name__}, …, orphans=Orphans.DELETE) takes them "
        "along, Orphans.DETACH sets their key to NULL"
    )


def _held_by_the_root(model: type, here: str, identity: str) -> bool:
    """Context: a to-many joined on a field the root holds unique — its identity, a business key
    — is the root's; one joined on a field many roots share (a tax code, a category) reaches the
    children of other roots, and writing or removing through it would touch theirs."""
    if here == identity:
        return True
    column = sqlalchemy.inspect(model).get_property(here).columns[0]
    return unique_on(cast(Table, column.table), {column.name})


def owned_by(model: type) -> list[Owned]:
    """The to-manys this aggregate writes. Context: read on every write rather than cached,
    because a class mapped later can still add a relation to one mapped before.

        owned_by(Invoice)
            ->  [Owned("lines", Line, here="id", there="invoice_id", orphans=Orphans.DELETE)]
        owned_by(Line)   ->  []      its `invoice` is a to-one: a child never owns its parent

    1. The aggregate's fields and its relations.
    2. Each relation retained only when it is a to-many `foreign_key` that is not `owned=False`.
    3. Its two sides: the root's field and the child's field that holds it.
    4. Skipped when the root's side is not unique — a field many roots share reaches their
       children too.
    Final: each one retained with what its orphans become — `REFUSE` when it does not say.
    """
    meta = ModelIntrospection.describe(model)
    owned: list[Owned] = []
    for name, relation in mapping_registry.relations_of(model).items():
        declared = meta.fields.get(name)
        to_many = (
            declared is not None
            and declared.many
            and relation.kind is RelationKind.FOREIGN_KEY
        )
        if not to_many or getattr(relation, "owned", True) is False:
            continue
        here, there = key_pair(meta.identity, relation, many=True)
        if not _held_by_the_root(model, here, meta.identity):
            continue
        orphans = getattr(relation, "orphans", None) or Orphans.REFUSE
        owned.append(
            Owned(
                name,
                relation.related,
                here,
                there,
                orphans,
            )
        )
    return owned


def owners_of(model: type) -> list[tuple[type, str]]:
    """The aggregates whose save writes the rows of `model` as their own, each with the relation
    that holds them — what a write to those rows by another door goes around.

        owners_of(SaleLine)   ->  [(Sale, "lines")]
        owners_of(Sale)       ->  []

    Context: `update_all(SaleLine, …)` changes lines without their sale, so a total that sums
    them, or a check over them, never runs; the write asks this to name those rules. Only an
    aggregate with a foreign key relation to `model` is described: the registry holds every
    aggregate the process ever mapped, and describing them all on every write cost a reading of
    each — and failed on a class whose module was gone.
    """
    found: list[tuple[type, str]] = []
    for owner in mapping_registry.with_relations():
        candidate = any(
            relation.kind is RelationKind.FOREIGN_KEY
            and getattr(relation, "owned", True) is not False
            and isinstance(relation.related, type)
            and issubclass(model, relation.related)
            for relation in mapping_registry.relations_of(owner).values()
        )
        if candidate:
            found.extend(
                (owner, one.name) for one in owned_by(owner) if issubclass(model, one.related)
            )
    return found


def linked_by(model: type) -> list[Linked]:
    """The many-to-manys this aggregate writes the pairs of. Context: read on every write, as
    `owned_by` is.

        linked_by(Ticket)   ->  [Linked("labels", ticket_label, "ticket_id", "label_id")]
        linked_by(Label)    ->  []
    """
    linked: list[Linked] = []
    for name, relation in mapping_registry.relations_of(model).items():
        through = getattr(relation, "through", None)
        related_key = getattr(relation, "related_key", None)
        if relation.kind is RelationKind.MANY_TO_MANY and through is not None and related_key:
            linked.append(Linked(name, through, relation.identified_by, related_key))
    return linked


def unsaved_relations(session: Session) -> list[tuple[Any, str]]:
    """Each relation a save would write that no longer holds what it was read, or last written,
    with, and the record that holds it.

        order.lines = [*order.lines, lamp]        never saved
        order.customer = beatriz                  another aggregate: a save never writes it
        unsaved_relations(session)   ->  [(order, "lines")]

    Context: asked as every block ends, so what a class writes is looked up only for a relation
    that changed.
    """
    unsaved: list[tuple[Any, str]] = []
    for record in session:
        relations = HeldRelations(record)
        for name in relations.names():
            if relations.as_read(name):
                continue
            written = [*owned_by(type(record)), *linked_by(type(record))]
            if any(one.name == name for one in written):
                unsaved.append((record, name))
    return unsaved


def _read_without_flushing(session: Session, statement: Any) -> list[Any]:
    """Context: the roots' changes are not written yet and their hooks have not run; a flush
    here would write them before the rules saw them."""
    with session.no_autoflush:
        return list(session.scalars(statement))


def _by_model(records: Iterable[Any]) -> dict[type, list[Any]]:
    """The records grouped by their class, in the order first met — one read per class."""
    grouped: dict[type, list[Any]] = {}
    for one in records:
        grouped.setdefault(type(one), []).append(one)
    return grouped


def planned_removal(session: Session, records: list[Any]) -> Plan:
    """What removing these records takes with it: the levels to delete, the records first and
    their descendants after, and the children whose key is set to NULL instead.

        planned_removal(session, [invoice])          # lines: Orphans.DELETE, 2 stored
            ->  Plan(removals=[[invoice], [line_1, line_2]], detached=[])
        planned_removal(session, [workspace])        # repositories: Orphans.DETACH
            ->  Plan(removals=[[workspace]], detached=[repo_a])   repo_a.workspace_id = None
        planned_removal(session, [order])            # items: Orphans.REFUSE, 1 stored
            ->  ProgrammingError("removing it would leave 1 Item of Order.items, …")

    1. The records are the first level.
    2. Per level and per relation the level owns — as the class read, or as an extension its row
       may have beside —, one read of every stored child of the whole level, by the foreign key
       alone — a relation's scope narrows what it shows, not what depends on the root.
    3. What the relation's `orphans` says: `REFUSE` raises naming it, `DETACH` sets the
       child's key to NULL, `DELETE` makes the child part of the next level.
       3.1 Every pair of a many-to-many of the level is unlinked: the pairs go with the
           record, the aggregate on the other side stays.
    4. Final: repeat until a level owns nothing. A reference (`owned=False`) is left to its
       foreign key, which refuses the delete while children point at the root.
    """
    plan = Plan()
    seen: set[tuple[type, Any]] = set()
    level = records
    while level:
        level = [one for one in level if (type(one), identity_of(one)) not in seen]
        if not level:
            break
        seen.update((type(one), identity_of(one)) for one in level)
        plan.removals.append(level)
        below: list[Any] = []
        for model, roots in _by_model(level).items():
            pairs: dict[Linked, None] = {}
            parts: dict[Owned, type] = {}
            for entity in classes_of_row(model):  # an inherited relation is the same one
                pairs.update(dict.fromkeys(linked_by(entity)))
                for one in owned_by(entity):
                    parts.setdefault(one, entity)
            for linked in pairs:
                this_key = linked.through.c[linked.this_key]
                keys = [identity_of(root) for root in roots]
                plan.unlinks.append(delete(linked.through).where(this_key.in_(keys)))
            for owned, declared_by in parts.items():
                keys = {getattr(root, owned.here, None) for root in roots} - {None}
                if not keys:
                    continue
                key = getattr(owned.related, owned.there)
                children = _read_without_flushing(
                    session, select(owned.related).where(key.in_(keys))
                )
                if children and owned.orphans is Orphans.REFUSE:
                    raise _refused(owned, declared_by, children, "removing it would leave")
                for child in children:
                    if owned.orphans is Orphans.DETACH:
                        setattr(child, owned.there, None)
                        plan.detached.append(child)
                    else:
                        below.append(child)
        level = below
    return plan


def _changed(record: Any) -> bool:
    """Whether a child has anything to write: never stored, or changed since it was read."""
    if getattr(record, "is_new", False):
        return True
    state = sqlalchemy.inspect(record, raiseerr=False)
    return state is None or state.transient or state.pending or state.modified


def _stored_copy(record: Any) -> bool:
    """Whether a child is a copy of a stored record — `dataclasses.replace(line, qty=5)`,
    `lines.replace(…)` —: a new object, never in a session, carrying a stored identity and the
    version it was read at."""
    state = sqlalchemy.inspect(record, raiseerr=False)
    return state is not None and state.transient and not getattr(record, "is_new", True)


def _merged(session: Session, copy: Any) -> Any:
    """The stored record a copy edits, carrying the copy's values — refused as stale when the
    row moved on since the copy's version was read, or is no longer there: a merge alone would
    write over what another writer saved."""
    stored = session.get(type(copy), identity_of(copy))
    if stored is None or stored.version != copy.version:
        raise exceptions.StaleAggregate(
            f"{type(copy).__name__} {identity_of(copy)} changed since this copy of it was read "
            f"(version {copy.version}, stored "
            f"{'none' if stored is None else stored.version}); read it again before writing"
        )
    merged = session.merge(copy)
    # A merge copies the columns; the relations the copy holds — its own lines, edited the same
    # way — are carried over as the copy held them, so the save writes them too.
    held, kept = HeldRelations(copy), HeldRelations(merged)
    for name in held.names():
        how = held.held(name)
        if how is not None:
            kept.hold(name, held.value(name), how, held.read_before(name))
    return merged


def _stored_copies_merged(session: Session, relations: Any, name: str, how: Any) -> None:
    """The copies a relation holds put back as the stored records they edit, each carrying the
    copy's values — so editing a part the immutable way, a new object with the same identity,
    is an update of its row, never an insert that collides with it.

        sale.items = sale.items.replace(replace(line, qty=20))
            ->  UPDATE item SET qty=20 … WHERE id=… AND version=1   (a stale copy: StaleAggregate)

    The relation keeps what it held otherwise — its collection's count and cursor, how it was
    held.
    """
    held = relations.value(name)
    if not held:
        return
    children = list(held)
    if not any(_stored_copy(child) for child in children):
        return
    with session.no_autoflush:
        merged = [
            _merged(session, child) if _stored_copy(child) else child for child in children
        ]
    value = held.with_items(merged) if isinstance(held, EntityCollection) else merged
    relations.hold(name, value, how, relations.read_before(name))


def _refuse_what_was_removed(records: list[Any]) -> None:
    """A record about to be written after it was removed — by `remove`, or as the orphan of the
    root that held it — is refused: writing it again would not bring it back. Moving children
    between roots is one `save` of both roots."""
    for one in records:
        state = sqlalchemy.inspect(one, raiseerr=False)
        if state is not None and (state.deleted or state.was_deleted):
            raise exceptions.ProgrammingError(
                f"{type(one).__name__} {identity_of(one)} was removed, by hand or as an orphan "
                "of the root that held it, and saving it does not bring it back; to move "
                "children between roots, save both in one call — save([old_root, new_root])"
            )


def _refuse_a_reference_not_stored(plan: Plan, saved: set[int]) -> None:
    """A many-to-many that references a record never stored is refused before any statement:
    a pair points at a row, and a reference never writes the record it names — so the pair
    would point at nothing, silently on an engine that does not check its foreign keys.

        Ticket(labels=[Label(name="new")]); save(ticket)
            ->  ProgrammingError: Ticket.labels references Label 0192…, which is not stored …
        save([label, ticket])       ->  written: the label is part of this save

    Context: a form never reaches here with one — the ids it sends are read from the store
    (`EntityReads.referenced`); it is the domain building a reference by hand.
    """
    for record, name in plan.linked:
        for one in HeldRelations(record).value(name) or ():
            if getattr(one, "is_new", False) and id(one) not in saved:
                raise exceptions.ProgrammingError(
                    f"{type(record).__name__}.{name} references {type(one).__name__} "
                    f"{identity_of(one)}, which is not stored: a many-to-many links stored "
                    f"records — save the {type(one).__name__} first, or in the same call: "
                    f"save([{type(one).__name__.lower()}, {type(record).__name__.lower()}])"
                )


def _linked_already(
    session: Session, linked: Linked, pairs: Iterable[tuple[Any, Any]]
) -> set[tuple[Any, Any]]:
    """The pairs the table holds of the ones asked, one read per thousand: another writer may have
    linked them since the relation was read.

        _linked_already(session, labels, [(ticket_1, a), (ticket_1, b), (ticket_2, a)])
            ->  {(ticket_1, a)}

    Context: each read asks for every record of the thousand with every one it adds, so a pair
    nobody asked for may come too; the caller looks up its own.
    """
    this_key = linked.through.c[linked.this_key]
    related_key = linked.through.c[linked.related_key]
    found: set[tuple[Any, Any]] = set()
    for chunk in batched(pairs, CHUNK):
        statement = select(this_key, related_key).where(
            this_key.in_({key for key, _ in chunk}),
            related_key.in_({related for _, related in chunk}),
        )
        with session.no_autoflush:
            found.update((key, related) for key, related in session.execute(statement))
    return found


class _PairsOf(NamedTuple):
    """What one record of a save changes of a many-to-many: the pairs it holds that its last whole
    reading did not see, and the ones that reading saw and it no longer holds."""

    key: Any
    root: Any
    """The one it is saved from."""
    stored: bool
    """Whether it has a row: another writer may have linked its pairs too."""
    added: frozenset[Any]
    dropped: frozenset[Any]


@dataclass
class _Replaced:
    """One relation assigned over a whole reading: what each record that owns it had read, and
    the root each was saved from — what the orphans are found by."""

    owned: Owned
    read_by_key: dict[Any, set[Any]] = field(default_factory=dict)
    roots_by_key: dict[Any, list[Any]] = field(default_factory=dict)


class _SaveWalk:
    """The roots of one save and the children they write, each visited once: what goes in the
    plan, and what every relation assigned over a whole reading left behind."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.plan = Plan()
        self.visited: set[int] = set()
        self.identities: dict[type, set[Any]] = {}
        """The identities this save holds, by class: a child among them — read as its relation
        says, or as what extends it — is no orphan."""
        self.moved: dict[int, Any] = {}
        """The roots whose parts are written, detached or removed, by instance."""
        self.replaced: dict[tuple[type, str], _Replaced] = {}
        self.paired: dict[tuple[type, str], tuple[Linked, list[_PairsOf]]] = {}
        """What the records of each class change of each many-to-many."""
        self.declared: dict[type, tuple[list[Owned], list[Linked]]] = {}
        """What each class met in this save writes through."""

    def _visit_linked(
        self, record: Any, linked: Linked, relations: HeldRelations, how: Held, root: Any
    ) -> None:
        """The pairs `record` holds in one many-to-many, against the ones its last whole reading or
        write saw — settled with those of the whole save (`settle_pairs`).

            ticket read whole with labels {a, b}; ticket.labels = [b, c]   ->  c added, a dropped
            a new ticket with labels [a]                                   ->  a added
            ticket.labels assigned blind to [c]                            ->  c added; logged
            ticket read whole and saved as it was                          ->  nothing

        Only a stored record whose relation was read whole — assigned over that reading or changed
        in place — drops a pair: a cut or blind one never deletes what it did not see.
        """
        held = frozenset(identity_of(one) for one in relations.value(linked.name) or ())
        stored = not getattr(record, "is_new", False)
        settles = stored and how in READ_WHOLE
        before = relations.read_before(linked.name) if settles else frozenset()
        if held != before:
            _, changed = self.paired.setdefault((type(record), linked.name), (linked, []))
            changed.append(
                _PairsOf(identity_of(record), root, stored, held - before, before - held)
            )
        if how is Held.BLIND:
            logger.warning(
                f"{type(record).__name__}.{linked.name} was assigned with no whole reading behind "
                "it (a page, a filter, or outside context()): the pairs it holds were linked and "
                "none was unlinked — assign it inside context() to replace them"
            )
        self.plan.linked.append((record, linked.name))

    def visit(self, record: Any, root: Any) -> None:
        """One record, then its children, depth first; `root` is the one it is saved from.

        1. Each record once, remembered as its caller had it; its identity noted as held by
           this save.
        2. Written when it is a root or has changed; a changed child marks its root moved.
        Final: per relation it owns that holds a value, its children (`_visit_owned`); per
        many-to-many that holds one, its pairs (`_visit_linked`).
        """
        if id(record) in self.visited:
            return
        self.visited.add(id(record))
        remember(self.session, record)
        self.identities.setdefault(type(record), set()).add(identity_of(record))
        if record is root:
            self.plan.writes.append(record)
        elif _changed(record):
            self.plan.writes.append(record)
            self.moved[id(root)] = root
        model = type(record)
        if model not in self.declared:
            self.declared[model] = (owned_by(model), linked_by(model))
        every_owned, every_linked = self.declared[model]
        relations = HeldRelations(record)
        for owned in every_owned:
            how = relations.held(owned.name)
            if how is not None:
                self._visit_owned(record, owned, relations, how, root)
        for linked in every_linked:
            how = relations.held(linked.name)
            if how is not None:
                self._visit_linked(record, linked, relations, how, root)

    def _visit_owned(
        self, record: Any, owned: Owned, relations: HeldRelations, how: Held, root: Any
    ) -> None:
        """The children `record` holds in one relation.

        1. Each given the record's key on the field that holds it, then visited.
        2. An assignment is noted, to mark it written afterwards.
        Final: a blind one is logged, nothing settled; one over a whole reading on a stored
        record leaves what that reading saw, to find the orphans.
        """
        key = getattr(record, owned.here)
        _stored_copies_merged(self.session, relations, owned.name, how)
        for child in relations.value(owned.name) or ():
            if getattr(child, owned.there) != key:
                setattr(child, owned.there, key)
            self.visit(child, root)
        if how in WRITTEN:
            self.plan.carried_out.append((record, owned.name))
        if how is Held.BLIND:
            logger.warning(
                f"{type(record).__name__}.{owned.name} was assigned with no whole reading "
                "behind it (a page, a filter, or outside context()): its children were "
                "saved and none was removed — assign it inside context() to rebuild it"
            )
        elif how is Held.ASSIGNED and not getattr(record, "is_new", False):
            replaced = self.replaced.setdefault((type(record), owned.name), _Replaced(owned))
            read_before = relations.read_before(owned.name)
            replaced.read_by_key.setdefault(key, set()).update(read_before)
            replaced.roots_by_key.setdefault(key, []).append(root)

    def settle_pairs(self) -> None:
        """The pairs every record of the save adds and drops, put on the plan, and the root of each
        one that changes any marked moved.

            300 tickets given the label c and rid of a
                ->  one SELECT of the pairs with c, one DELETE of the ones with a, one INSERT

        1. What a stored record adds and another writer linked since is not inserted again.
        2. The records that drop the same pairs are unlinked in one statement per thousand.
        """
        for linked, changed in self.paired.values():
            this_key = linked.through.c[linked.this_key]
            related_key = linked.through.c[linked.related_key]
            already = _linked_already(
                self.session,
                linked,
                [
                    (one.key, related)
                    for one in changed
                    if one.stored
                    for related in one.added
                ],
            )
            unlinked: dict[frozenset[Any], list[Any]] = {}
            for one in changed:
                added = [new for new in sorted(one.added) if (one.key, new) not in already]
                if added:
                    self.plan.links.setdefault(linked.through, []).extend(
                        {linked.this_key: one.key, linked.related_key: new} for new in added
                    )
                if one.dropped:
                    unlinked.setdefault(one.dropped, []).append(one.key)
                if added or one.dropped:
                    self.moved[id(one.root)] = one.root
            for dropped, keys in unlinked.items():
                self.plan.unlinks.extend(
                    delete(linked.through).where(
                        this_key.in_(chunk), related_key.in_(dropped)
                    )
                    for chunk in batched(keys, CHUNK)
                )

    def _dropped(self, replaced: _Replaced) -> list[Any]:
        """The children a reading saw and no record of this save holds, in one read, still
        pointing at the root that read them: one another writer moved to a root of this same
        batch is that root's now, not an orphan."""
        owned = replaced.owned
        held: set[Any] = set()
        for entity, identities in self.identities.items():
            if issubclass(entity, owned.related):
                held |= identities
        gone_by_key = {
            key: read - held for key, read in replaced.read_by_key.items() if key is not None
        }
        gone = set().union(*gone_by_key.values())
        if not gone:
            return []
        identity = getattr(owned.related, identity_name(owned.related))
        key = getattr(owned.related, owned.there)
        statement = select(owned.related).where(identity.in_(gone), key.in_(gone_by_key))
        return [
            child
            for child in _read_without_flushing(self.session, statement)
            if identity_of(child) in gone_by_key.get(getattr(child, owned.there), ())
        ]

    def orphans(self) -> list[Any]:
        """The orphans to delete, their roots marked moved — a detached one has its key set to
        NULL and goes in the plan; refused where its relation says so."""
        deleted: list[Any] = []
        for (owner, _), replaced in self.replaced.items():
            owned = replaced.owned
            dropped = self._dropped(replaced)
            if dropped and owned.orphans is Orphans.REFUSE:
                raise _refused(owned, owner, dropped, "the assignment drops")
            for child in dropped:
                for root in replaced.roots_by_key.get(getattr(child, owned.there), ()):
                    self.moved[id(root)] = root
                if owned.orphans is Orphans.DETACH:
                    setattr(child, owned.there, None)
                    self.plan.detached.append(child)
                else:
                    deleted.append(child)
        return deleted


def _held_parts(record: Any) -> list[Any]:
    """The parts `record` holds of the relations it owns, down to the last level."""
    parts: dict[int, Any] = {}
    pending = [record]
    while pending:
        whole = pending.pop()
        relations = HeldRelations(whole)
        for owned in owned_by(type(whole)):
            held = relations.value(owned.name) if relations.holds(owned.name) else None
            for part in held or ():
                if id(part) not in parts:
                    parts[id(part)] = part
                    pending.append(part)
    return list(parts.values())


def read_again(session: Session, record: Any) -> None:
    """A record this session holds, as its row is now: somebody else wrote it since it was read.

        order read at version 3, with its lines; saved elsewhere, version 4
        read_again(session, order)   ->  None; order at version 4, its lines read when touched
        order.total = 90 before, never saved   ->  StaleAggregate: it was decided over version 3

    Context: the version is the aggregate's, so the parts it held are as old as the root was. They
    leave the session with the values they had, and its relations are asked again.
    """
    parts = _held_parts(record)
    aggregate = [record, *parts]
    changed_in_place(session, aggregate)
    if any(
        one not in session
        or session.is_modified(one)
        or any(
            HeldRelations(one).held(name) in WRITTEN for name in HeldRelations(one).names()
        )
        for one in aggregate
    ):
        raise exceptions.StaleAggregate(
            f"{type(record).__name__} changed since it was read, and was changed here too, "
            "without being saved; read it again before writing"
        )
    for part in parts:
        session.expunge(part)
    HeldRelations(record).forget()
    session.refresh(record)


def planned_save(session: Session, records: list[Any]) -> Plan:
    """Everything one `save` of these roots writes.

        invoice read whole with lines [l1, l2]; invoice.lines = [l1, l3]; l1 unchanged
        planned_save(session, [invoice])          # lines: Orphans.DELETE
            ->  Plan(writes=[invoice, l3], removals=[[l2]], moved=[invoice],
                     carried_out=[(invoice, "lines")])
        a new invoice with lines [l1]
            ->  Plan(writes=[invoice, l1], moved=[]): a new root has no version to raise

    1. Walk each root and, through every relation it writes, its children (`_SaveWalk`): the
       roots are always written, a child only when it is new or changed. A relation nobody read
       is skipped; a read one only saves what it holds; a blind assignment does the same and is
       logged.
    2. A many-to-many may reference only stored records, or records of this same save; its pairs
       are settled for the whole batch at once.
    3. The orphans of every relation a stored root assigned over a whole reading: a detached one
       has its key set to NULL; a deleted one is a removal and takes what it owns with it.
    Final: every stored root of this save whose parts are written, detached or removed — or
    whose pairs of a many-to-many are linked or unlinked — is marked moved: its version is
    raised with them (`Plan.version_moves`).
    """
    walk = _SaveWalk(session)
    for one in records:
        walk.visit(one, root=one)
    plan = walk.plan
    _refuse_what_was_removed(plan.writes)
    _refuse_a_reference_not_stored(plan, walk.visited)
    walk.settle_pairs()
    orphans = walk.orphans()
    if orphans:
        taken = planned_removal(session, orphans)
        plan.removals = taken.removals
        plan.detached.extend(taken.detached)
        plan.unlinks.extend(taken.unlinks)
    plan.moved = [root for root in walk.moved.values() if not getattr(root, "is_new", False)]
    return plan
