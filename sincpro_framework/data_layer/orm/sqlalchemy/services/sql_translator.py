"""Translates a filter and an ordering into SQLAlchemy constructs.

Nothing here plans a query or builds a join — SQLAlchemy does that. Rewriting this one file is
what a different backend would cost. See `docs/core/persistence/README.md`.
"""

import json
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta, tzinfo
from functools import partial
from typing import Any

import sqlalchemy
from sqlalchemy import (
    BigInteger,
    Boolean,
    ColumnElement,
    DateTime,
    Integer,
    Numeric,
    Select,
    SmallInteger,
    String,
    Text,
    all_,
    and_,
    any_,
    bindparam,
    cast,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import QueryableAttribute, aliased
from sqlalchemy.sql.elements import UnaryExpression
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.util import ClauseAdapter
from sqlalchemy.types import NullType

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.mapping_registry import (
    mapping_registry,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services import extension_typing
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.ddd.by_tenant import DEFAULT_KEY, by_tenant_value
from sincpro_framework.ddd.criteria import (
    All,
    Any_,
    Condition,
    Criteria,
    Expression,
    FromField,
    Grain,
    GroupingLevel,
    Node,
    Not,
    Operator,
    Pagination,
    Sort,
    Through,
)
from sincpro_framework.ddd.criteria.domain.accents import (
    FOLDING_FUNCTION,
    FROM_LETTERS,
    TO_LETTERS,
)
from sincpro_framework.ddd.criteria.domain.local_time import LOCAL_TIME_FUNCTION, is_utc
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity_meta import (
    FieldType,
    Meta,
    logical_type,
    related_class,
)
from sincpro_framework.ddd.entity.mixins.archivable import archived_mask
from sincpro_framework.ddd.entity.relations import RelationKind, key_pair
from sincpro_framework.ddd.metamodel import model_of


def _as_stored_text(column: Any) -> Any:
    """The column read as the raw text on disk, past whatever type decorator wraps it.

        in      Dataset.column_names        a JSON text column
        out     CAST(dataset.column_names AS TEXT)

    Context: a `JsonText` column runs every bind parameter through `json.dumps`, which
    would turn the pattern `%"edad"%` into `"%\\"edad\\"%"` and match nothing. Casting compares
    against the JSON as stored.
    """
    return cast(column, Text)


def _is_empty_list(value: Any) -> bool:
    """Whether a filter is asking about an empty list column.

    in  []          →  out  True
    in  ["a"]       →  out  False
    in  0           →  out  False      a falsy scalar is not an empty list
    """
    return isinstance(value, list) and not value


LIKE_ESCAPE = "\\"


def _escaped(value: Any) -> str:
    """A value as `LIKE` reads it literally: its wildcards and the escape itself escaped.

    in      "50%"     →  out  "50\\%"      the text 50%, not «starts with 50»
    in      "a_b"     →  out  "a\\_b"      the text a_b, not a, any one character, b
    """
    text = str(value)
    for special in (LIKE_ESCAPE, "%", "_"):
        text = text.replace(special, LIKE_ESCAPE + special)
    return text


class _Member(FunctionElement[bool]):
    """Whether the list a column holds as JSON has a text among its members, written for the
    engine that runs it.

        in      _Member(group.member_ids, '"u7"'), a JSONB column   ->  member_ids @> '"u7"'
        in      _Member(group.member_ids, '"u7"'), SQLite           ->  instr(member_ids, '"u7"') > 0
        in      _Member(group.member_ids, '"u7"'), any other        ->  member_ids LIKE '%"u7"%'

    The text goes as JSON writes it, quotes included: "age" is not a member because "average" is.
    A GIN index serves the first form; the others read the JSON as text. SQLite has one of its
    own because its `LIKE` ignores case, and "Raw" is not the member "raw".
    """

    name = "member"
    type = Boolean()
    inherit_cache = True

    def __init__(self, column: Any, written: str) -> None:
        """The column, and the member as JSON writes it: itself, and as the pattern of a `LIKE`.
        Both are parameters, so the statement is compiled once whatever the member."""
        super().__init__(column, literal(written), literal(f"%{_escaped(written)}%"))


@compiles(_Member)
def _member_by_pattern(element: _Member, compiler: Any, **kw: Any) -> str:
    """An engine the framework knows nothing of: the JSON as text, holding the member."""
    column, _, pattern = element.clauses
    held = _as_stored_text(column).like(pattern, escape=LIKE_ESCAPE)
    return f"({compiler.process(held, **kw)})"


@compiles(_Member, "sqlite")
def _member_by_position(element: _Member, compiler: Any, **kw: Any) -> str:
    """SQLite: where the member starts in the JSON as text, each letter in its own case."""
    column, written, _ = element.clauses
    held = func.instr(_as_stored_text(column), written) > 0
    return f"({compiler.process(held, **kw)})"


@compiles(_Member, "postgresql")
def _member_contained(element: _Member, compiler: Any, **kw: Any) -> str:
    """PostgreSQL: contained in the `jsonb`. A column of another type, and an expression that does
    not say its own, are read as text."""
    column, written, _ = element.clauses
    if (
        isinstance(column.type, NullType)
        or column.type.compile(dialect=compiler.dialect) != "JSONB"
    ):
        return _member_by_pattern(element, compiler, **kw)
    held = column.bool_op("@>")(cast(written, postgresql.JSONB))
    return f"({compiler.process(held, **kw)})"


def _holds_member(column: Any, member: str) -> ColumnElement[bool]:
    """Whether the list a column holds has `member`, however its JSON was written.

    "raw"       ->  the member "raw"
    "diseño"    ->  the member "diseño" or "dise\\u00f1o": the same text, and which of the two
                    a column holds depends on who wrote it
    """
    written = dict.fromkeys((json.dumps(member, ensure_ascii=False), json.dumps(member)))
    return or_(*(_Member(column, one) for one in written))


class _Folded(FunctionElement[str]):
    """A text read without case or accents — `fold` — written for the engine that runs it. Both
    sides of a `like` are folded by the same engine, the column and the value typed.

    in      _Folded(dataset.name), PostgreSQL or DuckDB  ->  translate(lower(dataset.name), 'àá…', 'aa…')
    in      _Folded(dataset.name), SQLite                ->  sincpro_fold(dataset.name)
    in      _Folded(dataset.name), any other engine      ->  lower(dataset.name)

    SQLite has no `translate`, so it calls the function `Database` registers on each connection.
    PostgreSQL and DuckDB `translate` the letters of the accents module, written into the
    statement as constants so an index over the same expression can serve it. Any other engine
    keeps what `like` always meant — case-insensitive — and leaves the accents to its collation.
    """

    name = "folded"
    type = Text()
    inherit_cache = True


@compiles(_Folded)
def _folded_as_lower(element: _Folded, compiler: Any, **kw: Any) -> str:
    """An engine the framework does not fold for: lowercased, as `like` read before accents."""
    return f"lower({compiler.process(element.clauses, **kw)})"


@compiles(_Folded, "sqlite")
def _folded_as_function(element: _Folded, compiler: Any, **kw: Any) -> str:
    """SQLite: the function `Database` registered on the connection."""
    return f"{FOLDING_FUNCTION}({compiler.process(element.clauses, **kw)})"


@compiles(_Folded, "postgresql")
@compiles(_Folded, "duckdb")
def _folded_as_translate(element: _Folded, compiler: Any, **kw: Any) -> str:
    """PostgreSQL and DuckDB: lowercased, then each accented letter replaced by its plain one —
    an uppercase one too, which `lower()` under the `C` collation leaves as it is."""
    text = compiler.process(element.clauses, **kw)
    accented = compiler.render_literal_value(FROM_LETTERS, Text())
    plain = compiler.render_literal_value(TO_LETTERS, Text())
    return f"translate(lower({text}), {accented}, {plain})"


WHOLE_NUMBER_BITS = ((SmallInteger, 15), (BigInteger, 63), (Integer, 31))
"""How many bits, the sign aside, each type of whole number holds."""


def _wider_type(column: Any, values: Sequence[Any]) -> BigInteger | Numeric[Any] | None:
    """What the whole numbers a column is compared with travel as when one of them is larger than
    any the column holds, or `None` when its own type holds them all.

        invoice.number, an INTEGER, [7]              ->  None
        invoice.number, an INTEGER, [59171234567]    ->  BIGINT     a phone, searched as a number
        invoice.number, an INTEGER, [10**30]         ->  NUMERIC

    Context: a value travels as its column's type, and PostgreSQL refuses a statement with a
    number out of its range — SQLite, one past 64 bits, which is also as far as a whole number
    travels to a column of any other type. The number is a fair question: no record holds it, and
    every one is below it. An index still serves the BIGINT.
    """
    largest = max((abs(one) for one in values if isinstance(one, int)), default=0)
    if largest < 2**15:
        return None
    holds = (bits for kind, bits in WHOLE_NUMBER_BITS if isinstance(column.type, kind))
    if largest < 2 ** next(holds, 63):
        return None
    return BigInteger() if largest < 2**63 else Numeric()


def _compared(column: Any, values: Sequence[Any]) -> Sequence[Any]:
    """The values a column is compared with, as they travel: as its own type, or all of them as
    a wider one when a whole number does not fit it (`_wider_type`)."""
    wider = _wider_type(column, values)
    return values if wider is None else [literal(one, wider) for one in values]


MANY_MEMBERS = 2000
"""From how many values a membership test stops being written one parameter per value. PostgreSQL
accepts 65,535 parameters in a statement, and a question such as «the invoices of these deliveries»,
answered by another context, can name far more than that."""


class _ManyMembers(ColumnElement[bool]):
    """`column IN (many values)`, written for the engine that will run it.

    Where there is an array type (PostgreSQL) the values travel as ONE parameter,
    `column = ANY(:values)`: no limit on how many, and a plan that does not grow with them.
    Anywhere else it is the ordinary `IN`, which is what every engine reads.
    """

    inherit_cache = False
    type = Boolean()

    def __init__(self, column: Any, values: Sequence[Any], negated: bool) -> None:
        """The values are held as a list; which form is written is decided at compile time,
        by the dialect."""
        self.column = column
        self.values = list(values)
        self.negated = negated


@compiles(_ManyMembers)
def _members_in_a_list(element: _ManyMembers, compiler: Any, **kw: Any) -> str:
    """Every engine but PostgreSQL: the ordinary `IN` / `NOT IN`, one parameter per value."""
    values = _compared(element.column, element.values)
    chosen = element.column.not_in(values) if element.negated else element.column.in_(values)
    return compiler.process(chosen, **kw)


@compiles(_ManyMembers, "postgresql")
def _members_in_an_array(element: _ManyMembers, compiler: Any, **kw: Any) -> str:
    """PostgreSQL: the values as ONE array parameter.

    in      column, 100_000 ids          ->  column = ANY(:values)
    negated                              ->  column != ALL(:values)
    """
    kind = _wider_type(element.column, element.values) or element.column.type
    values = bindparam(None, element.values, type_=postgresql.ARRAY(kind))
    chosen = (
        element.column != all_(values) if element.negated else element.column == any_(values)
    )
    return compiler.process(chosen, **kw)


def _members(column: Any, values: Sequence[Any], negated: bool) -> ColumnElement[bool]:
    """`column IN values` (or `NOT IN`), as one parameter per value up to `MANY_MEMBERS` and as
    an array from there."""
    if len(values) < MANY_MEMBERS or any(one is None for one in values):
        listed = _compared(column, values)
        return column.not_in(listed) if negated else column.in_(listed)
    return _ManyMembers(column, values, negated)


def _comparison(column: Any, operator: Operator, value: Any) -> ColumnElement[bool]:
    """One operator as the SQL comparison it means.

    in      Dataset.row_count, Operator.GT, 1000
    out     dataset.row_count > 1000

    in      Dataset.name, Operator.LIKE, "Labs"
    out     lower(dataset.name) LIKE '%labs%'      containment, case-insensitive

    in      Dataset.name, Operator.STARTS_WITH, "Labs"
    out     lower(dataset.name) LIKE 'labs%'       prefix, case-insensitive

    in      Dataset.column_names, Operator.CONTAINS, "edad"
    out     CAST(dataset.column_names AS TEXT) LIKE '%"edad"%'      as `_Member` writes it
    """
    if not isinstance(value, list):
        [value] = _compared(column, [value])
    match operator:
        case Operator.EQ:
            # A list column stores NULL for "never recorded" and `[]` for "recorded as
            # nothing". A reader that answers both as an empty list means a filter
            # that only matched one of them would contradict what the reader answers — in the
            # catalogue that meant «uploaded» finding 1 dataset out of 185.
            if _is_empty_list(value):
                return or_(_as_stored_text(column).is_(None), column == value)
            return column == value
        case Operator.NE:
            if _is_empty_list(value):
                return and_(_as_stored_text(column).is_not(None), column != value)
            return column != value
        case Operator.IN:
            return _members(column, value, negated=False)
        case Operator.NOT_IN:
            return _members(column, value, negated=True)
        case Operator.GT:
            return column > value
        case Operator.GTE:
            return column >= value
        case Operator.LT:
            return column < value
        case Operator.LTE:
            return column <= value
        case Operator.BETWEEN:
            # Inclusive at both ends, which is what "between the 1st and the 31st" means to a
            # person — and what `BETWEEN` already means in SQL.
            low, high = _compared(column, value)
            return column.between(low, high)
        case Operator.IS_NULL:
            return column.is_(None) if value else column.is_not(None)
        case Operator.LIKE:
            # Containment, ignoring case and accents: what the interface has always meant by
            # searching, and «impresion» finds «Impresión».
            return _Folded(column).like(
                _Folded(literal(f"%{_escaped(value)}%")), escape=LIKE_ESCAPE
            )
        case Operator.STARTS_WITH:
            return _Folded(column).like(
                _Folded(literal(f"{_escaped(value)}%")), escape=LIKE_ESCAPE
            )
        case Operator.CONTAINS:
            return _holds_member(column, str(value))
        case Operator.NOT_CONTAINS:
            # `IS false` and not `NOT …`: under another negation PostgreSQL would read
            # `NOT member IS true` as `NOT (member IS true)`. A list that is NULL holds neither.
            return _holds_member(column, str(value)).is_(false())
        case _:
            raise exceptions.InvalidCriteria(f"no SQL translation for operator '{operator}'")


def clause_over(
    resolve: Callable[[str], Any],
    expression: Expression | None,
    through: Callable[[Through], ColumnElement[bool]] | None = None,
) -> ColumnElement[bool] | None:
    """An expression as a clause, with `resolve` saying what a field name is a column of.

    The tree is the same wherever it is applied; only the name lookup changes. `WHERE` resolves
    a name to a model column, `HAVING` to the labelled aggregate a group folded.

        clause_over(lambda name: getattr(Invoice, name),
                    All([total > 100, Not(owner = "ana")]))
            ->  invoice.total > 100 AND NOT ((invoice.owner = 'ana') IS true)
        clause_over({"count": count(*)}.__getitem__, count > 10)   ->  count(*) > 10
        clause_over(resolve, None)                                 ->  None

    1. No expression — no clause.
    2. A condition: its field resolved — and its value too when it names another field
       (`FromField`) — then compared by its operator.
    3. `All` and `Any_`: each part translated, the empty ones left out, joined by AND / OR.
    4. `Not`: the inner clause is not true — so a row whose comparison is NULL stays in, as
       memory answers it.
    5. `Through`: what `through` builds for it — a `WHERE` crosses relations, a `HAVING` has
       none, so it refuses one.
    Final: the clause, ready for `where` or `having`.
    """
    match expression:
        case None:
            return None
        case Condition():
            value = expression.value
            if isinstance(value, FromField):
                value = resolve(value.name)
            return _comparison(resolve(expression.field), expression.operator, value)
        case All():
            parts = (clause_over(resolve, part, through) for part in expression.all)
            return and_(*(one for one in parts if one is not None))
        case Any_():
            parts = (clause_over(resolve, part, through) for part in expression.any)
            return or_(*(one for one in parts if one is not None))
        case Not():
            # The complement of what the inner expression matches, as memory and the client
            # answer it. A bare `NOT` over a comparison with a NULL is NULL, which drops the row:
            # `not owner = 'ana'` would leave out the records with no owner.
            inner = clause_over(resolve, expression.negate, through)
            return not_(inner.is_(true())) if inner is not None else None
        case Through():
            if through is None:
                raise exceptions.ProgrammingError(
                    f"{expression.through} is a relation: a clause over groups cannot cross it"
                )
            return through(expression)


def stored_by_an_extension(entity: type, field: str) -> Any:
    """What a field an extension below `entity` adds is, as a column of a statement over it.

        in      Move, "route"     →  out  (SELECT route FROM move_delivery WHERE id = move.id)
        in      Move, "zone"      →  out  move.zone              the extension stores it in Move's table

    A field the entity does not have, filtered, ordered or grouped by like one it does. A record
    with no row of the extension holds NULL there. Reading it through a correlated subquery is
    the price of not joining every extension in every statement; a report over millions of
    rows reads the extension's class instead.
    """
    owner = extensions.owner_of(entity, field)
    if owner is None:
        return None
    table, key = extension_typing.STORED_IN[owner.entity]
    if key is None:
        return table.c[field]
    root_table = sqlalchemy.inspect(owner.root).local_table
    root_key = list(root_table.primary_key.columns)[0]
    return (
        select(table.c[field]).where(key == root_key).correlate(root_table).scalar_subquery()
    )


def _in_play(column: Any, held: Any) -> ColumnElement[Any]:
    """A value per tenant as SQL reads it: the tenant in play's — its default (`@default`) where it holds
    none, or with no tenant in play — cast to what each tenant's value is, so it is compared and
    ordered as one on every engine (SQLite's `json_extract` answers a decimal stored as JSON text
    as text, which no number compares with).

        in      Product.cost (ByTenant[Decimal]), acme in play
        out     coalesce(CAST(product.cost ->> 'acme' AS NUMERIC(38, 10)),
                         CAST(product.cost ->> '@default' AS NUMERIC(38, 10)))
    """
    kind = logical_type(held)

    def typed(key: str) -> ColumnElement[Any]:
        element = column[key]
        match kind:
            case FieldType.INTEGER:
                return cast(element.as_string(), Integer)
            case FieldType.NUMBER:
                return cast(element.as_string(), Numeric(38, 10))
            case FieldType.BOOLEAN:
                return element.as_boolean()
            case _:
                return element.as_string()

    tenant = use_context().get(ContextKey.TENANT_ID)
    default = typed(DEFAULT_KEY)
    return default if not tenant else func.coalesce(typed(tenant), default)


def column_attribute(entity: type, field: str) -> Any:
    """The mapped attribute a field filters: itself, or the attribute its column is mapped to —
    a value per tenant read as the tenant in play's (`_in_play`).

        in      Invoice, "total"           →  out  Invoice.total
        in      LedgerEvent, "name"        →  out  LedgerEvent.wire_name    the `name` column
        in      Product, "cost"            →  out  coalesce(product.cost ->> 'acme', … '@default')

    An event's `name` is a class attribute — its wire name — so the table's `name` column is
    mapped under another attribute; a criteria still names it `name`.

    1. An attribute of that name the mapper instruments is the answer — a value per tenant, the
       tenant in play's.
    2. Otherwise a field an extension below the entity adds — its column, or a correlated
       subquery into the extension's table.
    3. Otherwise the table's column of that name, as the attribute it is mapped under.
    Final: none of those — whatever the class holds under the name, `None` when nothing.
    """
    attribute = getattr(entity, field, None)
    if isinstance(attribute, QueryableAttribute):
        held = by_tenant_value(model_of(entity).annotations.get(field))
        return attribute if held is None else _in_play(attribute, held)
    stored = stored_by_an_extension(entity, field)
    if stored is not None:
        return stored
    mapper = sqlalchemy.inspect(entity)
    for table in mapper.tables:
        if field in table.c:
            return getattr(entity, mapper.get_property_by_column(table.c[field]).key)
    return attribute


Readable = Callable[[type], ColumnElement[bool] | None]
"""What the caller may read of a class, as a clause over its table: `None` when it is all of it."""


def rows_of(entity: type) -> ColumnElement[bool] | None:
    """What tells the rows of a class from the others of its table, for a statement that reads the
    table and not the class: `None` when every row it reads is one.

        rows_of(MoveZone)       ->  move._extension_type IN ('billing.MoveZone')     in Move's table
        rows_of(MoveDelivery)   ->  None    in one of its own, joined: a move with no row is left out
        rows_of(Move)           ->  None
    """
    mapper = sqlalchemy.inspect(entity)
    if not mapper.single or mapper.polymorphic_on is None:
        return None
    return mapper.polymorphic_on.in_(
        [one.polymorphic_identity for one in mapper.self_and_descendants]
    )


def relation_reading(
    relation: Any, many: bool, asked: Expression | None = None
) -> Expression | None:
    """What a relation reads, with `asked` on top: its own scope and, for a to-many of
    archivable records, what `archived_mask` adds — the archived left out unless the scope
    declares `archived` or what is asked names `archived_at` itself. A to-one points at one
    record by its identity: an archived one is reached, never skipped.

        Order.lines, nothing asked             ->  line.archived_at is null
        Order.lines, product = "desk"          ->  All([product = "desk", archived_at is null])
        Order.customer, name like "ana"        ->  name like "ana", archived or not
        Order.lines (scope: qty > 0), nothing  ->  qty > 0 and archived_at is null
        Order.lines (scope: archived=included) ->  nothing added

    Context: the one rule for «a record this relation reaches»: a filter that crosses it
    (`Through`) and a grouping that joins it (`field_paths.Joins`) both read it, so a group never
    counts a record that opening it would not select.
    """
    scope = relation.scope if relation.scope is not None else Criteria()
    inner = Node.combined(scope.expression, asked)
    if not many:
        return inner
    reading = Criteria.model_construct(
        scope.model_fields_set & {"archived"}, selection=inner, archived=scope.archived
    )
    return Node.combined(inner, archived_mask(relation.related, reading))


def _crossing(
    entity: type, node: Through, readable: Readable | None = None
) -> ColumnElement[bool]:
    """A filter that crosses a relation as a correlated `EXISTS`: some record the relation holds,
    read as the relation reads it, answers the selection.

        Order.lines (a foreign key)    EXISTS (SELECT 1 FROM order_line
                                               WHERE order_line.order_id = "order".id AND …)
        Book.topics (many-to-many)     EXISTS (SELECT 1 FROM book_topic JOIN topic ON …
                                               WHERE book_topic.book_id = book.id AND …)
        Book.writer (a to-one)         EXISTS (SELECT 1 FROM writer WHERE writer.id = book.writer_id …)
        Category.parent (to itself)    EXISTS (SELECT 1 FROM category AS category_1
                                               WHERE category_1.id = category.parent_id AND …)

    1. The relation as the data mapper declared or inferred it; one the database does not keep
       — a resolver, a bus — has been dropped by the model already, and is refused here.
    2. Inside, what the relation reads too (`relation_reading`): its own scope and, for a
       to-many of archivable records, the archived left out — so a filter never looks at a
       record the reading would not bring; a to-one reaches its record archived or not.
       With it, only the rows that are the related class's (`rows_of`) and only what the caller
       may read of it (`readable`).
    3. It is read from every table of its class, and under another name when one of them is the
       entity's too: a class related to itself, or to one it extends.
    4. A to-many or a to-one meets by the two fields the relation declares (`key_pair`); a
       many-to-many through its table in between. An `EXISTS` either way, so no parent row is
       repeated.
    Final: the `EXISTS`, correlated to the statement over `entity`.
    """
    relation = mapping_registry.relations_of(entity).get(node.through)
    if relation is None or relation.kind not in (
        RelationKind.FOREIGN_KEY,
        RelationKind.MANY_TO_MANY,
    ):
        raise exceptions.ProgrammingError(
            f"{entity.__name__}.{node.through} is not a relation the database keeps: a filter "
            "cannot cross it"
        )
    related: Any = relation.related  # a mapped class: its mapper is there
    many = related_class(model_of(entity).annotations.get(node.through))[1]
    if relation.many is not None:
        many = relation.many
    many = many or relation.kind is RelationKind.MANY_TO_MANY
    holder: Any = sqlalchemy.inspect(entity)
    reached: Any = sqlalchemy.inspect(related)
    identity = holder.primary_key[0].key
    here, there = identity, reached.primary_key[0].key
    if relation.kind is RelationKind.FOREIGN_KEY:
        here, there = key_pair(identity, relation, many)
    selected = [
        where_clause(related, relation_reading(relation, many, node.selection), readable),
        rows_of(related),
        readable(related) if readable is not None else None,
    ]
    rows = reached.persist_selectable
    met_by = column_attribute(related, there).expression
    held = and_(true(), *(one for one in selected if one is not None))
    if not set(holder.tables).isdisjoint(reached.tables):
        rows = sqlalchemy.inspect(aliased(related)).selectable
        other_name = ClauseAdapter(rows)
        met_by, held = other_name.traverse(met_by), other_name.traverse(held)
    if relation.kind is RelationKind.MANY_TO_MANY:
        pairs = getattr(relation, "through")
        related_key = pairs.c[getattr(relation, "related_key")]
        rows = pairs.join(rows, related_key == met_by)
        met_by = pairs.c[relation.identified_by]
    return sqlalchemy.exists(
        select(1).select_from(rows).where(met_by == column_attribute(entity, here), held)
    )


def where_clause(
    entity: type, expression: Expression | None, readable: Readable | None = None
) -> ColumnElement[bool] | None:
    """A validated expression as a `WHERE` clause, crossing relations with `EXISTS`.

        in      All([Condition(row_count, GT, 1000), Condition(name, LIKE, "labs")])
        out     dataset.row_count > 1000 AND lower(dataset.name) LIKE '%labs%'

        in      Through("runs", Condition(state, EQ, "failed"))
        out     EXISTS (SELECT 1 FROM run WHERE run.dataset_id = dataset.id AND run.state = …)

        in      the same, with `readable` answering run.tenant_id = 'acme'
        out     EXISTS (SELECT 1 FROM run WHERE … AND run.state = … AND run.tenant_id = 'acme')

        in      None
        out     None                            no filter asked, no clause built

    Every leaf has already been checked against the model, so nothing here refuses.

    `readable` is what the caller may read of each class crossed to, so nobody learns from a
    filter what a reading would not tell. Without it a crossing looks at every record: how a rule
    of the project — a data filter that crosses a relation — is read.
    """
    return clause_over(
        lambda field: column_attribute(entity, field),
        expression,
        lambda node: _crossing(entity, node, readable),
    )


def order_over(
    columns: Callable[[str], Any], sorts: tuple[Sort, ...], meta: Meta
) -> list[UnaryExpression[Any]]:
    """The sorts as ordering, each field read through `columns` and placed by `meta`.

        in      (Sort(row_count, desc), Sort(dataset_id, desc)), neither nullable
        out     [dataset.row_count DESC, dataset.dataset_id DESC]
        in      (Sort(owner, asc), Sort(dataset_id, asc)), owner nullable
        out     [dataset.owner ASC NULLS FIRST, dataset.dataset_id]

    NULL is placed only on a field that may hold it: first ascending, last descending. The
    engines disagree on its default place — PostgreSQL puts it last ascending, SQLite first —
    so there it is written out. A field that is never NULL is left without it: PostgreSQL reads
    `id DESC NULLS LAST` as an order no ordinary index gives, and sorts the whole table for every
    page instead of walking the index.
    """
    clauses: list[UnaryExpression[Any]] = []
    for sort in sorts:
        column = columns(sort.field)
        if not meta.field(sort.field).nullable:
            clauses.append(column.desc() if sort.descending else column)
        elif sort.descending:
            clauses.append(column.desc().nulls_last())
        else:
            clauses.append(column.asc().nulls_first())
    return clauses


def order_clauses(entity: type, sorts: tuple[Sort, ...]) -> list[UnaryExpression[Any]]:
    """`order_over` over the entity's columns, each placed by the entity's definition."""
    return order_over(
        partial(column_attribute, entity), sorts, ModelIntrospection.describe(entity)
    )


def resume_over(
    columns: Callable[[str], Any], pagination: Pagination, sorts: tuple[Sort, ...], meta: Meta
) -> ColumnElement[bool] | None:
    """Everything past where the previous page ended, each field read through `columns`, or
    nothing for a first page.

        in      Pagination(strategy=Cursor(token=…)), (size, thing_id), neither nullable
        uniform (size, thing_id) > (3, 'th_9')                    one row-value comparison
        in      (size, -thing_id)
        mixed   size > 3 OR (size = 3 AND thing_id < 'th_9')      the disjunction
        in      (owner, thing_id), owner nullable, keys (NULL, 'th_9')
        nulls   owner IS NOT NULL OR (owner IS NULL AND thing_id > 'th_9')

        in      Pagination()  or  Pagination(strategy=Offset(rows=160))
        out     None                                             nothing to resume past

    1. The keys the cursor carries for this ordering; none — a first page, an offset — is no
       clause.
    2. Each sort's column, and whether its field may hold NULL.
    3. One direction and no field that may be NULL: one row-value comparison, `>` ascending and
       `<` descending, which a planner reads as a range scan over the composite index.
    4. Otherwise the lexicographic disjunction: per sort, the sorts before it tied with their
       keys and this one past its key. A `True` or a `False` goes as a parameter: written as it
       is, SQLAlchemy reads the constant, which it only compares by equality.
       4.1 Tied: `=`, or `IS NULL` for a NULL key — `=` never matches a NULL.
       4.2 Past, NULL placed as `order_over` places it — first ascending, last descending:
           ascending   key NULL → IS NOT NULL;           key v → > v
           descending  key NULL → nothing is past it;    key v → < v, OR IS NULL when nullable
    Final: those alternatives joined by OR.
    """
    resumed = pagination.keys_for(sorts)
    if resumed is None:
        return None

    held = [columns(sort.field) for sort in sorts]
    nullable = [meta.field(sort.field).nullable for sort in sorts]
    if len({sort.descending for sort in sorts}) == 1 and not any(nullable):
        left, right = tuple_(*held), tuple_(*resumed.keys)
        return left < right if sorts[0].descending else left > right

    keys = [
        literal(key, column.type) if isinstance(key, bool) else key
        for column, key in zip(held, resumed.keys)
    ]
    alternatives = []
    for index, (sort, column, key) in enumerate(zip(sorts, held, keys)):
        tied = [
            held[before].is_(None) if keys[before] is None else held[before] == keys[before]
            for before in range(index)
        ]
        if key is None:
            past = false() if sort.descending else column.is_not(None)
        elif sort.descending and nullable[index]:
            past = or_(column < key, column.is_(None))
        else:
            past = column < key if sort.descending else column > key
        alternatives.append(and_(*tied, past))
    return or_(*alternatives)


def resume_clause(
    model: type, pagination: Pagination, sorts: tuple[Sort, ...]
) -> ColumnElement[bool] | None:
    """`resume_over` over the entity's columns, each placed by the entity's definition."""
    return resume_over(
        partial(column_attribute, model),
        pagination,
        sorts,
        ModelIntrospection.describe(model),
    )


def statement_clause(
    source: Any, expression: Expression | None
) -> ColumnElement[bool] | None:
    """A filter over the columns a statement returns: an expression the statement's `Meta`
    already accepted, so every field it names is one of them.

        in      All([Condition(size, GT, 3), Condition(label, LIKE, "imp")])
        out     sincpro_statement.size > 3 AND sincpro_fold(sincpro_statement.label) LIKE …

    A statement has no relation to cross, so a filter that crosses one is refused.
    """

    def refused(_node: Through) -> ColumnElement[bool]:
        raise exceptions.InvalidCriteria(
            "a filter that crosses a relation cannot be answered over a statement's rows"
        )

    return clause_over(lambda field: source.c[field], expression, refused)


def capped_count(source: Any, clause: ColumnElement[bool] | None, cap: int) -> Select[Any]:
    """A count that stops at a ceiling, so its cost does not grow with the table. `source` is a
    mapped class or the subquery of a statement.

        in      Dataset, row_count > 1000, cap 10000
        out     SELECT count(*) FROM (SELECT 1 FROM dataset WHERE … LIMIT 10001)

    Counting `cap + 1` and not `cap` is what distinguishes "exactly at the ceiling" from "at
    least the ceiling" — without it a table holding exactly ten thousand reads as `10000+`.
    """
    inner = select(1).select_from(source)
    if clause is not None:
        inner = inner.where(clause)
    return select(func.count()).select_from(inner.limit(cap + 1).subquery())


GRAINS: tuple[str, ...] = tuple(one.value for one in Grain)

# How a date is cut to a grain, per engine. One of the few pieces that change with the
# database — SQLite has `strftime`, Postgres `to_char` — so it is a registry the provider
# extends and not a table the framework closes. Every translator answers the same text for
# the same grain, which is what lets `bucket_range` read a bucket back without knowing who
# produced it.
# Labels for the window a page per group is cut with. Names no column could be called, so a
# table with a `position` or a `total` column never collides with them.
POSITION, TOTAL, GROUP_KEY = "_sincpro_position", "_sincpro_total", "_sincpro_group_"

GrainTranslator = Callable[[Any, str], ColumnElement[Any]]

# ISO weeks on every dialect, so a bucket reads the same text whatever the engine. DuckDB reads
# `%G` and `%V`; SQLite only does from 3.46 (May 2024), and a Python built on an older library
# answers NULL for them, so SQLite computes the week without those formats (`_sqlite_iso_week`).
_SQLITE_FORMATS = {"year": "%Y", "month": "%Y-%m", "day": "%Y-%m-%d", "week": "%G-W%V"}
_POSTGRESQL_FORMATS = {
    "year": "YYYY",
    "month": "YYYY-MM",
    "day": "YYYY-MM-DD",
    "week": 'IYYY-"W"IW',
    "quarter": 'YYYY-"Q"Q',
}


def _thursday_of(column: Any) -> ColumnElement[Any]:
    """The Thursday of the ISO week a date falls in: a week belongs to the year of its Thursday,
    and its number is how many sevens fit before it. `-3 days` then the next Thursday (or the same
    one) lands on it for every weekday, Sunday included."""
    return func.date(column, "-3 days", "weekday 4")


def _sqlite_iso_week(column: Any) -> ColumnElement[Any]:
    """The ISO week number, 1 to 53, from functions every SQLite has: the day of the year of the
    week's Thursday, in sevens."""
    return (cast(func.strftime("%j", _thursday_of(column)), Integer) - 1) // 7 + 1


def _sqlite_grain(column: Any, grain: str) -> ColumnElement[Any]:
    """SQLite has no quarter in `strftime`: it is the year, `-Q` and the month rounded up to three."""
    if grain == "quarter":
        month = cast(func.strftime("%m", column), Integer)
        return (
            func.strftime("%Y", column)
            .op("||")("-Q")
            .op("||")(cast((month + 2) // 3, String))
        )
    if grain == "week":
        thursday = _thursday_of(column)
        return (
            func.strftime("%Y", thursday)
            .op("||")("-W")
            .op("||")(func.printf("%02d", _sqlite_iso_week(column)))
        )
    return func.strftime(_SQLITE_FORMATS[grain], column)


def _duckdb_grain(column: Any, grain: str) -> ColumnElement[Any]:
    """DuckDB reads the same format strings SQLite does — and takes them in the other order:
    `strftime(column, format)` against SQLite's `strftime(format, column)`. Which is the whole
    reason this is a registry and not one function with an `if`.
    """
    if grain == "quarter":
        return (
            func.strftime(column, "%Y")
            .op("||")("-Q")
            .op("||")(cast(func.quarter(column), String))
        )
    return func.strftime(column, _SQLITE_FORMATS[grain])


def _postgresql_grain(column: Any, grain: str) -> ColumnElement[Any]:
    """The `CAST` is what makes a timestamp stored as ISO text and a real `timestamp` group
    with the same expression."""
    return func.to_char(cast(column, DateTime), _POSTGRESQL_FORMATS[grain])


PartTranslator = Callable[[Any, str], ColumnElement[Any]]

_SQLITE_PART_FORMATS = {
    "year": "%Y",
    "month": "%m",
    "day_of_month": "%d",
    "hour": "%H",
}
_POSTGRESQL_PARTS = {
    "year": "year",
    "quarter": "quarter",
    "month": "month",
    "iso_week": "week",
    "day_of_week": "isodow",
    "day_of_month": "day",
    "hour": "hour",
}


def _sqlite_part(column: Any, part: str) -> ColumnElement[Any]:
    """A number out of a date, the way `strftime` writes it, read back as an integer. SQLite has
    no quarter: it is the month rounded up to three."""
    if part == "quarter":
        return (cast(func.strftime("%m", column), Integer) + 2) // 3
    if part == "iso_week":
        return _sqlite_iso_week(column)
    if part == "day_of_week":
        # `%w` counts Sunday as 0; ISO counts Monday as 1. (`%u` is SQLite 3.46 or later.)
        return (cast(func.strftime("%w", column), Integer) + 6) % 7 + 1
    return cast(func.strftime(_SQLITE_PART_FORMATS[part], column), Integer)


def _postgresql_part(column: Any, part: str) -> ColumnElement[Any]:
    """`EXTRACT` answers a number; the `CAST` makes a timestamp stored as ISO text and a real
    `timestamp` extract the same way. Weekdays are ISO, Monday as 1."""
    return cast(func.extract(_POSTGRESQL_PARTS[part], cast(column, DateTime)), Integer)


def _duckdb_part(column: Any, part: str) -> ColumnElement[Any]:
    """DuckDB's `date_part`, with PostgreSQL's names for the parts, answered as an integer."""
    return cast(func.date_part(_POSTGRESQL_PARTS[part], column), Integer)


PART_TRANSLATORS: dict[str, PartTranslator] = {
    "sqlite": _sqlite_part,
    "postgresql": _postgresql_part,
    "duckdb": _duckdb_part,
}

GRAIN_TRANSLATORS: dict[str, GrainTranslator] = {
    "sqlite": _sqlite_grain,
    "postgresql": _postgresql_grain,
    "duckdb": _duckdb_grain,
}


LocalTimeTranslator = Callable[[Any, str, bool], ColumnElement[Any]]


def _sqlite_local_time(column: Any, zone: str, aware: bool) -> ColumnElement[Any]:
    """SQLite has no time zones: the conversion is the function its connections are given
    (`local_time.local_text`), which answers the text `strftime` reads."""
    return getattr(func, LOCAL_TIME_FUNCTION)(column, zone)


def _timezone_local_time(column: Any, zone: str, aware: bool) -> ColumnElement[Any]:
    """PostgreSQL and DuckDB read an instant on a zone's clock with `timezone(zone, instant)`. A
    column with a zone is an instant already; one without holds UTC, made an instant first —
    never read on the server session's zone, which is the server's and not the caller's."""
    instant = column if aware else func.timezone("UTC", cast(column, DateTime))
    return func.timezone(zone, instant)


LOCAL_TIME_TRANSLATORS: dict[str, LocalTimeTranslator] = {
    "sqlite": _sqlite_local_time,
    "postgresql": _timezone_local_time,
    "duckdb": _timezone_local_time,
}


def local_column(column: Any, timezone: tzinfo, dialect: str) -> ColumnElement[Any]:
    """A date-time column as the clock in `timezone` reads it, before a grain or a part cuts it.

        in      order.placed_at, UTC, any engine         ->  order.placed_at      nothing to move
        in      order.placed_at, La Paz, "postgresql"
            ->  timezone('America/La_Paz', timezone('UTC', CAST(order.placed_at AS TIMESTAMP)))
        in      order.placed_at, La Paz, "sqlite"
            ->  sincpro_local_time(order.placed_at, 'America/La_Paz')

    1. A column with no zone read on UTC is already the clock asked: as it is.
    2. Otherwise the dialect's translator, given the zone's IANA name and whether the column
       holds a zone — refused when the dialect has none.
    Final: the column on the caller's clock.
    """
    aware = bool(getattr(getattr(column, "type", None), "timezone", False))
    if is_utc(timezone) and not aware:
        return column
    translator = LOCAL_TIME_TRANSLATORS.get(dialect)
    if translator is None:
        raise exceptions.ProgrammingError(
            f"no time zone translator for dialect {dialect!r}; the built-in ones are "
            f"{sorted(LOCAL_TIME_TRANSLATORS)} — add yours with register_local_time_translator()"
        )
    return translator(column, getattr(timezone, "key", "UTC"), aware)


def cut(
    column: Any,
    level: GroupingLevel,
    dialect: str = "sqlite",
    timezone: tzinfo = UTC,
    instants: bool = False,
) -> ColumnElement[Any]:
    """A column as a grouping level splits by it: as it is, or cut to the level's grain or part.

        in      order.state, GroupingLevel(state)                      ->  order.state
        in      order.placed_at, GroupingLevel(placed_at, grain=month), "sqlite"
            ->  strftime('%Y-%m', order.placed_at)                        one group per month
        in      …, "postgresql"
            ->  to_char(CAST(order.placed_at AS TIMESTAMP), 'YYYY-MM')
        in      …, La Paz, instants=True
            ->  the same cut over `local_column`: the month as La Paz reads it

    Without a grain, grouping a catalogue by date answers one bucket per row: a listing with
    extra steps. A dialect with no translator is refused, naming how to register one.

    1. No grain and no part: the column as it is.
    2. A column that holds instants (`instants`, a date-time field) is read on the clock of
       `timezone` first (`local_column`); a date is the same day everywhere.
    3. A part of a date: the dialect's part translator over it — refused when it has none.
    4. A grain that is not one of `GRAINS` is refused.
    Final: the dialect's grain translator over the column — refused when it has none.
    """
    if level.grain is None and level.part is None:
        return column
    if instants:
        column = local_column(column, timezone, dialect)
    if level.part is not None:
        part_translator = PART_TRANSLATORS.get(dialect)
        if part_translator is None:
            raise exceptions.ProgrammingError(
                f"no date part translator for dialect {dialect!r}; the built-in ones are "
                f"{sorted(PART_TRANSLATORS)} — add yours with register_part_translator()"
            )
        return part_translator(column, level.part.value)

    if level.grain not in GRAINS:
        raise exceptions.InvalidCriteria(
            f"{level.grain!r} is not a granularity; use one of {sorted(GRAINS)}"
        )

    translator = GRAIN_TRANSLATORS.get(dialect)
    if translator is None:
        raise exceptions.ProgrammingError(
            f"no date grain translator for dialect {dialect!r}; the built-in ones are "
            f"{sorted(GRAIN_TRANSLATORS)} — add yours with register_grain_translator()"
        )
    return translator(column, level.grain)


def bucket_range(grain: str, value: str) -> tuple[datetime, datetime]:
    """Where a date bucket starts and ends, half open.

        in   "year",  "2026"        →  out  (2026-01-01, 2027-01-01)
        in   "month", "2026-09"     →  out  (2026-09-01, 2026-10-01)
        in   "day",   "2026-09-13"  →  out  (2026-09-13, 2026-09-14)
        in   "week",  "2026-W37"    →  out  (2026-09-07, 2026-09-14)
        in   "quarter", "2026-Q3"   →  out  (2026-07-01, 2026-10-01)

    **The end is OUT**, and that is not a detail: with an inclusive `between`, a row saved at
    00:00:00 on the first of the next month would fall in both buckets, and the counts of the
    levels would stop adding up to the parent's.

    1. A year: its January 1st, to the next year's.
    2. A month: its 1st, to the next month's — January of the next year after December.
    3. A quarter: the 1st of its first month, to the next quarter's.
    4. An ISO week: its Monday, seven days on.
    5. A day: its midnight, one day on.
    Final: any other grain is refused as `InvalidCriteria`.
    """
    if grain == "year":
        start = datetime(int(value), 1, 1)
        return start, datetime(start.year + 1, 1, 1)
    if grain == "month":
        year, month = (int(part) for part in value.split("-"))
        start = datetime(year, month, 1)
        return start, datetime(year + (1 if month == 12 else 0), (month % 12) + 1, 1)
    if grain == "quarter":
        year, quarter = (int(part) for part in value.split("-Q"))
        start = datetime(year, 3 * (quarter - 1) + 1, 1)
        return start, datetime(year + (1 if quarter == 4 else 0), (3 * quarter) % 12 + 1, 1)
    if grain == "week":
        # ISO: "2026-W01" is the week holding the year's first Thursday, Monday to Sunday.
        year, week = (int(part) for part in value.split("-W"))
        start = datetime.fromisocalendar(year, week, 1)
        return start, start + timedelta(days=7)
    if grain == "day":
        start = datetime.fromisoformat(value)
        return start, start + timedelta(days=1)

    raise exceptions.InvalidCriteria(
        f"{grain!r} is not a granularity; use one of {sorted(GRAINS)}"
    )


def bucket_condition(
    field: str,
    level: GroupingLevel,
    value: Any,
    timezone: tzinfo = UTC,
    dates: bool = False,
) -> Expression:
    """The condition on `field` that opens a group of `level` holding `value`: what to ask to see
    its rows.

        in   "encoding", GroupingLevel(encoding), "utf-8"
        out  Condition(encoding = 'utf-8')

        in   "registered_at", GroupingLevel(registered_at, grain=year), "2026"
        out  All([registered_at >= 2026-01-01T00:00:00, registered_at < 2027-01-01T00:00:00])

        in   …, "2026-12" by month, La Paz
        out  All([… >= 2026-12-01T04:00:00+00:00, … < 2027-01-01T04:00:00+00:00])
                                                    La Paz's midnights, as instants

        in   "due_on", GroupingLevel(due_on, grain=month), "2026-12", dates=True
        out  All([due_on >= 2026-12-01, due_on < 2027-01-01])          days, not instants

        in   "registered_at", GroupingLevel(registered_at, grain=year), None
        out  Condition(registered_at = None)          the rows with no date: is null

    **Without a grain it is an equality; with a grain it CANNOT be.** The value of a cut
    bucket is what `strftime` answered — the text "2026" — and asking a date column whether it
    equals "2026" cannot be answered: the model drops it as an unreadable value, the condition
    vanishes, and opening the bucket returns the whole catalogue as if the cut never existed.
    The range is the calendar's (`bucket_range`), read back as the field holds it: a date field
    compares days, a date-time compares the instants where the caller's calendar turns.

    1. No value, or no grain: an equality — `None` is the empty group, `is null`.
    2. The calendar range of the group's text.
    3. A date field: the two days. A date-time: the two local midnights in `timezone`, as UTC
       instants — kept as they were when the zone is UTC.
    Final: the half-open range `[start, end)`, its bounds in ISO.
    """
    if value is None or level.grain is None:
        return Condition(field=field, operator=Operator.EQ, value=value)

    start, end = bucket_range(level.grain, str(value))
    low: date = start
    high: date = end
    if dates:
        low, high = start.date(), end.date()
    elif not is_utc(timezone):
        low = start.replace(tzinfo=timezone).astimezone(UTC)
        high = end.replace(tzinfo=timezone).astimezone(UTC)
    # In ISO and not as `datetime`: the bucket's criteria travels to the client as JSON, and
    # a `datetime` is not a JSON value. The model reads it back into a date when it accepts
    # it, the same path any filter written by hand in a URL takes.
    return All(
        all=[
            Condition(field=field, operator=Operator.GTE, value=low.isoformat()),
            Condition(field=field, operator=Operator.LT, value=high.isoformat()),
        ]
    )
