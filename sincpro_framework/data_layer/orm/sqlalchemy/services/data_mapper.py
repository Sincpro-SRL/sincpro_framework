"""The Data Mapper: where an aggregate lives is declared once, here, and the aggregate never
learns it. A plain dataclass in the project's `domain/`, a table here, one call that joins them;
the Active
Record alternative, where the class knows its table, is the coupling this module exists to
avoid.

    metadata = MetaData()
    note_table = entity_table("note", metadata, Column("title", Text, nullable=False))
    map_aggregates(registry(), {Note: note_table})

Imperative mapping, so a project's `domain/` stays plain dataclasses with no import from here. Two things
this saves every project from writing again: the four `Entity` columns per table, and the
guard against mapping a class twice — a context can be built more than once in one process,
and `map_imperatively` raises on the second time.

**An `Entity` is mapped with its `version` as SQLAlchemy's `version_id_col`.** That is what
turns `save` into a conditional update: the UPDATE carries `WHERE version = :loaded` and a
row that moved on answers zero rows, which the engine reports as `StaleAggregate`. The ORM
already had the machinery; this is the line that switches it on.
"""

from collections.abc import Callable, Collection, Mapping
from contextvars import ContextVar
from dataclasses import MISSING, fields, is_dataclass
from typing import Any

import sqlalchemy
from sqlalchemy import Table
from sqlalchemy.orm import column_property, object_session, registry

from sincpro_framework.common.scoping import ScopedValue
from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.domain.relations import (
    ASSIGNMENTS,
    READ_WHOLE,
    REPOSITORY,
    Held,
    HeldRelations,
    TableRelation,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.mapping_registry import (
    mapping_registry,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.relation_resolver import (
    resolve_whole,
)
from sincpro_framework.ddd.entity import relations
from sincpro_framework.ddd.entity.entity import collection_fields
from sincpro_framework.ddd.entity.entity_collection import (
    EntityCollection,
    identity_name,
    identity_of,
)
from sincpro_framework.ddd.entity.entity_meta import (
    related_class,
    without_optional,
)
from sincpro_framework.ddd.entity.relation_attribute import UNREAD, relation_attribute
from sincpro_framework.ddd.entity.relations import RelationKind, key_pair
from sincpro_framework.ddd.metamodel import forget_models, model_of
from sincpro_framework.ddd.query import serialising

_DESCRIBING: ContextVar[bool] = ContextVar("sincpro_describing", default=False)


class NotAsked:
    """What a record's description shows for a relation it does not hold.

    repr(workspace)   ->  "Workspace(code='acme', ..., repositories=<not asked>)"
    """

    def __repr__(self) -> str:
        return "<not asked>"


NOT_ASKED = NotAsked()


class RelatedAttribute:
    """The attribute a declared relation becomes on the class.

        resolved for this record   →  what was resolved: a collection, a record, or None
        inside a unit of work      →  resolves now, whole, through the repository on the session
        anywhere else              →  RelationNotResolved

    A data descriptor, so it wins over the value a dataclass `__init__` stores: a record built
    in memory holds what its constructor was given, a record the mapper loaded starts unresolved.
    It is the vocabulary's `RelationAttribute`: what the domain asks it is answered without
    reading anything.
    """

    def __init__(
        self, name: str, relation: relations.Relation, default: Callable[[], Any]
    ) -> None:
        """`default` is what the field shows a serializer — the declared shape, never a
        resolution."""
        self.name = name
        self.relation = relation
        self.default = default

    def __get__(self, record: Any, owner: type | None = None) -> Any:
        """The relation's value on `record`, resolving it whole inside a unit of work.

        1. Read on the class: the descriptor itself.
        2. While an answer is being serialised: the field's default, so pydantic sees the
           declared shape and nothing is resolved.
        3. While the record describes itself: what it holds, or `<not asked>` — a log line
           never reads.
        4. Resolved on the record: that value — unless a unit of work is open and it was cut (a
           page, a filter), or its key names another record now: the Feature gets the relation as
           it stands instead.
        5. No unit of work on the record's session: `RelationNotResolved`, naming the fix.
        6. Resolved whole now through the repository on the session.
           6.1 The resolver wrote nothing — a relation declared the wrong way round:
               `RelationNotResolved` explaining the declaration.
        Final: the value just resolved.
        """
        if record is None:
            return self
        if serialising():
            # The answer writes the resolved relations itself; here pydantic sees the
            # declared shape, so it neither warns nor triggers a resolution.
            return self.default()
        relations = HeldRelations(record)
        if _DESCRIBING.get():
            return relations.value(self.name) if relations.holds(self.name) else NOT_ASKED
        session = object_session(record)
        repository = session.info.get(REPOSITORY) if session is not None else None
        if relations.holds(self.name):
            value = relations.value(self.name)
            # A value cut for a client — a page, a filter — is not what a Feature inside a unit
            # of work decides on: it gets the whole relation, whatever was left on the record.
            how = relations.held(self.name)
            left = how is Held.CUT or (how is Held.WHOLE and self.outdated(record))
            if not left or session is None or repository is None:
                return value
        if session is None or repository is None:
            raise exceptions.RelationNotResolved(
                f"{type(record).__name__}.{self.name} was not asked for; name it in the "
                "criteria's specification, or read it inside context()"
            )

        resolve_whole(repository.prepare, session, type(record), record, self.name)
        if not relations.holds(self.name):
            # The resolver ran and wrote nothing, which a correct declaration never does. The
            # usual cause is a `TableRelation` pointing the wrong way — `foreign_key` names the
            # column on *this* aggregate, so declaring it for a to-many reads as a to-one that
            # matches nothing. Left alone this surfaced as `KeyError: '_sincpro_resolved'`.
            raise exceptions.RelationNotResolved(
                f"{type(record).__name__}.{self.name} resolved to nothing. Check how it is "
                "declared: `foreign_key` names a column on this aggregate pointing at the "
                "other one, and a to-many is the foreign key on the other side — which "
                "`map_aggregates` infers on its own when the column declares it"
            )
        return relations.value(self.name)

    def outdated(self, record: Any) -> bool:
        """Whether the key of `record` names another record than the one it holds here — or than
        the one it was read with, when nobody read the relation —, answered without reading.

            sale read with customer c1; sale.customer_id = "c2"     →  True
            Sale(customer_id="c2"), built by its key alone          →  True     it holds none
            sale.customer_id, sale.customer = "c2", <customer c2>   →  False
            Sale(customer=<customer c1>), its key never given       →  False    what was assigned

        1. A list, and a record that names its owner instead, are named by no key of it.
        2. Assigned: another one than its key names, or none; with no key given beside it, what
           was assigned stands.
        3. Read with a record: another one than its key names now, `None` included.
        Final: read with none, or never read — whether its key changed since the record was read.
        """
        named_by = model_of(type(record)).foreign_keys.get(self.name)
        if named_by is None:
            return False
        here, there = named_by
        key = getattr(record, here)
        relations = HeldRelations(record)
        held = relations.value(self.name) if relations.holds(self.name) else None
        if relations.held(self.name) in ASSIGNMENTS:
            return key is not None and (held is None or getattr(held, there) != key)
        if held is not None:
            return getattr(held, there) != key
        state = sqlalchemy.inspect(record, raiseerr=False)
        if state is None or not state.has_identity:
            return False
        return state.attrs[here].history.has_changes()

    def holds_whole(self, record: Any) -> bool:
        """Whether the record holds this relation whole, answered without reading anything.

            resolved whole, or assigned over a whole reading    →  True
            cut by a specification, assigned blind, not read    →  False
            the record of a key that names another one now      →  False

        What a save asks before a derivation reads the relation: a save never triggers a read,
        and never computes a total over lines it does not hold.
        """
        relations = HeldRelations(record)
        return (
            relations.holds(self.name)
            and relations.held(self.name) in READ_WHOLE
            and not self.outdated(record)
        )

    def held_in_part(self, record: Any) -> str:
        """How the record holds part of this relation and not all of it, answered without
        reading anything: `"cut"`, `"blind"`, or `""` — held whole, or not held at all. The one
        its key no longer names (`outdated`) is told apart by whoever asks.

            resolved through a specification that filtered it   →  "cut"
            assigned with no whole reading behind it            →  "blind"
            resolved whole, assigned over one, or never read     →  ""

        What a save asks to tell a derivation it skipped apart from one it can never miss: a
        relation never read cannot have changed; one held in part may have.
        """
        relations = HeldRelations(record)
        if not relations.holds(self.name):
            return ""
        state = relations.held(self.name)
        return state.value if state is Held.CUT or state is Held.BLIND else ""

    def declared(self) -> relations.Relation:
        """The relation as it was declared beside the aggregate's mapping, or inferred from its
        tables."""
        return self.relation

    def joined_by(self, owner: type) -> tuple[str, str] | None:
        """How a new record of this relation is tied to its `owner`, when a save of the owner
        writes it: the owner's field, and the field of the new record that holds its value.

            Sale.lines       →  ("id", "sale_id")    a new line takes the sale's id
            Sale.customer    →  None                 another aggregate, not written from here

        What `apply_values` asks before building a line a form sent without its key: the form cannot
        know it, least of all for a sale that is not stored yet.
        """
        if (
            self.relation.kind is not RelationKind.FOREIGN_KEY
            or getattr(self.relation, "owned", None) is False
        ):
            return None
        annotation = model_of(owner).annotations.get(self.name)
        if annotation is None or not related_class(annotation)[1]:
            return None
        return key_pair(identity_name(owner), self.relation, True)

    def pointed_by(self, owner: type) -> tuple[str, str] | None:
        """The key of an `owner` that names the one record this relation points at: the owner's
        field, and the field of that record it is matched with.

            Sale.customer    →  ("customer_id", "id")
            Sale.invoice     →  None                 the invoice names the sale

        Asked of a relation that holds one record, by the compiler of the owner's model
        (`Model.foreign_keys`): a list is named by no key of its owner.
        """
        identity = identity_name(owner)
        here, there = key_pair(identity, self.relation, False)
        return (here, there) if here and here != identity else None

    def named_by_id(self) -> bool:
        """Whether a form names this relation's records by id: a many-to-many, whose pairs the
        root writes and whose records it never does.

            Ticket.labels    →  True     the pairs live in the table in between
            Sale.lines       →  False    the lines are parts, sent whole
            Run.dataset      →  False

        What `EntityReads.referenced` asks before `apply_values`: the ids a form sends are read as the
        records they name.
        """
        return self.relation.kind is RelationKind.MANY_TO_MANY

    def written_with(self, owner: type) -> bool:
        """Whether a save of an `owner` writes this relation — the only case its reading is worth
        a query before an assignment.

            Sale.lines       →  True     the parts it owns
            Ticket.labels    →  True     the pairs of a many-to-many
            Sale.customer    →  False    another aggregate, not written from here
        """
        return self.named_by_id() or self.joined_by(owner) is not None

    def value_held(self, record: Any) -> Any:
        """What the record holds of this relation, as it was read — the page of it when a page was
        asked — or assigned; `UNREAD` when it was neither. Never a reading, inside a unit of work
        or outside it."""
        relations = HeldRelations(record)
        return relations.value(self.name) if relations.holds(self.name) else UNREAD

    def hold(self, record: Any, value: Any) -> None:
        """`record` holds `value` as a reading brought it whole: there is nothing to save in it.

        line.product_id = "lamp"; Line.product.hold(line, <the lamp>)
            ->  line.product is the lamp, and a save computes the line's amount with it
        """
        read = (
            frozenset(identity_of(one) for one in value)
            if isinstance(value, (list, tuple, EntityCollection))
            else None
        )
        HeldRelations(record).hold(self.name, value, Held.WHOLE, read)

    def hold_as(self, record: Any, copy: Any, value: Any) -> None:
        """`copy` holds this relation the way `record` does, with `value` — the copies of what the
        record holds — in it; not at all when nobody read it on `record`.

            read whole, or assigned      ->  the same, the identities it was read with included
            a page of it                 ->  a page
            never read                   ->  never read, whatever the copy was built with
        """
        HeldRelations(copy).hold_as(self.name, HeldRelations(record), value)

    def __set__(self, record: Any, value: Any) -> None:
        """An assignment replaces the set. Context: inside a unit of work, a stored record whose
        relation was not read whole reads it first — as Rails' `collection=` does — so what it
        replaced is known, the parts it owns and the pairs of a many-to-many alike; anywhere
        else that is not possible, and the assignment is blind — on the copy of a record that
        held a page of it, too. A list given to a relation declared `EntityCollection[…]` is held
        as the whole collection it is."""
        collection = collection_fields(type(record)).get(self.name)
        if collection is not None and isinstance(value, (list, tuple)):
            value = collection.whole(value)
        state = sqlalchemy.inspect(record, raiseerr=False)
        stored = state is not None and state.has_identity
        relations = HeldRelations(record)
        before = relations.held(self.name)
        if stored and before not in READ_WHOLE and self.written_with(type(record)):
            session = object_session(record)
            repository = session.info.get(REPOSITORY) if session is not None else None
            if session is not None and repository is not None:
                resolve_whole(repository.prepare, session, type(record), record, self.name)
                before = relations.held(self.name)
        known = before in READ_WHOLE or (before is None and not stored)
        relations.hold(self.name, value, Held.ASSIGNED if known else Held.BLIND)


def _dataclass_default(declared: Any) -> Callable[[], Any] | None:
    """What a dataclass field's `__init__` would have put there, or `None` when it has no
    default."""
    if declared.default_factory is not MISSING:
        return declared.default_factory
    if declared.default is not MISSING:
        return lambda value=declared.default: value
    return None


def _default_of(aggregate: type, name: str) -> Callable[[], Any]:
    """The default of one field, or `None` when the class is not a dataclass or the field has
    none."""
    if is_dataclass(aggregate):
        for declared in fields(aggregate):
            if declared.name == name:
                return _dataclass_default(declared) or (lambda: None)
    return lambda: None


def with_transient_defaults(
    aggregate: type, columns: Collection[str]
) -> Callable[[Any, Any], None]:
    """What a loaded record is missing: the dataclass fields that are neither a column nor a
    relation, a derived or in-memory value, get the default their `__init__` would have given.

    The mapper builds a record without calling `__init__`, so without this a field like
    `drafts: list[Draft] = field(default_factory=list)` would simply not exist on the record.

        fill = with_transient_defaults(Invoice, {"id", "total", "tags"})
        fill(invoice_just_loaded, context)   ->  None
        invoice_just_loaded.drafts           ->  []      not a column: its default
        invoice_just_loaded.tags             ->  []      a NULL in a non-optional list field

    1. The class's dataclass fields — none for a class that is not a dataclass.
    2. The transient ones: not a column, with a default to make.
    3. The non-optional column fields with a default: what replaces a NULL the row holds.
    Final: the `load` hook — each transient field not on the record and not a relation gets
    its default, and each of those columns read as NULL gets its default too.
    """
    declared_fields = list(fields(aggregate)) if is_dataclass(aggregate) else []
    transient = {
        declared.name: make
        for declared in declared_fields
        if declared.name not in columns and (make := _dataclass_default(declared)) is not None
    }
    # A column the row left NULL for a field that does not say it may be absent. The mapper
    # reports the NULL faithfully, and the domain gets `None` where it declares `list[str]` —
    # the first place that touches it raises, far from the row that caused it. A field that
    # declared `| None` is left alone: there the NULL is the answer.
    nullable = {
        declared.name: make
        for declared in declared_fields
        if declared.name in columns
        and declared.type is without_optional(declared.type)
        and (make := _dataclass_default(declared)) is not None
    }

    def fill(record: Any, _context: Any) -> None:
        """The `load` hook: each transient field not on the record (and not a relation) gets
        its default; each non-optional column field the row left NULL gets its default.

            row tags=NULL, field `tags: list[str] = field(default_factory=list)`  ->  []
        """
        for name, make in transient.items():
            if name in mapping_registry.relations_of(aggregate) or name in record.__dict__:
                continue
            record.__dict__[name] = make()
        for name, make in nullable.items():
            if record.__dict__.get(name, "") is None:
                record.__dict__[name] = make()

    return fill


def computed_properties(entity: type, table: Table) -> dict[str, Any]:
    """The expression each `computed(sql=…)` field of a class is mapped as.

        in      Invoice (balance computed over total and paid), the invoice table
        out     {'balance': column_property(invoice.total - invoice.paid)}

    The function receives the table's columns, so a column it names that the table lacks is
    refused here, at boot, naming the field and the column, and not on the first query.
    """
    found: dict[str, Any] = {}
    for name, computation in model_of(entity).computed.items():
        if computation.sql is None:
            continue
        try:
            expression = computation.sql(table.c)
        except (AttributeError, KeyError) as error:
            raise exceptions.ProgrammingError(
                f"{entity.__name__}.{name} is computed over a column {table.name} does not "
                f"have: {error}"
            ) from error
        found[name] = column_property(expression)
    return found


_WITHOUT_READING: set[Callable[[Any], str]] = set()


def describe_without_reading(aggregate: type) -> None:
    """Makes the class's own `repr` describe a record without reading its relations: one it
    holds shows its value, one it does not shows `<not asked>`.

        repr(workspace)   ->  "Workspace(code='acme', ..., repositories=<not asked>)"
                              outside a unit of work, nothing raised; inside one, nothing read

    Context: a dataclass's `repr` reads every field, and a relation read outside a unit of
    work refuses while inside one it queries. A log line, a debugger or a traceback describes
    records anywhere, and must do neither.

    1. A class with no relation attribute, or whose `repr` is inherited or already wrapped:
       nothing to do.
    Final: its `repr` wrapped, the record described while `_DESCRIBING` is set.
    """
    own = vars(aggregate).get("__repr__")
    if own is None or own in _WITHOUT_READING:
        return
    if not any(
        isinstance(value, RelatedAttribute)
        for klass in aggregate.__mro__
        for value in vars(klass).values()
    ):
        return

    def described(record: Any) -> str:
        with ScopedValue(_DESCRIBING, True):
            return own(record)

    _WITHOUT_READING.add(described)
    setattr(aggregate, "__repr__", described)


def install(aggregate: type, declared: Mapping[str, relations.Relation]) -> None:
    """Registers the relations and puts the attribute that resolves them on the class. What
    was declared wins over what is inferred; a second call changes nothing.

        install(Dataset, {"runs": TableRelation.foreign_key(Run, identified_by="dataset_id")})
            ->  None; the registry holds Dataset's "runs", Dataset.runs a RelatedAttribute
        install(Dataset, {"runs": another})   ->  None; the first one stands

    1. Each relation whose name the registry does not hold for the class yet:
       1.1 registered;
       1.2 when it says its cardinality and the class does not annotate the name, the
           annotation written — `list[Related]` or `Related | None`;
       1.3 the attribute that resolves it set on the class, with the field's default.
    2. The class's `repr` describes a record without reading a relation.
    Final: when anything was added, every cached description cleared — one read before knew
    no relations.
    """
    added = False
    for name, relation in declared.items():
        if not mapping_registry.add_relation(aggregate, name, relation):
            continue
        added = True
        if relation.many is not None and name not in aggregate.__annotations__:
            aggregate.__annotations__[name] = (
                list[relation.related] if relation.many else relation.related | None
            )
        setattr(
            aggregate, name, RelatedAttribute(name, relation, _default_of(aggregate, name))
        )
    describe_without_reading(aggregate)
    if added:
        # What was read off the class before this point knew no relations.
        relation_attribute.cache_clear()
        forget_models(aggregate)
        ModelIntrospection.describe.cache_clear()


def inferred_foreign_keys(
    mapper_registry: registry, aggregate: type
) -> dict[str, TableRelation]:
    """The relations the tables already say, so nobody declares them twice.

        Work.author: Author | None   and  work.author_id  →  ForeignKey("author.id")
                                     →  TableRelation.foreign_key(Author, identified_by="author_id")
        Author.works: list[Work]     and that same foreign key, seen from the other side
                                     →  TableRelation.foreign_key(Work, identified_by="author_id")

    An annotation pointing at a mapped class whose table is tied to this one by a foreign key
    is a relation. With several foreign keys between the two tables the column named after the
    attribute, `<name>_id`, decides; with none of those, nothing is inferred and the data
    mapper has to be told.

    A foreign key to a unique column that is not the primary key names both sides, so the
    match reads the column the key references instead of the identity:

        Repo.workspace_id  →  ForeignKey("ws.workspace_id")
                           →  Ws.repositories by parent_field="workspace_id",
                              related_field="workspace_id"

    1. The table of every mapped class; nothing inferred for a class that is not mapped.
    2. Each annotation of the class that is not one of its columns, was not declared or
       inferred before — for this class or for one it extends — and points at a mapped
       class — one or a list of it.
    3. The foreign keys between the two tables: on the related table pointing here for a
       list, on this table pointing there for one.
    4. Several: only the column named `<attribute>_id` — for a list, `<this table>_id` —
       is considered; anything but exactly one infers nothing.
    5. A key to the related primary key relates by `identified_by`; a key to another unique
       column relates by `parent_field` and `related_field`.
    Final: the relations by attribute name — what `install` takes, after the declared ones.
    """
    tables = {mapper.class_: mapper.local_table for mapper in mapper_registry.mappers}
    own = tables.get(aggregate)
    if own is None:
        return {}
    inferred: dict[str, TableRelation] = {}
    known = mapping_registry.relations_of(aggregate)
    for name, annotation in model_of(aggregate).annotations.items():
        if name in own.c or name in known:
            continue
        related, many = related_class(annotation)
        if related is None or related not in tables:
            continue
        holder, points_at = (tables[related], own) if many else (own, tables[related])
        candidates = {
            column.name: fk.column
            for column in holder.c
            for fk in column.foreign_keys
            if fk.column.table is points_at
        }
        if len(candidates) > 1:
            preferred = f"{name}_id" if not many else f"{getattr(own, 'name', '')}_id"
            candidates = {
                column: relation
                for column, relation in candidates.items()
                if column == preferred
            }
        if len(candidates) != 1:
            continue
        [(holding, referenced)] = candidates.items()
        if referenced.primary_key:
            inferred[name] = TableRelation.foreign_key(related, identified_by=holding)
        elif many:
            inferred[name] = TableRelation.foreign_key(
                related, parent_field=referenced.name, related_field=holding
            )
        else:
            inferred[name] = TableRelation.foreign_key(
                related, parent_field=holding, related_field=referenced.name
            )
    return inferred


def parent_table(mapper_registry: registry, parent: type) -> Table:
    """The table `parent` is mapped to in `mapper_registry` — what an extension joins to;
    refused when `parent` is not mapped."""
    for mapper in mapper_registry.mappers:
        if mapper.class_ is parent and isinstance(mapper.local_table, Table):
            return mapper.local_table
    raise ValueError(f"{parent.__name__} is not mapped to a table")


def refuse_a_table_that_does_not_extend(
    entity: type, table: Table, parent: type, parent_table: Table
) -> None:
    """Context: an extension's row is joined to its parent's by the key, so its table must
    reference the parent's primary key; without that there is nothing to join on."""
    keys = {column for column in parent_table.primary_key.columns}
    if not any(fk.column in keys for fk in table.foreign_keys):
        wanted = ", ".join(f"{parent_table.name}.{column.name}" for column in keys)
        raise ValueError(
            f"{entity.__name__} extends {parent.__name__}, so its table {table.name} holds only "
            f"its own columns and must reference {wanted} as its primary key"
        )
