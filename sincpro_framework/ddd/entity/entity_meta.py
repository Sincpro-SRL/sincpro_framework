"""What a mapped model is, and everything only it can answer about a filter.

Derived by the adapter's `describe`, never declared. It reaches a client rendered as the entity's
published contract (`contract_of`: JSON Schema with `x-sincpro`), in the discovery document every
wire serves, so a filter form can be built without anybody maintaining a schema.

The rules about what may be asked live here rather than in whoever is asking: a field knows
which operators it takes and how to read a value written as text, and the model knows which of
its fields can be ordered or grouped by. See `docs/core/persistence/README.md`.

**Nothing here inspects a mapper.** This module says what a definition *is* and what it
accepts; reading one off a mapped class is the adapter's job, because that is the half that
knows the ORM.
"""

import ast
import dataclasses
import inspect
import sys
import types
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, tzinfo
from decimal import Decimal
from enum import Enum, StrEnum
from functools import cache
from typing import (
    Any,
    ClassVar,
    Literal,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    Field,
    PrivateAttr,
    PydanticSchemaGenerationError,
    TypeAdapter,
    computed_field,
)
from pydantic_core import PydanticSerializationError

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.by_tenant import by_tenant_value
from sincpro_framework.ddd.criteria import (
    MULTI_VALUED,
    RESOLVERS,
    Any_,
    Condition,
    Criteria,
    Expression,
    FromField,
    MeasureFunction,
    Node,
    Operator,
    Predicates,
    Resolution,
    ResolutionContext,
    ResolverMeta,
    Sort,
    Specification,
    Through,
)
from sincpro_framework.ddd.entity.checks import CHECK
from sincpro_framework.ddd.entity.computations import COMPUTE
from sincpro_framework.ddd.entity.computed import computed_fields_of
from sincpro_framework.ddd.entity.entity_collection import Dropped
from sincpro_framework.ddd.entity.entity_id import key_of
from sincpro_framework.ddd.entity.presentation import (
    FieldRef,
    Fields,
    Presentation,
    When,
    field_name,
)
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.sincpro_abstractions import DataTransferObject

TRUTHY = frozenset({"1", "true", "yes", "on", "t"})


class FieldType(StrEnum):
    """The logical type of a field — what a client renders and which operators it offers — as
    opposed to the Python type it was declared with.

        describe(Dataset).fields["row_count"].type   ->  FieldType.INTEGER   ("integer")
        describe(Dataset).fields["runs"].type        ->  FieldType.ONE2MANY

    Context: a small, closed vocabulary that travels as text in the definition, so a client
    in any language branches on it. Odoo's words for the three relations, because they
    already say the cardinality and the side of the key. `UNKNOWN` is what a type nobody
    mapped reads as: it is offered no comparison, so it is shown but not filtered by value.
    """

    TEXT = "text"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATE = "date"
    DATETIME = "datetime"
    TEXT_LIST = "text[]"
    TRANSLATED = "translated"
    EMBEDDED = "embedded"
    """A value object stored inside the row, as JSON: it has a shape, `definition`, and no
    identity or life of its own."""
    MANY2ONE = "many2one"
    ONE2MANY = "one2many"
    MANY2MANY = "many2many"
    UUID = "uuid"
    UNKNOWN = "unknown"

    @property
    def is_relational(self) -> bool:
        """Whether a field of this type points at another aggregate, one with its own life,
        that has to be brought: the three Odoo words say the cardinality and the side of the key.

        >>> FieldType.MANY2ONE.is_relational, FieldType.EMBEDDED.is_relational
        (True, False)
        """
        return self in (FieldType.MANY2ONE, FieldType.ONE2MANY, FieldType.MANY2MANY)

    def read(self, raw: Any, timezone: tzinfo = UTC) -> Any:
        """Reads a value written as text into what this type holds.

            FieldType.INTEGER.read("1000")     ->  1000      # the text a URL carries
            FieldType.DATETIME.read("2026-03-14T15:09:26")
                ->  datetime(2026, 3, 14, 15, 9, 26)
            FieldType.DATETIME.read(date(2026, 3, 14), timezone=ZoneInfo("America/La_Paz"))
                ->  datetime(2026, 3, 14, 4, 0, tzinfo=UTC)    # La Paz's midnight
            FieldType.BOOLEAN.read("yes")      ->  True
            FieldType.INTEGER.read("banana")
                ->  Unreadable: invalid literal for int() with base 10: 'banana'

        Anything not text is already read and comes back untouched. A text that will not
        convert raises `Unreadable`, which the model turns into a dropped condition.

        1. A date asked as a DATETIME: its midnight in `timezone`, as a UTC instant.
        2. Anything else that is not text: as it is.
        3. Text, by type:
           3.1 INTEGER, NUMBER — `int`, `float`;
           3.2 BOOLEAN — one of the truthy words, any case; any other word is `False`;
           3.3 DATETIME, DATE — ISO text; a datetime retains the zone the text wrote, if any;
           3.4 UUID — a `uuid.UUID`;
           3.5 any other type — the text as it is.
        Final: a `ValueError` on the way is `Unreadable`, saying why.
        """
        if (
            self is FieldType.DATETIME
            and isinstance(raw, date)
            and not isinstance(raw, datetime)
        ):
            return datetime.combine(raw, time.min, tzinfo=timezone).astimezone(UTC)
        if not isinstance(raw, str):
            return raw
        try:
            match self:
                case FieldType.INTEGER:
                    return int(raw)
                case FieldType.NUMBER:
                    return float(raw)
                case FieldType.BOOLEAN:
                    return raw.lower() in TRUTHY
                case FieldType.DATETIME:
                    return datetime.fromisoformat(raw)
                case FieldType.DATE:
                    return date.fromisoformat(raw)
                case FieldType.UUID:
                    return uuid.UUID(raw)
                case _:
                    return raw
        except ValueError as error:
            raise exceptions.Unreadable(str(error)) from error


COMPARABLE: tuple[Operator, ...] = (
    Operator.EQ,
    Operator.NE,
    Operator.GT,
    Operator.GTE,
    Operator.LT,
    Operator.LTE,
    Operator.BETWEEN,
)

SAME_ROW: tuple[Operator, ...] = tuple(
    one for one in COMPARABLE if one is not Operator.BETWEEN
)
"""The operators that compare a column with another column of the same row."""

AGGREGATES_BY_TYPE: dict[FieldType, tuple[MeasureFunction, ...]] = {
    FieldType.INTEGER: (
        MeasureFunction.SUM,
        MeasureFunction.AVG,
        MeasureFunction.MIN,
        MeasureFunction.MAX,
        MeasureFunction.COUNT,
        MeasureFunction.COUNT_DISTINCT,
        MeasureFunction.PERCENTILE,
        MeasureFunction.MEDIAN,
    ),
    FieldType.NUMBER: (
        MeasureFunction.SUM,
        MeasureFunction.AVG,
        MeasureFunction.MIN,
        MeasureFunction.MAX,
        MeasureFunction.COUNT,
        MeasureFunction.COUNT_DISTINCT,
        MeasureFunction.PERCENTILE,
        MeasureFunction.MEDIAN,
    ),
    FieldType.DATE: (
        MeasureFunction.MIN,
        MeasureFunction.MAX,
        MeasureFunction.COUNT,
        MeasureFunction.COUNT_DISTINCT,
    ),
    FieldType.DATETIME: (
        MeasureFunction.MIN,
        MeasureFunction.MAX,
        MeasureFunction.COUNT,
        MeasureFunction.COUNT_DISTINCT,
    ),
    FieldType.TEXT: (
        MeasureFunction.MIN,
        MeasureFunction.MAX,
        MeasureFunction.COUNT,
        MeasureFunction.COUNT_DISTINCT,
    ),
    FieldType.UUID: (
        MeasureFunction.MIN,
        MeasureFunction.MAX,
        MeasureFunction.COUNT,
        MeasureFunction.COUNT_DISTINCT,
    ),
    FieldType.BOOLEAN: (
        MeasureFunction.BOOL_AND,
        MeasureFunction.BOOL_OR,
        MeasureFunction.COUNT,
    ),
}
"""What a field of each type can be folded with. A type that is not here is not folded."""

OPERATORS_BY_TYPE: dict[FieldType, tuple[Operator, ...]] = {
    FieldType.TEXT: (
        Operator.EQ,
        Operator.NE,
        Operator.LIKE,
        Operator.STARTS_WITH,
        Operator.IN,
        Operator.NOT_IN,
    ),
    FieldType.INTEGER: COMPARABLE + (Operator.IN, Operator.NOT_IN),
    FieldType.NUMBER: COMPARABLE,
    FieldType.BOOLEAN: (Operator.EQ,),
    FieldType.DATE: COMPARABLE,
    FieldType.DATETIME: COMPARABLE,
    FieldType.TEXT_LIST: (
        Operator.CONTAINS,
        Operator.NOT_CONTAINS,
        Operator.EQ,
        Operator.NE,
    ),
    FieldType.TRANSLATED: (Operator.LIKE,),
    FieldType.UUID: (Operator.EQ, Operator.NE, Operator.IN, Operator.NOT_IN),
    FieldType.EMBEDDED: (),
    FieldType.MANY2ONE: (),
    FieldType.ONE2MANY: (),
    FieldType.MANY2MANY: (),
    FieldType.UNKNOWN: (),
}

IS_NULL = Operator.IS_NULL

LOGICAL_TYPES: dict[Any, FieldType] = {
    str: FieldType.TEXT,
    int: FieldType.INTEGER,
    float: FieldType.NUMBER,
    Decimal: FieldType.NUMBER,
    bool: FieldType.BOOLEAN,
    datetime: FieldType.DATETIME,
    date: FieldType.DATE,
    uuid.UUID: FieldType.UUID,
}


def without_optional(annotation: Any) -> Any:
    """An annotation without its `| None`.

        in  str | None  →  out  str
        in  list[str]   →  out  list[str]

    Whether a value may be absent is the column's answer, not the annotation's.
    """
    if get_origin(annotation) in (Union, types.UnionType):
        real = [arg for arg in get_args(annotation) if arg is not type(None)]
        if len(real) == 1:
            return real[0]
    return annotation


def annotations_of(declared: type) -> dict[str, Any]:
    """The class's field annotations with forward references resolved against its module.

        in  Dataset  →  out  {'dataset_id': str, 'row_count': int, …}

    A `ClassVar` is left out: it belongs to the class, not to a record (`Entity.presentation`).
    A reference that does not resolve fails here, at boot, and names the class: a typo in a
    forward reference should not surface as a missing relation at the first request.
    """
    try:
        hints = get_type_hints(declared, vars(sys.modules[declared.__module__]))
    except NameError as error:
        raise exceptions.ProgrammingError(
            f"{declared.__name__} names a type that cannot be resolved at runtime: {error}"
        ) from error
    return {
        name: hint
        for name, hint in hints.items()
        if hint is not ClassVar and get_origin(hint) is not ClassVar
    }


def enum_of(annotation: Any) -> type[Enum] | None:
    """The enum an annotation names, if it names one.

    in  Stage | None   →  out  Stage
    in  str            →  out  None
    """
    base = without_optional(annotation)
    return base if isinstance(base, type) and issubclass(base, Enum) else None


def members_of(annotation: Any) -> list[Any]:
    """The values an enum field may hold, in declaration order; empty when it is not one."""
    members = enum_of(annotation)
    return [] if members is None else [member.value for member in members]


def type_translations(annotation: Any) -> MultiLanguage:
    """What an enum calls itself — its `translations()`, the shape an `Entity` answers its own
    name with. Empty for any other annotation, and for an enum that declares none.

    in  Priority | None   Priority.translations() → {"default": "Priority", "es": "Prioridad"}
    out {"default": "Priority", "es": "Prioridad"}
    """
    translator = getattr(enum_of(annotation), "translations", None)
    if not callable(translator):
        return MultiLanguage()
    return MultiLanguage(cast(Mapping[str, str], translator()))


def choice_translations_of(annotation: Any) -> dict[str, MultiLanguage]:
    """What each value of an enum is called — its `choice_translations()` — keyed by the value
    as text, as JSON keys travel, in the order the enum declares its values. Empty when the
    annotation is not an enum or the enum names none; a value it leaves out has no label.

        # Priority.choice_translations() -> {Priority.HIGH: {"default": "High", "es": "Alta"}}
        choice_translations_of(Priority | None)
            ->  {"high": {"default": "High", "es": "Alta"}}
        choice_translations_of(str)   ->  {}
        # choice_translations() naming "urgent", not a Priority value
            ->  raises ProgrammingError("Priority.choice_translations() names 'urgent', …")

    A key that is not one of the enum's values is a typo, refused when the model is described.
    A key may be the member or its value: each is read back as the member first.
    """
    members = enum_of(annotation)
    translator = getattr(members, "choice_translations", None)
    if members is None or not callable(translator):
        return {}
    by_member: dict[Any, MultiLanguage] = {}
    for value, translated in cast(Mapping[Any, Mapping[str, str]], translator()).items():
        try:
            by_member[members(value)] = MultiLanguage(translated)
        except ValueError as error:
            raise exceptions.ProgrammingError(
                f"{members.__name__}.choice_translations() names {value!r}, which is not one "
                f"of its values: {', '.join(repr(one.value) for one in members)}"
            ) from error
    return {str(one.value): by_member[one] for one in members if one in by_member}


@cache
def _labels_of_types(declared: type) -> dict[str, MultiLanguage]:
    """`{field_name: translated}` for every field whose type names itself — an enum with
    `translations()`. Once per class: the annotations are resolved here, and a change event
    asks for the labels at every write."""
    return {
        name: named
        for name, annotation in annotations_of(declared).items()
        if (named := type_translations(annotation))
    }


def field_translations(declared: type, key: str) -> dict[str, MultiLanguage]:
    """`{field_name: translated}` for every field of `declared` that carries
    `field(metadata={key: translated})` — empty for a class that is not a dataclass, or that
    declared none. `key` is `"label"` or `"help"`; read once per class, alongside the rest of
    the definition, never per instance.

    A field that declares no `label` is called what its type calls itself: a category named once,
    in its enum, is named the same in every aggregate that uses it. The field's own `label` wins.

        # class Ticket: title = field(metadata={"label": {"default": "Title"}});
        #               priority: Priority — whose translations() name it "Priority"
        field_translations(Ticket, "label")
            ->  {"priority": {"default": "Priority", "es": "Prioridad"},
                 "title": {"default": "Title"}}
        field_translations(Ticket, "help")   ->  {}    # no field declared one
        field_translations(dict, "label")    ->  {}    # not a dataclass

    Only `label` falls back on the type's name; `help` is what the fields declared, alone.
    """
    if not dataclasses.is_dataclass(declared):
        return {}
    declared_here = {
        one.name: MultiLanguage(one.metadata[key])
        for one in dataclasses.fields(declared)
        if key in one.metadata
    }
    if key != "label":
        return declared_here
    return {**_labels_of_types(declared), **declared_here}


def collection_class(annotation: Any) -> type | None:
    """The `EntityCollection` class an annotation declares, optional stripped — `None` when it
    declares none.

        collection_class(EntityCollection[Line])   ->  EntityCollection
        collection_class(Lines)                    ->  Lines     # class Lines(EntityCollection[Line])
        collection_class(list[Line])               ->  None
    """
    from sincpro_framework.ddd.entity.entity_collection import EntityCollection

    base = without_optional(annotation)
    declared = get_origin(base) or base
    if isinstance(declared, type) and issubclass(declared, EntityCollection):
        return declared
    return None


def records_class(annotation: Any) -> tuple[type | None, bool]:
    """The record class a list of records names, and whether the annotation names several —
    `list[Line]` or `EntityCollection[Line]` alike.

        records_class(list[Line])               ->  (Line, True)
        records_class(EntityCollection[Line])   ->  (Line, True)
        records_class(Lines)                    ->  (Line, True)
        records_class(Line | None)              ->  (Line, False)
    """
    base = without_optional(annotation)
    collection = collection_class(base)
    if collection is not None:
        members = get_args(base)
        held = members[0] if members else collection.holds()  # type: ignore[attr-defined]
        return (held if isinstance(held, type) else None), True
    if get_origin(base) is list:
        members = get_args(base)
        return (members[0] if members and isinstance(members[0], type) else None), True
    return (base if isinstance(base, type) else None), False


def related_class(annotation: Any) -> tuple[type | None, bool]:
    """The class an annotation points at, and whether it names several of them.

        related_class(list[Run])         ->  (Run, True)
        related_class(Shelf | None)      ->  (Shelf, False)
        related_class(str)               ->  (str, False)     # a plain type is still a class
        related_class(dict[str, str])    ->  (None, False)
        related_class(set[Run])          ->  (None, False)
        related_class(EntityCollection[Run])  ->  (Run, True)   # the recommended to-many

    Context: a `list` or an `EntityCollection` names several; a set or a tuple of records is not
    a relation here.
    """
    base = without_optional(annotation)
    if collection_class(base) is not None or get_origin(base) is list:
        return records_class(base)
    return (base if isinstance(base, type) else None), False


def logical_type(annotation: Any) -> FieldType:
    """What a Python annotation means as a column type.

        in  int              →  out  FieldType.INTEGER
        in  list[str]        →  out  FieldType.TEXT_LIST
        in  dict[str, str]   →  out  FieldType.TRANSLATED  a text in several languages
        in  ByTenant[Decimal]  →  out  FieldType.NUMBER    as each tenant's value is
        in  SomeOddClass     →  out  FieldType.UNKNOWN     nothing is offered over it

    Read from the annotation and not the column, because `column_names` is `Text` on disk and
    `list[str]` in the model — and only the second admits `contains`.

    1. The optional stripped: `int | None` is read as `int`; a value per tenant as the value
       each tenant has (`ByTenant[Decimal]` as `Decimal`).
    2. A list: `TEXT_LIST` when it holds `str`, else `UNKNOWN`.
    3. `dict[str, str]`: `TRANSLATED`.
    4. An enum: as the primitive it is — a `StrEnum` text, an `IntEnum` integer — and
       `UNKNOWN` when it is neither.
    5. A value object: as the primitive it subclasses (`Email` is text).
    6. A key (`EntityID[Project]`, `EntityKey[Partner, int]`): as what it holds, whoever's it is;
       a list of text keys (`list[EntityID[MoveLine]]`) as `TEXT_LIST`.
    Final: the primitive's type by `LOGICAL_TYPES` — `UNKNOWN` for any other class.
    """
    per_tenant = by_tenant_value(annotation)
    if per_tenant is not None:
        return logical_type(per_tenant)
    base = without_optional(annotation)
    key = key_of(base)
    if key is not None and key.many:
        return FieldType.TEXT_LIST if key.held is str else FieldType.UNKNOWN
    if key is not None:
        return LOGICAL_TYPES[key.held]
    if get_origin(base) is list:
        members = get_args(base)
        return FieldType.TEXT_LIST if members and members[0] is str else FieldType.UNKNOWN
    if get_origin(base) is dict and get_args(base) == (str, str):
        # A text in several languages, `{"default": …, "es": …}`, stored through
        # `TranslatedText`: searched in every language at once, never ordered.
        return FieldType.TRANSLATED
    if isinstance(base, type) and issubclass(base, Enum):
        # An enum is filtered as what its members are — a `StrEnum` as text, an `IntEnum`
        # as integers — and its members become the field's `choices`.
        for primitive in (str, int):
            if issubclass(base, primitive):
                return LOGICAL_TYPES[primitive]
        return FieldType.UNKNOWN
    if isinstance(base, type) and base not in LOGICAL_TYPES:
        # A value object is a subclass of its primitive — an `Email` a `str`, a `Discount` a
        # `Decimal` — and is filtered as the primitive it is.
        for ancestor in base.__mro__[1:]:
            if ancestor in LOGICAL_TYPES:
                return LOGICAL_TYPES[ancestor]
    return LOGICAL_TYPES.get(base, FieldType.UNKNOWN)


class FieldMeta(DataTransferObject):
    """The definition of one field as a client needs it: its type, what it may be asked, how a
    form shows it and, for a relation or a value object, what is on the other side.

        describe(Dataset).fields["row_count"]
        ->  FieldMeta(type=INTEGER, nullable=False, sortable=True, ops=(=, !=, >, …))

    Derived, never declared — built by `for_column`, `for_relation` or `for_embedded` from
    what the reader knows. It also reads a condition's value as its type (`read`), which is
    why the rules of a field live with its definition and not with whoever asks.
    """

    type: FieldType
    nullable: bool

    choices: list[Any] = []
    """The values an enum field may hold — what a select is built from."""
    choice_labels: dict[str, MultiLanguage] = {}
    """What each of `choices` is called, keyed by the value as text — the enum's
    `choice_translations()`. Empty when the enum names none; a value missing here has no label."""

    exact: bool = False
    """A decimal: a condition's value is read as a `Decimal` and compared exactly, so `"0.1"`
    finds `Decimal("0.10")` — a float would not."""

    label: MultiLanguage = MultiLanguage()
    """This field's own name, for a screen — `field(metadata={"label": {"default": "Title"}})`
    on the dataclass. Empty when the field declared none."""
    help: MultiLanguage = MultiLanguage()
    """What this field is for, longer than the label — `field(metadata={"help": {...}})`.
    Empty when the field declared none."""

    readonly: bool = False
    """A form shows it read-only. A hint: nothing refuses a write to it."""
    required: bool = False
    """A form asks for it. A hint: nothing refuses a save without it."""
    default: Any = None
    """What a form for a new record starts with: the dataclass default, as JSON. `None` when
    the field has none, or builds it each time (`default_factory`)."""
    readonly_when: Expression | None = None
    """While this holds over the record, a form shows the field read-only. A hint."""
    required_when: Expression | None = None
    """While this holds over the record, a form asks for the field. A hint."""
    visible_when: Expression | None = None
    """A form shows the field only while this holds over the record. A hint."""
    total: MeasureFunction | None = None
    """The function a list folds this field with at its foot — one of `aggregates`, as the
    entity's `presentation` declared it (`totals`). `None`: nothing is added up. A hint."""

    sortable: bool
    """False for a list or a translation, which no order reads. A nullable column is sortable:
    NULL has a place in the order (first ascending, last descending) and the keyset walks it."""

    groupable: bool = False
    """Whether a grouping may split by this field (`GroupingLevel(field=…)`): a scalar that is not a list
    or a translation. A date is grouped by a grain or by a part, which the level says."""
    aggregates: tuple[MeasureFunction, ...] = ()
    """The functions this field can be folded with (`Measure(function=…, field=…)`), by its type.
    A client offers exactly these and never carries the table."""
    computed: bool = False
    """The field is computed (`computed(sql=…)`), not a column: it is read-only and is filtered,
    ordered and grouped like one."""
    owner: str | None = None
    """The extension that adds this field, by class name (`MoveDelivery`); `None` for a field the
    entity has itself. An extension's field may be absent on a record that has no extension, so
    it is nullable, and an absent value sorts where NULL does."""

    ops: tuple[Operator, ...]
    """Included although derivable from `type`, so a consumer never has to carry the table."""
    many: bool = False
    """Several of them: a `one2many`, a `many2many`, or a list of embedded values."""
    relation: str | None = None
    """The aggregate on the other side, by name: `Run` for `Dataset.runs`. What Odoo's
    `fields_get` calls `relation`. On a relational field the field holds its records; on a key
    (`EntityID[Run]`) it holds a text or a number that names one — `type` says which. Another
    context's is named with its context (`tenancy.Tenant`)."""
    identified_by: str | None = None
    """For a relational field, the column that identifies the relation: this aggregate's own
    column for a `many2one` (`Run.dataset` by `Run.dataset_id`), the related aggregate's for a
    `one2many` (`Dataset.runs` by `Run.dataset_id`), Odoo's `relation_field`. A client filters
    by it without expanding anything. `None` when nothing said how the relation resolves."""
    parent_field: str | None = None
    """The field read on THIS side to match the relation, with `related_field` the one read on
    the other. The pair says outright what `identified_by` leaves to a convention that depends
    on the cardinality, and a relation matched on two fields that are neither an identity can
    only be read here."""
    related_field: str | None = None
    """The field read on the OTHER side — see `parent_field`.

    A relation's own scope is deliberately absent from all of this, and not by omission: the
    scope is not a filter laid over the relation, it is part of what the relation means.
    `Invoice.lines` is this invoice's lines as the mapper defines them, and that a voided one
    is not among them is a fact of the model rather than a caveat to disclose."""

    widget: str = ""
    """What a screen shows the field with: the `Widget` its type gives — a text, a date, a
    select for choices, lines for a to-many — or the one `presentation(widgets=…)` names, any
    name a screen registers. A hint, as every hint here."""

    affects: list[str] = []
    """The computed fields a change of this one recomputes, in the order they run: a client asks
    the server for a preview when a change affects something (`@compute` dependencies)."""

    judged_by: list[str] = []
    """The rules (`@check`) a change of this one is judged by: a client asks for a preview to be
    warned of them while the form is edited."""

    computes: dict[str, Any] | None = None
    """What the field's computation returns, written down when the language can say it — `+`,
    `-`, `*` over the record's own fields and a sum over the records it holds — so a client
    computes it offline as the server does (`Formulas`). `None`: the server computes it.

        {"op": "*", "args": [{"$": "field", "name": "qty"}, {"$": "field", "name": "price"}]}
    """

    holds: Expression | None = None
    """What the field's value holds, when its type is a value object that says so
    (`ValueObject(…, holds=lambda v: 0 <= v <= 30)`): an expression over `value`, which a client
    checks offline as the server checks it on every construction. `None`: nothing declared."""

    reference: bool = False
    """A to-many whose records are other aggregates, read a page at a time and never written
    through this one: a foreign key declared `owned=False`, or what another context answers. A client lists and searches them — «at least 1000» is a fine
    answer for one — and never offers them as lines to edit with the record. `False` for the
    parts a record holds and saves whole (`list[Line]`), the pairs a many-to-many writes, and
    every to-one."""
    navigable: bool = False
    """Whether a filter may cross this relation (`Through`): some related record answers a
    selection. A relation the store keeps — a foreign key, a many-to-many, records held in memory —
    is navigable; one brought by a resolver, a bus or over HTTP is not, and a filter through it is
    dropped as `not_navigable`."""
    definition: "Meta | None" = None
    """The shape of the other side: always for an embedded value, and for a relational field
    once it was expanded, cut by the same mask."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def kind(self) -> Literal["scalar", "embedded", "relation"]:
        """The coarse answer to «what is this name», before the finer `type`: a value in the
        row, a value object inside the row, or another aggregate to bring. Travels with the
        definition so a client branches on one word.

            describe(Work).fields["author"].kind      ->  "relation"    # MANY2ONE
            describe(Work).fields["size"].kind        ->  "embedded"
            describe(Work).fields["title"].kind       ->  "scalar"      # TEXT

        Every type that is neither relational nor embedded is a scalar.
        """
        if self.type.is_relational:
            return "relation"
        if self.type is FieldType.EMBEDDED:
            return "embedded"
        return "scalar"

    @classmethod
    def for_relation(
        cls,
        logical: FieldType,
        relation: str,
        identified_by: str | None,
        nullable: bool = False,
        parent_field: str | None = None,
        related_field: str | None = None,
        navigable: bool = False,
        reference: bool = False,
        groupable: bool = False,
    ) -> "FieldMeta":
        """A field that points at another aggregate. Nothing to filter or order by directly:
        the key it hangs on is a scalar field of its own, and that one takes the operators; a
        filter crosses it (`Through`) when it is `navigable`; a grouping splits by the record it
        points at — and by its fields, `customer.country` — when the store says it is
        `groupable`: a to-one it can join."""
        return cls(
            type=logical,
            nullable=nullable,
            sortable=False,
            ops=(),
            many=logical is not FieldType.MANY2ONE,
            relation=relation,
            identified_by=identified_by,
            parent_field=parent_field,
            related_field=related_field,
            navigable=navigable,
            reference=reference and logical is not FieldType.MANY2ONE,
            groupable=groupable and logical is FieldType.MANY2ONE,
        )

    @classmethod
    def for_embedded(cls, definition: "Meta", many: bool, nullable: bool) -> "FieldMeta":
        """A value object inside the row: its shape travels, nothing about it is queried."""
        return cls(
            type=FieldType.EMBEDDED,
            nullable=nullable,
            sortable=False,
            ops=(),
            many=many,
            definition=definition,
        )

    @classmethod
    def for_column(
        cls,
        logical: FieldType,
        nullable: bool,
        members: list[Any] | None = None,
        exact: bool = False,
        choice_labels: dict[str, MultiLanguage] | None = None,
    ) -> "FieldMeta":
        """The definition of one column, from what the reader knows about it.

            in      INTEGER, nullable=False   →  sortable, every comparable operator
            in      TEXT, nullable=True       →  sortable (NULL first, then last), `is null` offered too

        1. Offer the operators its type takes, plus `is_null` when it may be absent.
        2. List the values of an enum as its choices, with what each is called.
        3. Final: sortable unless it is a list or a translation — there is no order over a JSON
           value a cursor could page through. A nullable column sorts too: NULL goes first
           ascending and last descending, and the keyset compares it that way.
        """
        unsortable = (FieldType.TEXT_LIST, FieldType.TRANSLATED)
        return cls(
            type=logical,
            nullable=nullable,
            choices=list(members or []),
            choice_labels=dict(choice_labels or {}),
            exact=exact,
            sortable=logical not in unsortable,
            groupable=logical in AGGREGATES_BY_TYPE,
            aggregates=AGGREGATES_BY_TYPE.get(logical, ()),
            ops=OPERATORS_BY_TYPE[logical] + ((IS_NULL,) if nullable else ()),
        )

    def accepts(self, operator: Operator) -> bool:
        """Whether this field takes that question.

        >>> describe(Dataset).field("row_count").accepts(Operator.GT)
        True
        >>> describe(Dataset).field("row_count").accepts(Operator.LIKE)
        False
        """
        return operator in self.ops

    def _value(self, raw: Any, timezone: tzinfo = UTC) -> Any:
        """One raw value read as this field holds it.

            exact field, "0.10"   ->  Decimal("0.10")      never through a float
            INTEGER, "1000"       ->  1000

        1. A decimal field reads text and numbers (not booleans) as a `Decimal` from their
           text, so `0.1` stays `0.1` — a failure is `Unreadable`.
        2. Final: anything else is read by the type (`FieldType.read`).
        """
        if self.exact and isinstance(raw, (str, int, float)) and not isinstance(raw, bool):
            try:
                return Decimal(str(raw))
            except ArithmeticError as error:
                raise exceptions.Unreadable(f"{raw!r} is not a decimal") from error
        return self.type.read(raw, timezone)

    def read(self, condition: Condition, timezone: tzinfo = UTC) -> Condition:
        """Context: the same condition with its value in the type this column compares against.

            row_count.read(Condition(field="row_count", value="1000", operator=Operator.GT))
                ->  Condition(field='row_count', value=1000, operator=<Operator.GT: '>'>)
            row_count.read(Condition(field="row_count", value="5", operator=Operator.IN))
                ->  Condition(field='row_count', value=[5], operator=<Operator.IN: 'in'>)
            row_count.read(Condition(..., value="1000", operator=Operator.BETWEEN))
                ->  Unreadable: 'between' compares against two bounds; got '1000'

        1. `is_null` is the exception: its value is the question asked, not the field's type.
        2. `between` reads both of its two bounds — anything but a pair is `Unreadable`.
        3. A multi-valued operator reads every member; one value alone is a list of one.
        4. A list of texts: `eq` and `ne` take the list as it came; `contains` asks about one
           member, so its value is a member's type.
        Final: any other condition has its value read as the field's type (`_value`).
        """
        if condition.operator is Operator.IS_NULL:
            return condition.model_copy(
                update={"value": FieldType.BOOLEAN.read(condition.value)}
            )

        if condition.operator is Operator.BETWEEN:
            given = condition.value
            if not isinstance(given, list) or len(given) != 2:
                raise exceptions.Unreadable(
                    f"'between' compares against two bounds; got {condition.value!r}"
                )
            return condition.model_copy(
                update={"value": [self._value(one, timezone) for one in given]}
            )

        if condition.operator in MULTI_VALUED:
            given = (
                condition.value if isinstance(condition.value, list) else [condition.value]
            )
            return condition.model_copy(
                update={"value": [self._value(one, timezone) for one in given]}
            )

        if self.type is FieldType.TEXT_LIST:
            # `contains` asks about one member, so its value is a member's type; `eq` and `ne`
            # ask about the whole list and take it as it came.
            if condition.operator in (Operator.EQ, Operator.NE):
                return condition
            return condition.model_copy(
                update={"value": FieldType.TEXT.read(condition.value)}
            )

        return condition.model_copy(update={"value": self._value(condition.value, timezone)})


def ambient_resolution() -> ResolutionContext:
    """What a dynamic value reads when nobody gave it a resolution: this moment, and the server's
    own context — its `timezone` (an IANA name, UTC without one) and `week_starts_on`.

        # inside bus.context({"timezone": "America/La_Paz", "week_starts_on": 6})
        ambient_resolution()
            ->  ResolutionContext(now=<now, UTC>, timezone=ZoneInfo("America/La_Paz"),
                                  week_starts_on=6, context=<the context>)
        # {"timezone": "La Paz"}  ->  raises ProgrammingError("the context's timezone ...")

    A timezone that is not an IANA name is the server's wiring mistake, not the caller's.
    """
    context = use_context()
    zone = context.get(ContextKey.TIMEZONE, "UTC")
    try:
        timezone = ZoneInfo(zone)
    except ZoneInfoNotFoundError as error:
        raise exceptions.ProgrammingError(
            f"the context's timezone {zone!r} is not a timezone name"
        ) from error
    return ResolutionContext(
        now=datetime.now(UTC),
        timezone=timezone,
        week_starts_on=context.get(ContextKey.WEEK_STARTS_ON, 0),
        context=context,
    )


class Meta(DataTransferObject):
    """What a caller is told about an aggregate: one map of fields, scalar, embedded and
    relational alike, each saying with `type` which it is. The shape of Odoo's `fields_get`.
    """

    aggregate: str
    identity: str
    default_order: str
    """The list order when a criteria names none: the entity's `DEFAULT_ORDER`, or newest
    identity first for a class that answers none."""
    get_id: str = ""
    """The field `Get` and `GetMany` find a record by (`DEFAULT_GET_ID`); the identity unless the
    entity names a natural key. Empty for a value object."""
    display: str = ""
    """The field shown beside the identity: what a select lists and a reference carries
    (`DEFAULT_DISPLAY`). Empty when the aggregate names none."""
    search: Criteria | None = None
    """How a typed text finds a record (`DEFAULT_LITERAL_SEARCH`): a template whose `where`
    holds `TEXT`, which a client fills as `matching` does. `None` when nothing is searched."""
    detail: Criteria | None = None
    """What one record brings when nobody asks otherwise (`DEFAULT_READING`). `detail_of`
    answers it; `None` is every scalar and no relation."""
    fields: dict[str, FieldMeta]
    name: MultiLanguage
    """The aggregate's own name, exactly as the class's `translations()` answered it. A
    field's own label/help live on `fields[name].label`/`.help`, not here."""
    resolvers: list[ResolverMeta] = Field(default_factory=lambda: list(RESOLVERS))
    """The dynamic values a condition's value may be (`today`, `context`, …): what a filter builder
    offers beside a literal."""
    _related: Callable[[str], "Meta | None"] | None = PrivateAttr(default=None)
    """How the store that described this aggregate describes the aggregate a relation points at,
    by the relation's name — what a filter crossing it (`Through`) is checked against."""
    _entity: type | None = PrivateAttr(default=None)
    """The class described — what the field access of the execution in play is asked about;
    `None` for a statement's rows, which no access names."""

    def with_related(self, related: Callable[[str], "Meta | None"]) -> "Meta":
        """This description, able to check a filter that crosses a relation: `related` answers
        the description of what a relation points at, by its name."""
        self._related = related
        return self

    def of_entity(self, entity: type) -> "Meta":
        """This description, as the description of `entity`: what an export writes of it is held
        to the field access of the execution in play (`unreadable_fields`)."""
        self._entity = entity
        return self

    def unreadable_fields(self) -> frozenset[str]:
        """The fields the execution in play may not read — `FieldAccess` asked about the class
        described; none for a statement's rows."""
        if self._entity is None:
            return frozenset()
        return FieldAccess.current().unreadable(self._entity)

    @property
    def relations(self) -> dict[str, FieldMeta]:
        """The relational fields alone, a view over `fields`: what may be expanded.

        >>> set(describe(Dataset).relations)
        {'runs', 'producer'}
        """
        return {
            name: field for name, field in self.fields.items() if field.type.is_relational
        }

    def _accepted_condition(
        self, condition: Condition, timezone: tzinfo = UTC
    ) -> tuple[Condition | None, Dropped | None]:
        """One condition, accepted and read — or dropped with the reason.

            in      Condition(row_count, "1000", GT)
            out     (Condition(row_count, 1000, GT), None)          it fits
            or      (None, Dropped(field='gone', reason='unknown_field'))

        Three things can be wrong and they are not the same: an unknown field, an operator the
        type does not take, and a value that will not read. A column compared with another
        (`FromField`) needs the other to exist, to be of the same type, and a comparing operator.
        """
        field = self.fields.get(condition.field)
        if field is None:
            return None, Dropped(field=condition.field, reason="unknown_field")

        if not field.accepts(condition.operator):
            return None, Dropped(field=condition.field, reason="unsupported_operator")

        if isinstance(condition.value, FromField):
            other = self.fields.get(condition.value.name)
            if other is None:
                return None, Dropped(field=condition.value.name, reason="unknown_field")
            if condition.operator not in SAME_ROW or other.type is not field.type:
                return None, Dropped(field=condition.field, reason="bad_value")
            return condition, None

        try:
            return field.read(condition, timezone), None
        except exceptions.Unreadable:
            return None, Dropped(field=condition.field, reason="bad_value")

    def field(self, name: str) -> FieldMeta:
        """The field, or a refusal naming it. For the callers that cannot go on without one.

        >>> describe(Dataset).field("row_count").type
        <FieldType.INTEGER: 'integer'>
        >>> describe(Dataset).field("nope")
        InvalidCriteria: 'nope': no such field on dataset
        """
        found = self.fields.get(name)
        if found is None:
            raise exceptions.InvalidCriteria(f"'{name}': no such field on {self.aggregate}")
        return found

    def orderable(self, name: str) -> FieldMeta:
        """The field, if a page may be ordered by it.

        in  "registered_at"  →  out  FieldMeta(...)
        in  "produced_by"    →  out  FieldMeta(...)    nullable: NULL first ascending, last descending
        in  "tags"           →  out  InvalidCriteria   a list has no order
        in  "nope"           →  out  InvalidCriteria   no such field
        """
        found = self.field(name)
        if not found.sortable:
            raise exceptions.InvalidCriteria(
                f"cannot order by '{name}': a list, a translation, a relation or an embedded "
                "value has no order to page by"
            )
        return found

    def ordering(self, asked: tuple[Sort, ...]) -> tuple[Sort, ...]:
        """The ordering a page actually uses: what was asked, or this model's default order, with
        the identity as the last tiebreaker. Every store reads a page by this one rule, so a cursor
        names the same row in memory, in SQL and over a statement.

            in      (Sort(row_count, desc),)        out  (row_count desc, dataset_id desc)
            in      ()                              out  (dataset_id desc,)    the default order
            in      (Sort(tags, asc),)              out  InvalidCriteria       a list has no order

        1. The asked sorts, else the default order; each one has to be orderable.
        2. A keyset needs a total order or rows repeat across pages, so the identity is appended
           unless already there — in the leading sort's direction, so a composite index on
           `(column, identity)` serves the whole ordering.
        """
        sorts = asked or Sort.parse(self.default_order)
        for sort in sorts:
            self.orderable(sort.field)
        if any(sort.field == self.identity for sort in sorts):
            return sorts
        return sorts + (Sort(field=self.identity, descending=sorts[0].descending),)

    def accept_specification(
        self, specification: Specification | None
    ) -> tuple[Specification | None, list[Dropped]]:
        """The part of a specification this model can answer, and what it could not.

            in      {"name": {}, "legacy_flag": {}}
            out     ({"name": {}}, [Dropped(legacy_flag, 'unknown_field')])

            in      {"legacy_flag": {}}       nothing survives
            out     ({}, [ … ])               the identity alone, NOT everything

            in      nothing asked
            out     left alone: the whole record

        A field is accepted when the model has it, as a column or as a relation, and dropped
        and named when it does not. Which of the two it is never reaches the caller: telling
        them apart is this object's job, which is why a specification has one bucket and not
        two.
        """
        if specification is None:
            return None, []

        dropped: list[Dropped] = []
        accepted = {}
        for name, criteria in specification.root.items():
            if name in self.fields:
                accepted[name] = criteria
            else:
                dropped.append(Dropped(field=name, reason="unknown_field"))
        return Specification(accepted), dropped

    def masked(self, specification: Specification) -> list[str]:
        """The names a specification selects besides the identity.

            in      {"code": {}, "name": {}}    →  out  ["code", "name"]
            in      {}                          →  out  ["name"]      the display, when named

        An empty specification is a reference: the identity and the display travel together.
        """
        named = specification.named
        if not named and self.display:
            return [self.display]
        return named

    def only(self, specification: Specification | None) -> "Meta":
        """This definition as the masked payload will look: the same shape, narrowed.

            in      {"name": {}}        →  out  fields={identity, name}
            in      {}                  →  out  fields={identity, display}
            in      nothing asked       →  out  every scalar and embedded field, no relation
            in      {"size": {"specification": {"width": {}}}}
                                        →  out  the embedded shape cut to {width}, identity included

        **This is what makes the mask one mask.** A client that asked for three fields gets
        three in the payload AND three in the definition, so its filter builder and its column
        menu cannot offer what it was not given.

        The identity always stays: a record whose id did not travel cannot be opened,
        refreshed or cached, so masking it away makes the rest useless.

        1. Nothing asked: every field but the relations — a relation is brought only when
           asked for by name.
        2. Else the names, the identity first and each once: the identity, then what the
           specification selects (`masked` — the display when it names none).
           2.1 A name this definition does not have is skipped.
           2.2 An embedded field whose node asks for a specification of its own has its
               definition cut by it, in turn.
        Final: a copy of this definition holding only those fields, in that order.
        """
        if specification is None:
            return self.model_copy(
                update={
                    "fields": {
                        name: field
                        for name, field in self.fields.items()
                        if not field.type.is_relational
                    }
                }
            )

        narrowed: dict[str, FieldMeta] = {}
        for name in dict.fromkeys([self.identity, *self.masked(specification)]):
            field = self.fields.get(name)
            if field is None:
                continue
            node = specification.root.get(name)
            if (
                field.type is FieldType.EMBEDDED
                and field.definition is not None
                and node is not None
                and node.specification is not None
            ):
                field = field.model_copy(
                    update={"definition": field.definition.only(node.specification)}
                )
            narrowed[name] = field
        return self.model_copy(update={"fields": narrowed})

    def accept(
        self, expression: Expression | None, resolution: ResolutionContext | None = None
    ) -> tuple[Expression | None, list[Dropped]]:
        """The part of a filter this model can answer, and the list of what it could not.

        Nothing raises for a condition it cannot use: it is dropped and reported, because a shared
        link outlives the schema it was written against and a dropped filter always widens.

        A dynamic value (`today`, the user) is read first, so everything downstream — the store,
        the SQL, the key of a cache — sees only what actually ran. Without a `resolution` it is
        built from this moment and the framework's own context.

            meta.accept(Condition(field="row_count", operator=Operator.GT, value="1000"))
                ->  (Condition(field='row_count', operator=<Operator.GT>, value=1000), [])
            meta.accept(Condition(field="gone", value="1"))
                ->  (None, [Dropped(field='gone', reason='unknown_field')])
            meta.accept(All([row_count > "1000", row_count > "lots"]))
                ->  (Condition(row_count > 1000),
                     [Dropped(field='row_count', reason='bad_value')])

        1. Dynamic values resolved — by `resolution`, or the ambient one when none is given.
        2. No resolution yet, and a plain date compared with a DATETIME field: the ambient
           one is taken anyway, so the date's midnight is read in the context's timezone.
        3. The timezone: the resolution's, else UTC.
        4. Each leaf through `_accepted_condition`:
           4.1 an unknown field — `unknown_field`; an operator its type does not take —
               `unsupported_operator`;
           4.2 another column (`FromField`): it must exist, be of the same type and be
               compared by a same-row operator — else `bad_value`;
           4.3 else its value read as the field's type — a value that will not read is
               `bad_value`.
        5. A `Through`: its relation known and navigable — else `unknown_field` or
           `not_navigable` —, its selection accepted by the related description, each loss
           named by its path (`lines.qty`); one whose selection lost everything is dropped.
        Final: the tree of what was accepted, a group that lost every part gone, and the
        drops.
        """
        if Resolution.has_dynamic_values(expression):
            resolution = resolution or ambient_resolution()
            expression = Resolution.resolve(expression, resolution)

        if (
            resolution is None
            and expression is not None
            and any(
                isinstance(leaf.value, date)
                and not isinstance(leaf.value, datetime)
                and (held := self.fields.get(leaf.field)) is not None
                and held.type is FieldType.DATETIME
                for leaf in expression.conditions()
            )
        ):
            resolution = ambient_resolution()
        timezone = resolution.timezone if resolution is not None else UTC

        dropped: list[Dropped] = []

        def accepted(condition: Condition) -> Condition | None:
            """One leaf through `_accepted_condition`: read, or `None` with its loss noted
            in `dropped`."""
            read, loss = self._accepted_condition(condition, timezone)
            if loss is not None:
                dropped.append(loss)
            return read

        def crossed(node: Through) -> Through | None:
            """A filter that crosses a relation, checked against what the relation points at:
            kept when the relation is navigable and the related description accepts its
            selection, each loss named by its path (`lines.qty`)."""
            held = self.fields.get(node.through)
            related = (
                self._related(node.through)
                if held is not None and held.navigable and self._related is not None
                else None
            )
            if related is None:
                reason = "unknown_field" if held is None else "not_navigable"
                dropped.append(Dropped(field=node.through, reason=reason))
                return None
            inner, losses = related.accept(node.selection, resolution)
            dropped.extend(
                Dropped(field=f"{node.through}.{one.field}", reason=one.reason)
                for one in losses
            )
            return (
                Through(through=node.through, selection=inner) if inner is not None else None
            )

        return (
            expression.mapped(accepted, crossed) if expression is not None else None
        ), dropped


TEXT_TYPES = frozenset({FieldType.TEXT, FieldType.TRANSLATED})


@dataclasses.dataclass(frozen=True)
class Presented:
    """What an entity answers about how it is read and shown, checked against the class: its
    `DEFAULT_*` class methods, and the form hints of its `presentation` with field names in
    place of lambdas.

        in      Account(DEFAULT_GET_ID=code, DEFAULT_ORDER=code, DEFAULT_DISPLAY=name)
        out     Presented(get_id="code", display="name", search=name like TEXT,
                          order=(Sort(code),), detail=None, …)
    """

    get_id: str = ""
    display: str = ""
    search: Criteria | None = None
    order: tuple[Sort, ...] = ()
    detail: Criteria | None = None
    readonly: frozenset[str] = frozenset()
    required: frozenset[str] = frozenset()
    readonly_when: dict[str, Expression] = dataclasses.field(default_factory=dict)
    required_when: dict[str, Expression] = dataclasses.field(default_factory=dict)
    visible_when: dict[str, Expression] = dataclasses.field(default_factory=dict)
    totals: dict[str, MeasureFunction] = dataclasses.field(default_factory=dict)
    widgets: dict[str, str] = dataclasses.field(default_factory=dict)


def _entries(answered: object) -> tuple[object, ...]:
    """What a declaration answered, as entries: a list, a tuple or one value alone.

    in      [a.code, a.name]    →  out  (a.code, a.name)
    in      a.code              →  out  (a.code,)
    """
    return tuple(answered) if isinstance(answered, (list, tuple)) else (answered,)


KEY_TYPES = frozenset({FieldType.TEXT, FieldType.INTEGER, FieldType.UUID})
"""What a field `Get` finds a record by may hold: a value a person or a URL names it with."""


def _get_id_checked(owner: str, answered: object, annotations: dict[str, Any]) -> str:
    """`DEFAULT_GET_ID`: a text, integer or uuid field of the entity's own."""
    if not isinstance(answered, str) or answered not in annotations:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_GET_ID answers {answered!r}, which is not a field of {owner}"
        )
    kind = logical_type(annotations[answered])
    if kind not in KEY_TYPES:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_GET_ID answers {answered}, a {kind} field: a record is found by "
            f"a text, integer or uuid field"
        )
    return answered


def _display_checked(owner: str, answered: object, annotations: dict[str, Any]) -> str:
    """`DEFAULT_DISPLAY`: empty, or a field that is neither a relation nor embedded."""
    if answered == "":
        return ""
    if not isinstance(answered, str) or answered not in annotations:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_DISPLAY answers {answered!r}, which is not a field of {owner}"
        )
    kind = logical_type(annotations[answered])
    if kind.is_relational or kind in (FieldType.EMBEDDED, FieldType.UNKNOWN):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_DISPLAY answers {answered}, a {kind} field: what is shown beside "
            f"the identity is a value of the record itself"
        )
    return answered


def _order_checked(
    owner: str, answered: object, annotations: dict[str, Any]
) -> tuple[Sort, ...]:
    """`DEFAULT_ORDER`: `Sort`s over fields of the entity."""
    entries = tuple(answered) if isinstance(answered, (list, tuple)) else (answered,)
    for entry in entries:
        if not isinstance(entry, Sort):
            raise exceptions.ProgrammingError(
                f'{owner}.DEFAULT_ORDER answers Sort, as in (Sort(field="code"),); '
                f"it was given {entry!r}"
            )
        if entry.field not in annotations:
            raise exceptions.ProgrammingError(
                f"{owner}.DEFAULT_ORDER orders by {entry.field}, which is not a field of {owner}"
            )
    return cast(tuple[Sort, ...], entries)


def _reading_checked(
    owner: str, answered: object, annotations: dict[str, Any]
) -> Criteria | None:
    """`DEFAULT_READING`: a `Specification` naming fields of the entity, as the criteria a read
    starts from; `None` is every scalar and no relation.

    Only the first level is checked here: below it a node names the related entity's fields,
    which a store answers or reports as dropped (rule 7 of the specification).
    """
    if answered is None:
        return None
    if not isinstance(answered, Specification):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_READING answers a Specification — what of each record, never "
            f"which records —; it was given {type(answered).__name__}"
        )
    unknown = sorted(set(answered.root) - set(annotations))
    if unknown:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_READING names {', '.join(unknown)}, "
            f"which {'is' if len(unknown) == 1 else 'are'} not a field of {owner}"
        )
    return Criteria(specification=answered)


def _search_checked(
    owner: str, answered: object, annotations: dict[str, Any]
) -> Criteria | None:
    """`DEFAULT_LITERAL_SEARCH`: a template with only a `where`, holding `TEXT` at least once,
    each condition on a field that can answer its operator.

    A prefix asks a text; containment asks a text or a translated text. Anything else would be
    dropped by the store and widen the search, so it is refused here.
    """
    if answered is None:
        return None
    if not isinstance(answered, Criteria):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_LITERAL_SEARCH answers a Criteria whose where holds TEXT; "
            f"it was given {type(answered).__name__}"
        )
    extra = sorted(answered.model_fields_set - {"selection"})
    if extra:
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_LITERAL_SEARCH sets {', '.join(extra)}: a template is a where "
            f"alone — the page, the order and what each record brings are the read's own"
        )
    conditions = answered.selection.conditions() if answered.selection is not None else []
    if not any(one.holds_text() for one in conditions):
        raise exceptions.ProgrammingError(
            f"{owner}.DEFAULT_LITERAL_SEARCH never uses TEXT: a template says where the typed "
            f'text goes, as in Condition(field="name", operator=Operator.LIKE, value=TEXT)'
        )
    for one in conditions:
        if one.field not in annotations:
            raise exceptions.ProgrammingError(
                f"{owner}.DEFAULT_LITERAL_SEARCH searches {one.field}, "
                f"which is not a field of {owner}"
            )
        if not one.holds_text():
            continue
        kind = logical_type(annotations[one.field])
        if (one.operator is Operator.STARTS_WITH and kind is not FieldType.TEXT) or (
            one.operator is Operator.LIKE and kind not in TEXT_TYPES
        ):
            raise exceptions.ProgrammingError(
                f"{owner}.DEFAULT_LITERAL_SEARCH searches {one.field} by "
                f"{one.operator.value}, which a {kind} field cannot answer"
            )
    return answered


def _run_part(
    written: Callable[[Any], object], node: ast.Lambda, part: ast.expr, fields: Any
) -> Any:
    """One part of a lambda run alone over `fields` — a condition built with `Condition.on`,
    `All`… beside others written as Python — in the lambda's own scope."""
    alone = ast.Expression(body=ast.Lambda(args=node.args, body=part))
    ast.fix_missing_locations(ast.copy_location(alone.body, node))
    closure = inspect.getclosurevars(written)
    scope = {**closure.builtins, **closure.globals, **closure.nonlocals}
    return eval(compile(alone, written.__code__.co_filename, "eval"), scope)(fields)


def _whens(written: Callable[[Any], object], fields: Any) -> object:
    """What a `*_when` lambda answers: run over `fields` when its conditions are built
    (`Condition.on(a.state, …)`, `All`…); read from its syntax tree when one is written as Python
    (`a.state != State.DRAFT`), which cannot be run over field names.

        lambda a: When(Condition.on(a.state, Operator.NE, State.DRAFT), a.partner_id)   run
        lambda a: When(a.state != State.DRAFT, a.partner_id)                           read

    1. The lambda's `When(…)` calls — the body itself, or the items of a list or a tuple; a body
       of another shape, or no source to read, is run as it always was.
    2. Every condition built with a call: run.
    3. Otherwise each `When` read: a condition written as Python compiled (`read_inside`), a built
       one run alone over `fields`; each field it covers read as its name.
    """
    try:
        node, _ = Predicates.lambda_of(written)
    except exceptions.ProgrammingError:
        return written(fields)
    body = node.body
    items = list(body.elts) if isinstance(body, (ast.List, ast.Tuple)) else [body]
    calls = [
        one
        for one in items
        if isinstance(one, ast.Call)
        and isinstance(one.func, ast.Name)
        and one.func.id == "When"
    ]
    if (
        not calls
        or len(calls) != len(items)
        or all(isinstance(call.args[0], ast.Call) for call in calls)
    ):
        return written(fields)
    root = node.args.args[0].arg
    read: list[When] = []
    for call in calls:
        first = call.args[0]
        condition = (
            _run_part(written, node, first, fields)
            if isinstance(first, ast.Call)
            else Predicates.read_inside(written, first)
        )
        names: list[FieldRef] = []
        for covered in call.args[1:]:
            if not (
                isinstance(covered, ast.Attribute)
                and isinstance(covered.value, ast.Name)
                and covered.value.id == root
            ):
                raise exceptions.ProgrammingError(
                    f"`{ast.unparse(covered)}` is not a field of the entity: When covers fields "
                    f"read through it, as in When({root}.state != …, {root}.partner_id)"
                )
            names.append(FieldRef(covered.attr))
        read.append(When(condition, *names))
    return read


def _while(
    owner: str, answered: object, part: str, annotations: dict[str, Any]
) -> dict[str, Expression]:
    """Each field a `When` covers, with its condition. A field covered twice is covered while
    either holds. The condition is a criteria's own, over fields the entity has.

        [When(state = draft, a.partner_id), When(locked = true, a.partner_id, a.date)]
        ->  {"partner_id": Any([state = draft, locked = true]), "date": locked = true}

    1. Each entry must be a `When` whose condition is a `Condition`, `All`, `Any` or `Not` —
       anything else is refused with the spelling that works.
    2. Every field the condition asks about must be a field of the entity.
    3. Each covered field collects the conditions that cover it.
    Final: one condition per field — itself alone, or an `Any` of all of them.
    """
    covered: dict[str, list[Expression]] = {}
    for entry in _entries(answered):
        if not isinstance(entry, When):
            raise exceptions.ProgrammingError(
                f"{owner}.presentation {part} takes When, as in "
                f"lambda a: [When(a.state == State.DRAFT, a.partner_id)]; "
                f"it was given {entry!r}"
            )
        if not isinstance(entry.condition, Node):
            raise exceptions.ProgrammingError(
                f"{owner}.presentation {part} takes a condition written over the entity, as in "
                f"When(a.state == State.DRAFT, a.partner_id), or built (Condition, All, Any, "
                f"Not); it was given {entry.condition!r} — a condition written as Python needs "
                "the lambda's source to read"
            )
        for leaf in entry.condition.conditions():
            if leaf.field not in annotations:
                raise exceptions.ProgrammingError(
                    f"{owner}.presentation {part} asks about {leaf.field}, "
                    f"which is not a field of {owner}"
                )
        for one in entry.fields:
            covered.setdefault(
                field_name(one, "lambda a: When(..., a.partner_id)"), []
            ).append(entry.condition)
    return {
        name: conditions[0] if len(conditions) == 1 else Any_(any=conditions)
        for name, conditions in covered.items()
    }


def _named(answered: object, form: str) -> frozenset[str]:
    """The fields a lambda listed."""
    return frozenset(field_name(one, form) for one in _entries(answered))


def _totals_checked(owner: str, answered: object) -> dict[str, MeasureFunction]:
    """The function each field is added up with, by field name — refused here when it is no
    total at all, so a typo fails when the class is read.

        {i.amount: MeasureFunction.SUM, i.weight: "avg"}   ->  {"amount": SUM, "weight": AVG}
        {i.amount: "total"}        ->  ProgrammingError: adds up amount by 'total' …
        {i.rate: "percentile"}     ->  ProgrammingError: … a total takes no fraction
        [i.amount]                 ->  ProgrammingError: takes a mapping …

    1. A mapping of field to function, each field read through the entity.
    2. Each function a `MeasureFunction` that needs nothing but a column — `percentile` needs
       the fraction a total does not carry.
    Final: the totals; whether the field's type takes each one depends on how it is stored,
    so that is checked when the class is described (`hinted`).
    """
    if not isinstance(answered, Mapping):
        raise exceptions.ProgrammingError(
            f"{owner}.presentation totals takes a mapping of field to function, as in "
            f"lambda i: {{i.amount: MeasureFunction.SUM}}; it was given {answered!r}"
        )
    offered = [one for one in MeasureFunction if one is not MeasureFunction.PERCENTILE]
    totals: dict[str, MeasureFunction] = {}
    for one, function in answered.items():
        name = field_name(one, "lambda i: {i.amount: MeasureFunction.SUM}")
        if function not in offered:
            raise exceptions.ProgrammingError(
                f"{owner}.presentation adds up {name} by {function!r}; a total is one of "
                f"{', '.join(offered)} — a percentile takes a fraction a total does not carry"
            )
        totals[name] = MeasureFunction(function)
    return totals


def _widgets_checked(owner: str, answered: object) -> dict[str, str]:
    """The widget each field is shown with instead of its type's, by field name — any name a
    screen registers, a `Widget` or its own; refused when it is not a mapping or names nothing.

        {i.notes: Widget.TEXTAREA, i.signature: "signature-pad"}
            ->  {"notes": "textarea", "signature": "signature-pad"}
    """
    if not isinstance(answered, Mapping):
        raise exceptions.ProgrammingError(
            f"{owner}.presentation widgets takes a mapping of field to widget, as in "
            f"lambda i: {{i.notes: Widget.TEXTAREA}}; it was given {answered!r}"
        )
    widgets: dict[str, str] = {}
    for one, widget in answered.items():
        name = field_name(one, "lambda i: {i.notes: Widget.TEXTAREA}")
        if not isinstance(widget, str) or not widget:
            raise exceptions.ProgrammingError(
                f"{owner}.presentation shows {name} with {widget!r}; a widget is a name"
            )
        widgets[name] = str(widget)
    return widgets


def framework_fields(declared: type) -> frozenset[str]:
    """The fields a framework class declares — `Entity`'s, a mixin's: written by the framework,
    so a form shows them read-only. Found by the class that declares each one, never by name.

        framework_fields(Invoice)       # class Invoice(Entity)
            ->  frozenset({"id", "created_at", "updated_at", "version", "presentation"})
        framework_fields(Client)        # class Client(ArchivableMixin, Entity)
            ->  the same, plus "archived_at"

    Context: every annotation of a framework class counts, its class variables
    (`presentation`) included — a caller intersects with the fields it has.
    """
    found: set[str] = set()
    for owner in declared.__mro__:
        if owner.__module__.startswith("sincpro_framework."):
            found.update(inspect.get_annotations(owner))
    return frozenset(found)


def _required_by_structure(declared: type, system: frozenset[str]) -> frozenset[str]:
    """The fields a record cannot be built without: no default, no factory, not optional."""
    if not dataclasses.is_dataclass(declared):
        return frozenset()
    annotations = annotations_of(declared)
    return frozenset(
        one.name
        for one in dataclasses.fields(declared)
        if one.name not in system
        and one.name in annotations
        and one.default is dataclasses.MISSING
        and one.default_factory is dataclasses.MISSING
        and annotations[one.name] == without_optional(annotations[one.name])
    )


@dataclasses.dataclass(frozen=True)
class Computation:
    """One `@compute`, read: field names in place of lambdas, and the method by its name, so a
    subclass that overrides the method is the one called."""

    field: str
    depends: tuple[str, ...]
    method: str
    editable: bool


def declared_methods(declared: type, marker: str) -> dict[str, Any]:
    """The declarations a decorator left on the methods of a class and of its bases, by method
    name, bases first and each class in the order its methods are written.

        # Invoice: @compute on subtotal_of, then total_of; Refund(Invoice) overrides total_of
        declared_methods(Refund, COMPUTE)
            ->  {"subtotal_of": ComputeDeclaration(…), "total_of": ComputeDeclaration(…)}

    Context: a method a subclass overrides without the decorator keeps the declaration of the
    one it overrides — the subclass changes how, not what — and one it decorates again replaces
    it, in the place the first one had.
    """
    found: dict[str, Any] = {}
    for owner in reversed(declared.__mro__):
        for name, value in vars(owner).items():
            declaration = getattr(value, marker, None)
            if declaration is not None:
                found[name] = declaration
    return found


def _computation_order(owner: str, read: dict[str, Computation]) -> list[str]:
    """The computed fields, each after the computed fields it reads (Kahn, declaration order among
    the free ones). A cycle is refused, naming it.

        total ← (subtotal, discount) · subtotal ← (lines,)   ->  ["subtotal", "total"]

    1. For each computed field, the other computed fields it reads — what it waits for; a
       field read from outside the computations waits for nothing.
    2. A field that reads itself is refused.
    3. Round by round, every field waiting for nothing is placed and freed from the rest.
    Final: a round with nothing free is a cycle, refused naming every field still waiting.
    """
    waiting = {
        name: {one for one in computation.depends if one in read and one != name}
        for name, computation in read.items()
    }
    for name, computation in read.items():
        if name in computation.depends:
            raise exceptions.ProgrammingError(
                f"{owner}.{computation.method} computes {name} from itself"
            )
    ordered: list[str] = []
    while waiting:
        free = [name for name, needs in waiting.items() if not needs]
        if not free:
            cycle = " → ".join(sorted(waiting))
            raise exceptions.ProgrammingError(
                f"{owner}'s computations depend on each other in a cycle: {cycle}"
            )
        for name in free:
            ordered.append(name)
            del waiting[name]
        for needs in waiting.values():
            needs.difference_update(free)
    return ordered


@cache
def computations_of(declared: type) -> tuple[Computation, ...]:
    """The class's `@compute` methods, read once, checked against its fields and put in the
    order they have to run.

        # Invoice: total ← (subtotal, discount), subtotal ← (lines,)
        computations_of(Invoice)
            ->  (Computation(subtotal, (lines,), "subtotal_of", False),
                 Computation(total, (subtotal, discount), "total_of", False))
        computations_of(Box)    ->  ()     # computes nothing

    1. The declarations of the class and its bases (`declared_methods`); none computes nothing.
    2. Each lambda runs once over `Fields`; an unknown name is refused, naming the method.
    3. A field computed by two methods is refused: they would race for it.
    4. Ordered so a field is computed after every computed field it reads; among the free ones,
       the order they were declared in.
       4.1 A cycle has no order and is refused, naming the fields in it.
    Final: the computations, ready for `recompute`.
    """
    declarations = declared_methods(declared, COMPUTE)
    if not declarations:
        return ()
    owner = declared.__name__
    names = annotations_of(declared)
    read: dict[str, Computation] = {}
    for method, declaration in declarations.items():
        fields = Fields(owner, names, f"{method}'s @compute")
        name = field_name(declaration.field(fields), "@compute(lambda i: i.total, ...)")
        if name in read:
            raise exceptions.ProgrammingError(
                f"{owner}.{name} is computed twice, by {read[name].method} and {method}: "
                "one method computes a field"
            )
        depends = () if declaration.depends is None else _entries(declaration.depends(fields))
        read[name] = Computation(
            field=name,
            depends=tuple(
                field_name(one, "@compute(..., depends=lambda i: [i.lines])")
                for one in depends
            ),
            method=method,
            editable=declaration.editable,
        )
    return tuple(read[name] for name in _computation_order(owner, read))


@dataclasses.dataclass(frozen=True)
class Check:
    """One `@check`, read: the fields it watches by name, and the method by its name, so a
    subclass that overrides the method is the one called."""

    watches: tuple[str, ...]
    method: str


@cache
def checks_of(declared: type) -> tuple[Check, ...]:
    """The class's `@check` methods, read once and checked against its fields, in the order they
    were declared — its bases' first.

        # Project: @check(lambda p: [p.deadline, p.state]) def deadline_when_confirmed
        checks_of(Project)  ->  (Check(("deadline", "state"), "deadline_when_confirmed"),)
        checks_of(Box)      ->  ()     # checks nothing

    1. The declarations of the class and its bases (`declared_methods`); none checks nothing.
    2. Each lambda runs once over `Fields`; an unknown name is refused, naming the method.
    Final: the checks, ready for a save and a preview.
    """
    declarations = declared_methods(declared, CHECK)
    if not declarations:
        return ()
    owner = declared.__name__
    names = annotations_of(declared)
    read: list[Check] = []
    for method, declaration in declarations.items():
        fields = Fields(owner, names, f"{method}'s @check")
        watches = tuple(
            field_name(one, "@check(lambda p: [p.deadline, p.state])")
            for one in _entries(declaration.watches(fields))
        )
        read.append(Check(watches=watches, method=method))
    return tuple(read)


@cache
def defaults_of(declared: type) -> dict[str, Any]:
    """What a new record of `declared` starts with, as JSON: each plain dataclass default.

        # class Invoice(Entity): currency_id = "BOB"; state = InvoiceState.DRAFT;
        #                        lines = field(default_factory=list); note: str | None = None
        defaults_of(Invoice)   ->  {"version": 0, "currency_id": "BOB", "state": "draft"}
        defaults_of(dict)      ->  {}     # not a dataclass

    1. A class that is not a dataclass has no defaults to offer.
    2. Each field, in declaration order:
       2.1 no plain default, or `None` — skipped; a factory is never run here;
       2.2 the default written as JSON by its field's annotation;
       2.3 a default nothing can write as JSON is skipped, left for the client.
    Final: the defaults, by field name — read once per class.
    """
    if not dataclasses.is_dataclass(declared):
        return {}
    annotations = annotations_of(declared)
    found: dict[str, Any] = {}
    for one in dataclasses.fields(declared):
        if one.default is dataclasses.MISSING or one.default is None:
            continue
        try:
            found[one.name] = TypeAdapter(annotations.get(one.name, Any)).dump_python(
                one.default, mode="json", warnings=False
            )
        except (PydanticSerializationError, PydanticSchemaGenerationError, ValueError):
            continue  # a default nothing can write as JSON is left for the client
    return found


@cache
def presentation_of(declared: type) -> Presented:
    """What the class answers about how it is read and shown, read once and checked against
    its fields.

        presentation_of(Account)    # DEFAULT_GET_ID "code", presentation required=[a.name]
            ->  Presented(get_id="code", display="name", order=(Sort(code),), …,
                          readonly={"id", "created_at", "updated_at", "version"},
                          required={"name", …})
        presentation_of(Money)      # a value object: no DEFAULT_*, no presentation
            ->  Presented()

    1. How it is read comes from its `DEFAULT_*` class methods (every `Entity` has them, with
       their defaults); a class without them — a value object, a plain model — answers none.
    2. Each answer is checked: a key, a display and an order over fields of its own, a reading
       that is a `Specification`, a literal search that is a template holding `TEXT`.
    3. The form hints come from its `presentation`, each lambda run once over `Fields`; an
       unknown name is refused, naming it. Left alone, the fields the framework writes are
       read-only — its own (`id`, `version`, …), a `computed` one and one an `@compute` computes,
       which the next change would compute again over whatever was typed (not an editable one,
       which only proposes a value) — and a field with no
       default that cannot be `None` is required.
    Final: the names, ready for `Meta`, `matching` and `detail_of`.
    """
    owner = declared.__name__
    annotations = annotations_of(declared)
    read: dict[str, Any] = {}
    if callable(getattr(declared, "DEFAULT_GET_ID", None)):
        read = {
            "get_id": _get_id_checked(owner, declared.DEFAULT_GET_ID(), annotations),
            "display": _display_checked(owner, declared.DEFAULT_DISPLAY(), annotations),
            "search": _search_checked(owner, declared.DEFAULT_LITERAL_SEARCH(), annotations),
            "order": _order_checked(owner, declared.DEFAULT_ORDER(), annotations),
            "detail": _reading_checked(owner, declared.DEFAULT_READING(), annotations),
        }
    presentation = getattr(declared, "presentation", None)
    if not isinstance(presentation, Presentation):
        return Presented(**read)
    fields = Fields(owner, annotations)
    system = framework_fields(declared)

    computes = {one.field for one in computations_of(declared) if not one.editable} | set(
        computed_fields_of(declared)
    )
    readonly = (system & frozenset(annotations)) | computes
    if presentation.readonly is not None:
        readonly |= _named(presentation.readonly(fields), "lambda a: a.number")
    required = _required_by_structure(declared, system | computes)
    if presentation.required is not None:
        required |= _named(presentation.required(fields), "lambda a: a.partner_id")

    return Presented(
        **read,
        readonly=readonly,
        required=required,
        readonly_when=(
            _while(
                owner,
                _whens(presentation.readonly_when, fields),
                "readonly_when",
                annotations,
            )
            if presentation.readonly_when
            else {}
        ),
        required_when=(
            _while(
                owner,
                _whens(presentation.required_when, fields),
                "required_when",
                annotations,
            )
            if presentation.required_when
            else {}
        ),
        visible_when=(
            _while(
                owner, _whens(presentation.visible_when, fields), "visible_when", annotations
            )
            if presentation.visible_when
            else {}
        ),
        totals=(
            _totals_checked(owner, presentation.totals(fields)) if presentation.totals else {}
        ),
        widgets=(
            _widgets_checked(owner, presentation.widgets(fields))
            if presentation.widgets
            else {}
        ),
    )


FieldMeta.model_rebuild()
