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

import dataclasses
import re
import sys
import types
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, tzinfo
from decimal import Decimal
from enum import Enum, StrEnum
from functools import cache
from math import isnan
from typing import (
    Any,
    ClassVar,
    Self,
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
    computed_field,
)

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.by_tenant import by_tenant_value
from sincpro_framework.ddd.criteria import (
    MULTI_VALUED,
    RESOLVERS,
    Condition,
    Criteria,
    Expression,
    FromField,
    Grouping,
    GroupingLevel,
    MeasureFunction,
    Operator,
    Resolution,
    ResolutionContext,
    ResolverMeta,
    Sort,
    Specification,
    Through,
)
from sincpro_framework.ddd.criteria.domain.local_time import day_of
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity_collection import Dropped
from sincpro_framework.ddd.entity.entity_id import key_of
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.sincpro_abstractions import DataTransferObject

TRUTHY = frozenset({"1", "true", "yes", "on", "t"})


def day_or_moment(asked: Any) -> type[date] | None:
    """Whether a value is a day or a moment, as an object or as the ISO text it travels as.

        day_or_moment("2026-03-14"), day_or_moment(date(2026, 3, 14))    ->  date, date
        day_or_moment("2026-03-14T15:09:26Z")                            ->  datetime
        day_or_moment(7)                                                 ->  None

    No ISO text of a day is longer than `2026-03-14`, and none of a moment is as short.
    """
    if isinstance(asked, str):
        return date if len(asked) <= len("2026-03-14") else datetime
    if isinstance(asked, date):
        return datetime if isinstance(asked, datetime) else date
    return None


def _days_read(asked: Any) -> Any:
    """The value of a condition with each day written as text read as one, alone or in a list.

    _days_read(["2026-03-14", "2026-03-14T15:09:26Z"])
        ->  [date(2026, 3, 14), "2026-03-14T15:09:26Z"]
    _days_read("2026-02-31")   ->  Unreadable
    """
    if isinstance(asked, list):
        return [_days_read(one) for one in asked]
    if isinstance(asked, str) and day_or_moment(asked) is date:
        return FieldType.DATE.read(asked)
    return asked


class FieldKind(StrEnum):
    """What a field is, before its type: the one word a client branches on."""

    SCALAR = "scalar"
    """A value in the row."""
    EMBEDDED = "embedded"
    """A value object inside the row, with fields of its own."""
    RELATION = "relation"
    """Another aggregate, with a life of its own, to bring."""


UNSTORABLE = re.compile("[\0\ud800-\udfff]")
"""What no database stores in a text: the NUL character, and half a character — a text a program
cut in the middle of an emoji."""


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
        """A value as a field of this type compares it: a text, which is how a URL and a person
        write any of them, or what a JSON carries.

            FieldType.INTEGER.read("1000")     ->  1000      # the text a URL carries
            FieldType.INTEGER.read(7.5)        ->  7.5       # one number compares with another
            FieldType.TEXT.read(7)             ->  "7"       # a code sent as a number
            FieldType.DATETIME.read("2026-03-14T15:09:26")
                ->  datetime(2026, 3, 14, 15, 9, 26)
            FieldType.DATETIME.read("2026-03-14", timezone=ZoneInfo("America/La_Paz"))
                ->  datetime(2026, 3, 14, 4, 0, tzinfo=UTC)    # La Paz's midnight
            FieldType.BOOLEAN.read("yes")      ->  True
            FieldType.INTEGER.read("banana")
                ->  Unreadable: invalid literal for int() with base 10: 'banana'
            FieldType.DATE.read(7)             ->  Unreadable: 7 cannot be read as date

        A value the type cannot take raises `Unreadable`, which the model turns into a dropped
        condition: it never reaches the database, which would fail over it.

        1. INTEGER, NUMBER — a number as it is, a boolean as 1 or 0, text as `int` or `float`
           reads it; `nan` is no number.
        2. BOOLEAN — a boolean, 1 or 0; text: one of the truthy words, any case, and any other
           word is `False`.
        3. DATETIME — a moment with the zone it was written with, if any; a day as its midnight
           in `timezone`, as a UTC instant.
        4. DATE — a day; a moment as the day it falls on in `timezone` (`day_of`).
           Either one as an object or as the ISO text it travels as (`day_or_moment`).
        5. UUID — a `uuid.UUID`, or its text.
        6. TEXT, TRANSLATED — text a database stores (`UNSTORABLE`); a number or a date as its
           text.
        7. Any other type — the value as it is: nothing compares it.
        Final: anything else — nothing, a list, an object — is `Unreadable`.
        """
        try:
            if isinstance(raw, str) and self in (FieldType.DATE, FieldType.DATETIME):
                is_day = day_or_moment(raw) is date
                raw = date.fromisoformat(raw) if is_day else datetime.fromisoformat(raw)
            match self:
                case FieldType.INTEGER | FieldType.NUMBER:
                    if isinstance(raw, str):
                        raw = int(raw) if self is FieldType.INTEGER else float(raw)
                    if isinstance(raw, int):
                        return int(raw)
                    if isinstance(raw, (float, Decimal)) and not isnan(raw):
                        return raw
                case FieldType.BOOLEAN:
                    if isinstance(raw, str):
                        return raw.lower() in TRUTHY
                    if isinstance(raw, (int, float)) and raw in (0, 1):
                        return bool(raw)
                case FieldType.DATETIME:
                    if isinstance(raw, datetime):
                        return raw
                    if isinstance(raw, date):
                        midnight = datetime.combine(raw, time.min, tzinfo=timezone)
                        return midnight.astimezone(UTC)
                case FieldType.DATE:
                    if isinstance(raw, datetime):
                        return day_of(raw, timezone)
                    if isinstance(raw, date):
                        return raw
                case FieldType.UUID:
                    if isinstance(raw, (str, uuid.UUID)):
                        return uuid.UUID(raw) if isinstance(raw, str) else raw
                case FieldType.TEXT | FieldType.TRANSLATED:
                    if isinstance(raw, str) and not UNSTORABLE.search(raw):
                        return raw
                    if isinstance(raw, (int, float, Decimal, date)) and not isinstance(
                        raw, bool
                    ):
                        return str(raw)
                case _:
                    return raw
        except ValueError as error:
            raise exceptions.Unreadable(str(error)) from error
        raise exceptions.Unreadable(f"{raw!r} cannot be read as {self.value}")


TEXT_TYPES = frozenset({FieldType.TEXT, FieldType.TRANSLATED})
"""What a person reads as text: what a literal search looks inside of."""

KEY_TYPES = frozenset({FieldType.TEXT, FieldType.INTEGER, FieldType.UUID})
"""What a field `Get` finds a record by may hold: a value a person or a URL names it with."""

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

MAY_HOLD_A_DATE = frozenset(
    {FieldType.DATE, FieldType.DATETIME, FieldType.TEXT, FieldType.UNKNOWN}
)
"""The types a grouping can cut to a month or to an hour: a text may be a date written as ISO, and
of a type nobody mapped, nothing is known."""

HOLDS_SEVERAL = frozenset({FieldType.TEXT_LIST, FieldType.TRANSLATED, FieldType.EMBEDDED})
"""The types whose value is made of others: a grouping has no one value to split by."""

OF_TEXT = frozenset(
    {Operator.LIKE, Operator.STARTS_WITH, Operator.CONTAINS, Operator.NOT_CONTAINS}
)
"""The operators that read a value as text, or as a list of texts."""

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

MEASURED_AS: dict[MeasureFunction, FieldType] = {
    MeasureFunction.COUNT: FieldType.INTEGER,
    MeasureFunction.COUNT_DISTINCT: FieldType.INTEGER,
    MeasureFunction.AVG: FieldType.NUMBER,
    MeasureFunction.MEDIAN: FieldType.NUMBER,
    MeasureFunction.PERCENTILE: FieldType.NUMBER,
}
"""What a function answers, when it is not a value of the type it folds."""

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


def _naming_itself(annotation: Any, itself: type) -> Any:
    """An annotation with `Self` read as the class it stands for, however deep it is.

    in  list[Self], Folder        →  out  list[Folder]
    in  str | None, Folder        →  out  str | None
    """
    if annotation is Self:
        return itself
    held = get_args(annotation)
    read = tuple(_naming_itself(one, itself) for one in held)
    if read == held:
        return annotation
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        return Union[read]
    return origin[read[0] if len(read) == 1 else read]


def annotations_of(declared: type) -> dict[str, Any]:
    """The class's field annotations with forward references resolved against its module.

        in  Dataset  →  out  {'dataset_id': str, 'row_count': int, …}

    1. A `ClassVar` is left out: it belongs to the class, not to a record (`Entity.presentation`).
    2. `Self` is the class itself, wherever it took the field from — a base that is no entity too —,
       except a field of the entity a module extends, which names that entity: `origin: Self` of a
       `Move` is a `Move` in the `MoveDelivery` of a module.
    Final: the annotations. A reference that does not resolve fails here, at boot, and names the
    class: a typo in a forward reference should not surface as a missing relation at the first
    request.
    """
    try:
        hints = get_type_hints(declared, vars(sys.modules[declared.__module__]))
    except NameError as error:
        raise exceptions.ProgrammingError(
            f"{declared.__name__} names a type that cannot be resolved at runtime: {error}"
        ) from error
    cores = [*reversed(extensions.above(declared)), declared]
    return {
        name: _naming_itself(
            hint,
            next(
                (one for one in cores if name in getattr(one, "__dataclass_fields__", ())),
                declared,
            ),
        )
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
        held = members[0] if members else collection.holds()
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
    the server for a preview when a change affects something (`@compute` dependencies). A key —
    `customer_id` — affects what reads the record it names."""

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

    @computed_field
    @property
    def kind(self) -> FieldKind:
        """The coarse answer to «what is this name», before the finer `type`: a value in the
        row, a value object inside the row, or another aggregate to bring. Travels with the
        definition so a client branches on one word.

            describe(Work).fields["author"].kind      ->  FieldKind.RELATION    # MANY2ONE
            describe(Work).fields["size"].kind        ->  FieldKind.EMBEDDED
            describe(Work).fields["title"].kind       ->  FieldKind.SCALAR      # TEXT

        Every type that is neither relational nor embedded is a scalar.
        """
        if self.type.is_relational:
            return FieldKind.RELATION
        if self.type is FieldType.EMBEDDED:
            return FieldKind.EMBEDDED
        return FieldKind.SCALAR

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

    def check_level(self, level: GroupingLevel) -> None:
        """Refuses a grouping level this field cannot answer: one split by a value that is
        several, or one that cuts a date out of a field that holds none.

            GroupingLevel(issued_at, grain=month)
                ->  None
            GroupingLevel(tags), tags a list
                ->  InvalidCriteria: cannot group by 'tags': …
            GroupingLevel(total, grain=month), total a decimal
                ->  InvalidCriteria: 'total' holds a value of type number, no date: …

        Context: a text may be a date written as ISO, so it is cut as one. Asked of a number,
        SQLite reads it as a day counted from 4714 BC and answers groups that do not exist.
        """
        if self.type in HOLDS_SEVERAL:
            raise exceptions.InvalidCriteria(
                f"cannot group by '{level.field}': a list, a translation or an embedded value "
                "is not one value to split by"
            )
        cut = level.grain or level.part
        if cut is not None and self.type not in MAY_HOLD_A_DATE:
            raise exceptions.InvalidCriteria(
                f"'{level.field}' holds a value of type {self.type.value}, no date: it cannot be "
                f"cut to its {cut.value}"
            )

    def _value(self, raw: Any, timezone: tzinfo = UTC) -> Any:
        """One raw value read as this field holds it.

            exact field, "0.10"   ->  Decimal("0.10")      never through a float
            INTEGER, "1000"       ->  1000

        1. A decimal field reads text and numbers (not booleans) as a `Decimal` from their
           text, so `0.1` stays `0.1` — a failure is `Unreadable`.
        2. Final: the value read by the type (`FieldType.read`).
        """
        if self.exact and isinstance(raw, (str, int, float)) and not isinstance(raw, bool):
            try:
                raw = Decimal(str(raw))
            except ArithmeticError as error:
                raise exceptions.Unreadable(f"{raw!r} is not a decimal") from error
        return self.type.read(raw, timezone)

    def read(self, condition: Condition, timezone: tzinfo = UTC) -> Expression:
        """Context: the same condition with its value in the type this column compares against.

            row_count.read(Condition(field="row_count", value="1000", operator=Operator.GT))
                ->  Condition(field='row_count', value=1000, operator=<Operator.GT: '>'>)
            row_count.read(Condition(field="row_count", value="5", operator=Operator.IN))
                ->  Condition(field='row_count', value=[5], operator=<Operator.IN: 'in'>)
            row_count.read(Condition(..., value="1000", operator=Operator.BETWEEN))
                ->  Unreadable: 'between' compares against two bounds; got '1000'
            row_count.read(Condition(field="row_count", value=None))
                ->  Condition(field='row_count', value=True, operator=<Operator.IS_NULL: 'is null'>)
            approved_at.read(Condition(..., value="2026-10-31", operator=Operator.LTE))
                ->  Condition(approved_at < 2026-11-01T00:00Z)      the 31st, whole

        1. `is_null` is the exception: its value is the question asked, not the field's type.
        2. Compared with nothing, `eq` asks for the records without a value and `ne` for the ones
           with one — the group of the records without a value is written so.
        3. `between` reads both of its two bounds — anything but a pair is `Unreadable`.
        4. A multi-valued operator reads every member; one value alone is a list of one. Nothing
           is no member: `in [null, 7]` is `in [7]`, and `not in [null]` the records with a value
           — a database asked for `NOT IN (NULL)` answers none.
        5. A list of texts: `eq` and `ne` ask about the whole list, `contains` about one member;
           each member is read as text.
        6. A date-time asked about a day: the whole of it, on the clock of `timezone`
           (`Resolution.whole_days`); a value that says a time is that moment.
        Final: any other condition has its value read as the field's type (`_value`).
        """
        if self.type is FieldType.DATETIME and condition.operator is not Operator.IS_NULL:
            days = condition.model_copy(update={"value": _days_read(condition.value)})
            whole = Resolution.whole_days(days, timezone)
            if whole is not days:
                return whole.mapped(lambda leaf: self.read(leaf, timezone)) or whole

        operator, given = condition.operator, condition.value
        if operator is Operator.IS_NULL:
            asked = FieldType.BOOLEAN.read(given) if isinstance(given, str) else bool(given)
            return condition.model_copy(update={"value": asked})

        if given is None and operator in (Operator.EQ, Operator.NE):
            return condition.model_copy(
                update={"operator": Operator.IS_NULL, "value": operator is Operator.EQ}
            )

        if operator is Operator.BETWEEN:
            if not isinstance(given, list) or len(given) != 2:
                raise exceptions.Unreadable(
                    f"'between' compares against two bounds; got {given!r}"
                )
            return condition.model_copy(
                update={"value": [self._value(one, timezone) for one in given]}
            )

        if operator in MULTI_VALUED:
            listed = given if isinstance(given, list) else [given]
            members = [self._value(one, timezone) for one in listed if one is not None]
            if listed and not members and operator is Operator.NOT_IN:
                return condition.model_copy(
                    update={"operator": Operator.IS_NULL, "value": False}
                )
            return condition.model_copy(update={"value": members})

        if self.type is FieldType.TEXT_LIST:
            if operator not in (Operator.EQ, Operator.NE):
                return condition.model_copy(update={"value": FieldType.TEXT.read(given)})
            if not isinstance(given, list):
                raise exceptions.Unreadable(f"{given!r} is not a list")
            return condition.model_copy(
                update={"value": [FieldType.TEXT.read(one) for one in given]}
            )

        return condition.model_copy(update={"value": self._value(given, timezone)})


def ambient_resolution() -> ResolutionContext:
    """What a dynamic value reads when nobody gave it a resolution: this moment, and the server's
    own context — its `timezone` (an IANA name, UTC without one) and `week_starts_on`.

        # inside billing.context({"timezone": "America/La_Paz", "week_starts_on": 6})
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

    def _asks_a_clock(self, condition: Condition) -> bool:
        """Whether its value is read on the clock of whoever asks, alone or in a list: a day over a
        date-time is the whole of it there, and a moment over a date is the day it falls on there.

            Condition(issued_at, ["2026-02-01", "2026-02-28"], BETWEEN)   ->  True
            Condition(issued_at, "2026-02-01T00:00:00Z", GTE)             ->  False
        """
        field = self.fields.get(condition.field)
        if field is None or field.type not in (FieldType.DATE, FieldType.DATETIME):
            return False
        asked = condition.value if isinstance(condition.value, list) else [condition.value]
        moved = date if field.type is FieldType.DATETIME else datetime
        return any(day_or_moment(one) is moved for one in asked)

    def _accepted_condition(
        self, condition: Condition, timezone: tzinfo = UTC
    ) -> tuple[Expression | None, Dropped | None]:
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
        2. No resolution yet, and a day asked of a DATETIME field or a moment of a DATE one
           (`_asks_a_clock`): the ambient one is taken, for the context's timezone.
        3. The timezone: the resolution's, else UTC.
        4. Each leaf through `_accepted_condition`:
           4.1 an unknown field — `unknown_field`; an operator its type does not take —
               `unsupported_operator`;
           4.2 another column (`FromField`): it must exist, be of the same type and be
               compared by a same-row operator — else `bad_value`;
           4.3 else its value read as the field's type, a day over a date-time as the whole of
               it (`FieldMeta.read`) — a value that will not read is `bad_value`.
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
            and any(self._asks_a_clock(leaf) for leaf in expression.conditions())
        ):
            resolution = ambient_resolution()
        timezone = resolution.timezone if resolution is not None else UTC

        dropped: list[Dropped] = []

        def accepted(condition: Condition) -> Expression | None:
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

    def accept_measures(self, grouping: Grouping) -> Expression | None:
        """The filter over the groups of a grouping of this model (`where_measures`) as it is
        run: its dynamic values read now, and each value read as what its measure answers.

            count > "10"                               ->  count > 10
            total > "99.90", total the sum of a price  ->  total > Decimal("99.90")
            count > "many"
                ->  InvalidCriteria: a group answers 'count' as integer; it cannot be > 'many'

        Context: refused and not dropped, as a name no group folded is (`Grouping`): a filter
        over the groups that vanished would answer groups nobody asked for.
        """
        having, resolution = grouping.where_measures, ambient_resolution()
        if Resolution.has_dynamic_values(having):
            having = Resolution.resolve(having, resolution)

        def read(condition: Condition) -> Expression:
            """One question about a measure — or about how many rows the group holds —, read."""
            measure = grouping.measures.get(condition.field)
            folded = self.field(measure.field) if measure is not None else None
            kind = MEASURED_AS.get(measure.function) if measure is not None else None
            answer = FieldMeta.for_column(
                kind or (folded.type if folded is not None else FieldType.INTEGER),
                nullable=True,
                exact=folded is not None and folded.exact and kind is not FieldType.INTEGER,
            )
            if isinstance(condition.value, FromField):
                return condition
            try:
                if condition.operator in OF_TEXT and not answer.accepts(condition.operator):
                    raise exceptions.Unreadable(condition.operator)
                return answer.read(condition, resolution.timezone)
            except exceptions.Unreadable as error:
                raise exceptions.InvalidCriteria(
                    f"a group answers '{condition.field}' as {answer.type.value}; it cannot be "
                    f"{condition.operator.value} {condition.value!r}"
                ) from error

        return having.mapped(read) if having is not None else None


FieldMeta.model_rebuild()
