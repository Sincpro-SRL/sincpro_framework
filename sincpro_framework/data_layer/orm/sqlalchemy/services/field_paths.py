"""A grouping level that names a field of another record — `customer.country` — read in SQL.

    GroupingLevel(field="customer.country")  over Order
        FieldPath   Order → customer → Customer.country_id, which refers to a Country
        Joins       order LEFT OUTER JOIN customer AS order__customer ON … AND <what it reads>
        the key     order__customer.country_id
        its display order__customer__country.name

**A path crosses to-one relations only, and only ones the database keeps.** A to-many would put
one order in as many groups as it has lines, and every measure would be counted once per line —
an answer that looks right and is not. A relation a resolver or another bounded context answers
has no table to join. Both are refused by name, before a statement exists.

**A LEFT JOIN, never an inner one**: an order with no customer, or with a customer that has no
country, stays in the answer — in the empty group, whose value is `None`. Its rows are opened by
the same filter language as every other group (`FieldPath.selecting`), which crosses the same
relations with `EXISTS` and reads them the way the joins read them: the relation's scope
(`relation_reading`; a to-one reaches its record archived or not), the execution's data filters
on both. That is what keeps
the count of a group and the rows its criteria opens the same number.

**One join per crossing, named by the path.** Two levels of one grouping that start with
`customer` share `order__customer`, so a statement never joins a table twice for the same reason.
"""

import dataclasses
from datetime import tzinfo
from typing import Any, cast

import sqlalchemy
from sqlalchemy import ColumnElement, FromClause, Select, and_
from sqlalchemy.orm import aliased
from sqlalchemy.sql.util import ClauseAdapter

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.mapping_registry import (
    mapping_registry,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services import sql_translator
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.ddd.criteria import (
    Aggregation,
    Condition,
    Expression,
    FromField,
    GroupingLevel,
    Not,
    Operator,
    Through,
)
from sincpro_framework.ddd.entity.entity_meta import FieldType, related_class
from sincpro_framework.ddd.entity.relations import RelationKind, key_pair
from sincpro_framework.ddd.metamodel import model_of


@dataclasses.dataclass(frozen=True)
class Crossing:
    """One to-one relation a path goes through: from `owner` by `name` to `related`, where
    `owner.here` holds `related.there` — `Order.customer`: `customer_id` holds `Customer.id`.
    """

    owner: type
    name: str
    related: type
    here: str
    there: str
    reading: Expression | None
    """What the relation reads before anybody asks (`relation_reading`): a record outside it is
    not reached, as a filter crossing the relation would not reach it."""


def crossing_of(owner: type, name: str) -> Crossing | None:
    """The to-one relation `name` of `owner` as a path crosses it; `None` when `name` is not a
    relation; refused when it is one a path cannot cross.

        Order, "customer"     ->  Crossing(Order, "customer", Customer, "customer_id", "id", …)
        Order, "total"        ->  None                       a field of its own
        Order, "lines"        ->  InvalidCriteria            a to-many
        Book, "publisher"     ->  InvalidCriteria            a resolver answers it, not a table
    """
    relation = mapping_registry.relations_of(owner).get(name)
    if relation is None:
        return None
    many = related_class(model_of(owner).annotations.get(name))[1]
    if relation.many is not None:
        many = relation.many
    where = f"{owner.__name__}.{name}"
    if many or relation.kind is RelationKind.MANY_TO_MANY:
        raise exceptions.InvalidCriteria(
            f"{where} is a to-many relation: grouping across it would put a record in as many "
            "groups as it holds, and fold its measures once per related record — group the "
            "related records instead"
        )
    if relation.kind is not RelationKind.FOREIGN_KEY:
        raise exceptions.InvalidCriteria(
            f"{where} is not a relation the database keeps ({relation.kind.value}): there is no "
            "table to group by"
        )
    identity = sqlalchemy.inspect(owner).primary_key[0].key
    here, there = key_pair(identity, relation, False)
    return Crossing(
        owner=owner,
        name=name,
        related=relation.related,
        here=here,
        there=there,
        reading=sql_translator.relation_reading(relation, False),
    )


@dataclasses.dataclass(frozen=True)
class FieldPath:
    """Where a grouping level's value is read: through which relations, which field at the end,
    and the record that value refers to, when it refers to one.

        Order, "state"               ->  no crossing, field "state"
        Order, "customer"            ->  no crossing, field "customer_id", refers to Customer
        Order, "customer.country"    ->  crosses customer, field "country_id", refers to Country
        Order, "customer.name"       ->  crosses customer, field "name"
    """

    crossings: tuple[Crossing, ...]
    end: type
    """The class whose field is read: the aggregate itself, or the last record crossed to."""
    field: str
    reference: Crossing | None
    """The relation the value is the key of, when the path ends at one: what names the group."""

    @classmethod
    def of(cls, entity: type, written: str) -> "FieldPath":
        """The path a level names, every step checked against the classes it goes through.

        1. Every name but the last is a to-one relation the database keeps (`crossing_of`);
           anything else is refused, naming the step.
        2. The last name is a field of the class reached, or a to-one relation of it — then the
           field read is the key it holds, and the relation is what the value refers to.
        Final: the path; a name the class reached does not have is `InvalidCriteria`.
        """
        names = written.split(".")
        crossings: list[Crossing] = []
        owner = entity
        for name in names[:-1]:
            crossing = crossing_of(owner, name)
            if crossing is None:
                raise exceptions.InvalidCriteria(
                    f"'{written}': {owner.__name__}.{name} is not a relation to cross"
                )
            crossings.append(crossing)
            owner = crossing.related
        last = names[-1]
        reference = crossing_of(owner, last)
        field = reference.here if reference is not None else last
        ModelIntrospection.describe(owner).field(field)
        return cls(crossings=tuple(crossings), end=owner, field=field, reference=reference)

    def selecting(self, condition: Expression | None) -> Expression:
        """The filter that selects the rows whose path reaches a value answering `condition` —
        the rows of one group. `None` is the empty group: the rows whose path reaches no value.

            no crossing, country_id = 7          ->  country_id = 7
            crossing customer, country_id = 7    ->  Through(customer, country_id = 7)
            no crossing, None                    ->  customer_id = None   (is null)
            crossing customer, None              ->  Not(Through(customer, country_id is not null))

        The empty group crossing relations is «no reached record has a value» and not «the value
        is null»: the order with no customer is in it as much as the customer with no country.
        A field that may not be empty has a value on every record reached, so «reached» is said
        as the field equal to itself — the one question every type takes.
        """
        if condition is not None:
            reached = condition
        elif not self.crossings:
            return Condition(field=self.field, operator=Operator.EQ, value=None)
        elif ModelIntrospection.describe(self.end).field(self.field).nullable:
            reached = Condition(field=self.field, operator=Operator.IS_NULL, value=False)
        else:
            reached = Condition(
                field=self.field, operator=Operator.EQ, value=FromField(name=self.field)
            )
        for crossing in reversed(self.crossings):
            reached = Through(through=crossing.name, selection=reached)
        return reached if condition is not None else Not(negate=reached)


class Joins:
    """The LEFT JOINs a statement over `model` needs to read the paths of its levels, one per
    crossing, shared by the paths that start the same way.

        joins = Joins(Order, readable)
        joins.column(FieldPath.of(Order, "customer.country"))   ->  order__customer.country_id
        joins.column(FieldPath.of(Order, "customer.name"))      ->  order__customer.name
        joins.joined(select(…).select_from(Order))
            ->  … FROM order LEFT OUTER JOIN customer AS order__customer ON …     one join

    A record crossed to is joined as a plain alias of its table, not as an entity of the ORM:
    what the caller may read of it (`readable`; every row without it) goes on its `ON`,
    re-pointed at the alias. A record the caller may not read is then not joined — the row stays,
    in the empty group, and its group names no record.
    """

    def __init__(self, model: type, readable: sql_translator.Readable | None = None) -> None:
        """No join yet: a statement reads the model's table alone until a path crosses something."""
        self.model = model
        self._readable = readable
        self._adapters: dict[tuple[str, ...], ClauseAdapter] = {}
        self._joined: list[tuple[FromClause, type, ColumnElement[bool]]] = []

    def _column_of(
        self, held: ClauseAdapter | None, owner: type, field: str
    ) -> ColumnElement[Any]:
        """`field` of `owner`, read on the model's table or on the alias `held` re-points at —
        an attribute re-pointed as the column expression it reads."""
        column = sql_translator.column_attribute(owner, field)
        if held is None:
            return column
        return cast(ColumnElement[Any], held.traverse(column.expression))

    def joined(self, statement: Select[Any]) -> Select[Any]:
        """`statement`, over the model, with every join the paths read so far need, in the order
        they were reached, each one limited to what the caller may read."""
        for alias, related, on in self._joined:
            readable = self._readable(related) if self._readable is not None else None
            if readable is not None:
                on = and_(on, ClauseAdapter(alias).traverse(readable))
            statement = statement.outerjoin(alias, on)
        return statement

    def _reached(
        self, crossings: tuple[Crossing, ...], displayed: bool = False
    ) -> ClauseAdapter | None:
        """What re-points an expression at the record at the end of `crossings`, joined once per
        prefix — `None` when there is no crossing: the model's own table.

        1. For each crossing, its prefix of names is the alias's identity and its name: one
           already joined is reused.
        2. A new one is a LEFT JOIN of an alias of the related table on `owner.here =
           related.there`, on its being a row of the related class, and on what the relation reads
           — except when it is joined only to name a group (`displayed`): a key names its record
           whatever the relation would read of it.
        Final: the adapter of the alias reached.
        """
        held: ClauseAdapter | None = None
        # A model mapped over a join (a consolidated record) has no table name: its class names it.
        table = getattr(
            sqlalchemy.inspect(self.model).local_table, "name", self.model.__name__
        )
        for depth, crossing in enumerate(crossings, start=1):
            prefix = tuple(one.name for one in crossings[:depth])
            named_only = displayed and depth == len(crossings)
            key = (*prefix, "") if named_only else prefix
            if key not in self._adapters:
                # The selectable the ORM would alias the class with: a model mapped over a join
                # becomes one subquery.
                alias = sqlalchemy.inspect(
                    aliased(crossing.related, name="__".join((table, *prefix)))
                ).selectable
                adapter = ClauseAdapter(alias)
                on = self._column_of(adapter, crossing.related, crossing.there) == (
                    self._column_of(held, crossing.owner, crossing.here)
                )
                reading = [sql_translator.rows_of(crossing.related)]
                if not named_only:
                    reading.append(
                        sql_translator.where_clause(crossing.related, crossing.reading)
                    )
                for read in reading:
                    if read is not None:
                        on = and_(on, adapter.traverse(read))
                self._joined.append((alias, crossing.related, on))
                self._adapters[key] = adapter
            held = self._adapters[key]
        return held

    def column(self, path: FieldPath) -> ColumnElement[Any]:
        """The column a path reads, on the alias its crossings reach."""
        return self._column_of(self._reached(path.crossings), path.end, path.field)

    def display(self, path: FieldPath) -> ColumnElement[Any] | None:
        """The display of the record a path's value refers to — `None` when it refers to none,
        or the record has no display to show (`Meta.display`)."""
        reference = path.reference
        if reference is None:
            return None
        shown = ModelIntrospection.describe(reference.related).display
        if not shown:
            return None
        held = self._reached((*path.crossings, reference), displayed=True)
        return self._column_of(held, reference.related, shown)


@dataclasses.dataclass(frozen=True)
class GroupingColumn:
    """One grouping level as a statement reads it: the key it splits by, cut to its grain or its
    part on the caller's clock, and the display of the record that key refers to."""

    level: GroupingLevel
    path: FieldPath
    key: ColumnElement[Any]
    display: ColumnElement[Any] | None
    timezone: tzinfo
    by_value: tuple[ColumnElement[Any], ...]
    """What places the key among the others of its level: where its choice is declared, when the
    field has choices, then the key (`sql_translator.value_order`)."""
    placed_by: tuple[ColumnElement[Any], ...]
    """What the level's groups are placed by when it orders them by their own value: the display
    of the record they name, when the display can be ordered, then the key — or `by_value`."""

    @classmethod
    def of(
        cls, joins: Joins, level: GroupingLevel, dialect: str, timezone: tzinfo
    ) -> "GroupingColumn":
        """The level's path resolved, its column joined in and cut (`sql_translator.cut`)."""
        path = FieldPath.of(joins.model, level.field)
        described = ModelIntrospection.describe(path.end).field(path.field)
        described.check_level(level)
        instants = described.type is FieldType.DATETIME
        key = sql_translator.cut(joins.column(path), level, dialect, timezone, instants)
        display = joins.display(path)
        by_value = sql_translator.value_order(key, described.choices)
        placed_by = by_value
        if display is not None and path.reference is not None:
            # A translated display has no order to place by: the key places its groups.
            named = ModelIntrospection.describe(path.reference.related)
            if named.field(named.display).sortable:
                placed_by = (display, key)
        return cls(
            level=level,
            path=path,
            key=key,
            display=display,
            timezone=timezone,
            by_value=by_value,
            placed_by=placed_by,
        )

    def placed(self, descending: bool) -> list[Any]:
        """The order clauses that place this level's groups by their own value — the empty group
        last ascending and first descending, on every engine: SQLite puts `NULL` first unless
        told, PostgreSQL and the memory store do not.

            customer, ascending    ->  [customer.name ASC NULLS LAST, customer_id ASC NULLS LAST]
            due, descending        ->  [due DESC NULLS FIRST]
            state, ascending       ->  [CASE WHEN state = 'open' THEN 0 … END ASC, state ASC …]
        """
        return [
            one.desc().nulls_first() if descending else one.asc().nulls_last()
            for one in self.placed_by
        ]

    def opening(self, value: Any) -> Expression:
        """The filter that selects the rows of this level's group of `value`."""
        if value is None:
            return self.path.selecting(None)
        holds = ModelIntrospection.describe(self.path.end).field(self.path.field).type
        return self.path.selecting(
            Aggregation.opening(
                self.path.field,
                self.level,
                value,
                self.timezone,
                days=holds is FieldType.DATE,
                text=holds is FieldType.TEXT,
            )
        )
