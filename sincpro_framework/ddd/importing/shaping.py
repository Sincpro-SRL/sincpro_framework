"""A row read as a record of one entity: each name checked against its fields, each cell made what
its field reads, and each record it names marked to be looked up.

    shaped(Partner, {"name": "ACME", "vat": 1020304050, "country_id": "BO"})
        ->  {"name": "ACME", "vat": "1020304050",
             "country_id": Lookup(Country, by="code", key="BO")}

Context: a file names another record the three ways a person can — by its natural key
(`DEFAULT_GET_ID`), by the name another system gives it (`{"@key": …}`), or by its identity
(`{"id": …}`) — and which record that is, is only known once the store is asked. A `Lookup`
holds the question until `resolve` answers it with an identity. A record of another bounded
context (a `Reference`) is not in this context's store: the file names it by its identity, which
is carried as written, never looked up. Everything else is left for `apply_values`, which reads
each value as its field's type exactly as a form's. What each field holds is worked out once per
entity (`slots_of`), not once per row.

A row of a move may also fill what the installed `modules` add to it (`extensions.under`): the
route of a delivery module is read here as any field of the move, and the import saves the record
as the class that holds it. A child is read with the fields of its own class alone.
"""

import dataclasses
import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, StrEnum
from functools import cache, lru_cache
from typing import Any, get_origin

from pydantic import BaseModel

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria.domain.accents import fold
from sincpro_framework.ddd.entity import Entity, Reference, entity_id
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.entity.entity_meta import (
    choice_translations_of,
    records_class,
    without_optional,
)
from sincpro_framework.ddd.entity.extensions import EntityExtension
from sincpro_framework.ddd.entity.relation_attribute import relation_attribute
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.reads.reads import key_of

KEY = "@key"
"""The name a file gives the external key: of the row's record, or of the record a field names."""

NUMBERS = (int, float, Decimal)
"""The field types a decimal comma is read in."""

STRUCTURES = (list, dict, set, tuple, frozenset)
"""The collections a field may hold, which a cell writes as JSON."""

IDENTITY = "id"
"""The name a file gives the identity of another bounded context's record (`{"id": …}`): the
identity an `Entity` declares, since that record's class is not known here."""


class Holds(StrEnum):
    """What a field of an entity holds, as an import reads it."""

    KEY = "key"
    """The key of another entity's record: `EntityID[Country]`."""
    KEYS = "keys"
    """The keys of several: `list[EntityID[Label]]`."""
    RECORDS = "records"
    """Records of another entity: the children it owns, or those a many-to-many names."""
    RECORD = "record"
    """One record of another entity, which a file names by the key field instead."""
    VALUE = "value"


@dataclass(frozen=True)
class Slot:
    """One field of an entity, as an import reads it."""

    holds: Holds
    annotation: Any
    base: Any = None
    """The annotation without its `| None`: what a cell is made into."""
    target: type | None = None
    """The entity a key, a record or the records name."""
    bounded_context: str = ""
    """The bounded context that owns the records a key names, when it is another — the key's
    entity is a `Reference` —: the key is carried as the file writes it, never looked up."""
    empty: Any = None
    """What a blank cell writes in a field that is never `None`: an empty text for a text, the
    empty collection for a list, a mapping or a set (`[]`, `{}`); `None` in any other."""
    by_id: bool = False
    """The records are named by id — a many-to-many the store manages —, never owned."""
    structured: bool = False
    """The value is more than one cell holds — a list, a mapping, a value object —, so a cell
    writes it as JSON."""


@dataclass
class Lookup:
    """A record the file names by one of its keys, looked up when the batch is resolved."""

    entity: type
    by: str
    """`@key` for the external key, else the field it is found by: its natural key, or `id`."""
    key: str
    path: tuple[str | int, ...] = ()
    """Where the file names it, within the record: `("lines", 2, "product_id")`."""
    record: bool = False
    """Whether the field holds the record itself — a many-to-many — rather than its key."""
    identity: str = ""
    """The record's identity, once resolved."""


@dataclass(frozen=True)
class CellFormat:
    """How a file writes what its cells hold, where only the file can say it.

    CellFormat(decimal=",", date_format="%d/%m/%Y", booleans={"si": True, "x": True})
    """

    decimal: str = "."
    """The decimal separator of a number written as text; with `","` the point separates
    thousands."""
    date_format: str = ""
    """The format a date or a moment written as text is read in (`"%d/%m/%Y"`); blank, ISO 8601."""
    booleans: Mapping[str, bool] = field(default_factory=dict)
    """The words the file writes for a boolean beyond `true/false`, `yes/no`, `1/0`, as
    `spelled` reads them."""


@cache
def slots_of(entity: type, modules: tuple[EntityExtension, ...] = ()) -> dict[str, Slot]:
    """Each field of `entity` and what it holds — read off its annotations once —, and after them
    the values and keys each of `modules` adds to it.

        slots_of(Partner)["country_id"]   ->  Slot(Holds.KEY, …, target=Country)
        slots_of(Invoice)["lines"]        ->  Slot(Holds.RECORDS, …, target=InvoiceLine)
        slots_of(Ticket)["labels"]        ->  Slot(Holds.RECORDS, …, target=Label, by_id=True)
        slots_of(Move, modules)["route"]  ->  Slot(Holds.VALUE, …)     what MoveDelivery adds

    A name two modules add is the first one's, as everywhere a field's owner is asked
    (`extensions.owner_of`). The records a module owns are not here: a file of that module writes
    them.
    """
    slots: dict[str, Slot] = {}
    for name, annotation in model_of(entity).annotations.items():
        key = entity_id.key_of(annotation)
        kind, many = records_class(annotation)
        if key is not None and key.entity is not None:
            text = key.held is str and without_optional(annotation) is annotation
            slots[name] = Slot(
                Holds.KEYS if key.many else Holds.KEY,
                annotation,
                target=key.entity,
                bounded_context=(
                    key.entity.bounded_context if issubclass(key.entity, Reference) else ""
                ),
                empty=[] if key.many else "" if text else None,
            )
        elif isinstance(kind, type) and issubclass(kind, Entity):
            attribute = relation_attribute(entity, name)
            by_id = attribute is not None and attribute.named_by_id()
            slots[name] = Slot(
                Holds.RECORDS if many else Holds.RECORD, annotation, target=kind, by_id=by_id
            )
        else:
            base = without_optional(annotation)
            origin = get_origin(base) or base
            collection = isinstance(origin, type) and issubclass(origin, STRUCTURES)
            structured = collection or (
                isinstance(base, type)
                and (issubclass(base, BaseModel) or dataclasses.is_dataclass(base))
            )
            optional = base is not annotation
            empty = None
            if not optional and annotation is str:
                empty = ""
            elif not optional and collection:
                empty = origin()
            slots[name] = Slot(
                Holds.VALUE, annotation, base=base, structured=structured, empty=empty
            )
    for module in modules:
        for name, slot in slots_of(module.entity).items():
            if name in module.fields and slot.holds in (Holds.KEY, Holds.KEYS, Holds.VALUE):
                slots.setdefault(name, slot)
    return slots


@lru_cache(maxsize=4096)
def spelled(text: str) -> str:
    """A name as a person may write it, reduced to what tells it apart: case, accents, spaces
    and punctuation aside — `"Razón social"`, `"razon_social"` and `"RAZON SOCIAL"` read alike.
    """
    return "".join(character for character in fold(text) if character.isalnum())


def _spellings(entity: type, names: Iterable[str]) -> dict[str, set[str]]:
    """Each way a header may write one of these fields of `entity`, and the fields it writes."""
    labels = model_of(entity).labels
    found: dict[str, set[str]] = {}
    for name in names:
        for written in (name, *labels.get(name, {}).values()):
            found.setdefault(spelled(written), set()).add(name)
    return found


@cache
def fields_by_spelling(
    entity: type, modules: tuple[EntityExtension, ...] = ()
) -> dict[str, str]:
    """Each way a header may name a field of `entity`, or one `modules` add to it — the field's
    name or its label in any language, as `spelled` reads them — and the field it names. A
    spelling two fields share names neither; one a field of the entity has is the entity's,
    whatever a module installed later calls its own.

        fields_by_spelling(Partner)   ->  {"name": "name", "razonsocial": "name", "ci": "ci", …}
    """
    own = _spellings(entity, slots_of(entity))
    slots = slots_of(entity, modules)
    added: dict[str, set[str]] = {}
    for module in modules:
        read = [name for name in module.fields if name in slots]
        for spelling, names in _spellings(module.entity, read).items():
            added.setdefault(spelling, set()).update(names)
    return {
        spelling: next(iter(names))
        for spelling, names in {**added, **own}.items()
        if len(names) == 1
    }


def named_as_fields(
    entity: type, cells: Mapping[str, Any], modules: tuple[EntityExtension, ...] = ()
) -> dict[str, Any]:
    """A record's cells with each name that is no field's read as the field it names — by its
    name or its label, case and accents aside —, a nested one against its own entity.

        named_as_fields(Invoice, {"Número": "F-1", "Líneas": [{"Producto": "SKU-7"}]})
            ->  {"number": "F-1", "lines": [{"product_id": "SKU-7"}]}
        named_as_fields(Move, {"Número": "F-1", "Ruta": "R7"}, modules)
            ->  {"number": "F-1", "route": "R7"}

    A field's exact name is kept; a header that would name a field the record already holds
    by its exact name, or that names no field, is kept as it came — `unknown_names` lists it.
    """
    slots = slots_of(entity, modules)
    names = fields_by_spelling(entity, modules)
    out: dict[str, Any] = {}
    for name, value in cells.items():
        field = name if name in slots or name == KEY else names.get(spelled(name), name)
        if field != name and field in cells:
            field = name
        slot = slots.get(field)
        nested = (
            slot.target
            if slot is not None and slot.target is not None and not slot.bounded_context
            else None
        )
        if nested is not None and isinstance(value, Mapping):
            value = named_as_fields(nested, value)
        elif nested is not None and isinstance(value, list):
            value = [
                named_as_fields(nested, one) if isinstance(one, Mapping) else one
                for one in value
            ]
        out[field] = value
    return out


@cache
def members_by_word(kind: type[Enum]) -> dict[str, Enum]:
    """Each way a cell may write a member of `kind` — its value, its name, its label in any
    language (`choice_translations()`), as `spelled` reads them — and the member. A spelling two
    members share names neither.

        members_by_word(State)   ->  {"active": State.ACTIVE, "activo": State.ACTIVE, …}
    """
    labels = choice_translations_of(kind)
    found: dict[str, set[Enum]] = {}
    for member in kind:
        for written in (
            str(member.value),
            member.name,
            *labels.get(str(member.value), {}).values(),
        ):
            found.setdefault(spelled(written), set()).add(member)
    return {
        spelling: next(iter(members))
        for spelling, members in found.items()
        if len(members) == 1
    }


def is_blank(value: Any) -> bool:
    """Whether a cell holds nothing: empty, only spaces, or a nested value of blanks."""
    if isinstance(value, Mapping):
        return all(is_blank(one) for one in value.values())
    if isinstance(value, list):
        return all(is_blank(one) for one in value)
    return value is None or (isinstance(value, str) and not value.strip())


def children_in(
    entity: type, values: Mapping[str, Any]
) -> Iterator[tuple[type, dict[str, Any]]]:
    """Each child a record's values hold — the records it owns, at every level — with its
    entity: what the import matches to the stored children.

        children_in(Invoice, {"lines": [{"@key": "l-1", "taxes": [{…}]}]})
            ->  (InvoiceLine, {"@key": "l-1", …}), (LineTax, {…})
    """
    for name, slot in slots_of(entity).items():
        children = values.get(name)
        if slot.holds != Holds.RECORDS or slot.by_id or not isinstance(children, list):
            continue
        kind: type = slot.target or entity
        for child in children:
            if isinstance(child, dict):
                yield kind, child
                yield from children_in(kind, child)


def lookups_in(value: Any) -> Iterator[Lookup]:
    """Every record a record's values name, its children's included."""
    if isinstance(value, Lookup):
        yield value
    elif isinstance(value, Mapping):
        for one in value.values():
            yield from lookups_in(one)
    elif isinstance(value, list):
        for one in value:
            yield from lookups_in(one)


def unknown_names(
    entity: type,
    values: Mapping[str, Any],
    path: str = "",
    modules: tuple[EntityExtension, ...] = (),
) -> set[str]:
    """The names a record holds that neither `entity` nor one of `modules` has a field for, as a
    header writes them — what `shaped` leaves out.

    unknown_names(Partner, {"name": …, "colour": …})                 ->  {"colour"}
    unknown_names(Invoice, {"lines": [{"quantity": …, "colour": …}]})   ->  {"lines/colour"}
    """
    slots = slots_of(entity, modules)
    unknown: set[str] = set()
    for name, value in values.items():
        slot = slots.get(name)
        if name == KEY:
            continue
        if slot is None:
            unknown.add(f"{path}{name}")
        elif slot.holds == Holds.RECORDS and slot.target is not None and not slot.by_id:
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, Mapping):
                    unknown |= unknown_names(slot.target, item, f"{path}{name}/")
    return unknown


def _carried(kind: type[Reference], value: Any, path: tuple[str | int, ...]) -> Any:
    """The identity of another bounded context's record, as the cell writes it — alone
    (`"0192…"`) or named (`{"id": "0192…"}`) —, for its field's type to read: this context
    carries the key and cannot look the record up, so any other key is refused at its cell."""
    if not isinstance(value, Mapping):
        return value
    named = [name for name in value if not is_blank(value[name])]
    if named == [IDENTITY]:
        return value[IDENTITY]
    raise exceptions.InvalidValue(
        f"a {kind.__name__} belongs to the {kind.bounded_context} bounded context: name it by "
        f"its {IDENTITY}, not by {', '.join(named) or 'nothing'}",
        path,
    )


def _lookup(
    kind: type, value: Any, path: tuple[str | int, ...], record: bool = False
) -> Lookup | Any:
    """The record a cell names: by the natural key of `kind` (`"BO"`), its external key
    (`{"@key": "base.bo"}`) or its identity (`{"id": "0192…"}`); another bounded context's by
    its identity alone, carried as written (`_carried`); `None` for a blank cell."""
    if is_blank(value):
        return None
    if issubclass(kind, Reference):
        return _carried(kind, value, path)
    natural, identity = key_of(kind), identity_name(kind)
    if not isinstance(value, Mapping):
        return Lookup(kind, natural, str(value), path, record)
    named = [name for name in value if not is_blank(value[name])]
    if len(named) == 1 and named[0] in (KEY, identity, natural):
        return Lookup(kind, named[0], str(value[named[0]]), path, record)
    raise exceptions.InvalidValue(
        f"a {kind.__name__} is named by one key — {natural}, {KEY} or {identity} —, "
        f"not by {', '.join(named) or 'nothing'}",
        path,
    )


def _lookups(
    kind: type, value: Any, path: tuple[str | int, ...], record: bool = False
) -> list[Lookup | Any]:
    """The records a cell names: a list — each item one key, never split —, the JSON list of
    them a cell writes (`'["Pérez, Juan", "vip"]'`), or one text with several keys separated by
    commas (`"vip,retail"`, `{"@key": "vip,retail"}`)."""
    if isinstance(value, str) and value.lstrip().startswith("["):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, list):
        items = value
    elif (
        isinstance(value, Mapping)
        and len(value) == 1
        and isinstance(next(iter(value.values())), str)
    ):
        name, text = next(iter(value.items()))
        items = [{name: one.strip()} for one in text.split(",")]
    elif isinstance(value, str):
        items = [one.strip() for one in value.split(",")]
    else:
        items = [value]
    found = [_lookup(kind, one, (*path, index), record) for index, one in enumerate(items)]
    return [one for one in found if one is not None]


def _scalar(slot: Slot, value: Any, cells: CellFormat) -> Any:
    """A cell made what its field reads, the rest left for the field's type to read.

    1. A blank cell clears the field (`Slot.empty`).
    2. A number in a text field is its text — Excel holds `1020304050` as a number.
    3. A moment in a date field is its day — Excel holds a date as a moment.
    4. A text in a date or moment field is read in the file's `date_format`, when it says one.
    5. A text in an enum field is the member it writes by value, name or label
       (`members_by_word`); in a boolean field, one of the file's own `booleans`.
    6. A decimal comma is read as a point, the point as the thousands' separator.
    7. A text in a field holding a structure is read as its JSON, when it is JSON.
    Final: whatever none of these reads is left as it came, for the field to read or refuse.
    """
    if is_blank(value):
        return slot.empty
    base = slot.base
    if base is str and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(int(value)) if float(value).is_integer() else str(value)
    if base is date and isinstance(value, datetime):
        return value.date()
    if base in (date, datetime) and isinstance(value, str) and cells.date_format:
        try:
            moment = datetime.strptime(value.strip(), cells.date_format)
        except ValueError:
            return value
        return moment.date() if base is date else moment
    if isinstance(base, type) and issubclass(base, Enum) and isinstance(value, str):
        return members_by_word(base).get(spelled(value), value)
    if base is bool and isinstance(value, str) and spelled(value) in cells.booleans:
        return cells.booleans[spelled(value)]
    if base in NUMBERS and isinstance(value, str) and cells.decimal != ".":
        return value.replace(".", "").replace(cells.decimal, ".")
    if slot.structured and isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def shaped(
    entity: type,
    values: Mapping[str, Any],
    cells: CellFormat = CellFormat(),
    path: tuple[str | int, ...] = (),
    modules: tuple[EntityExtension, ...] = (),
) -> dict[str, Any]:
    """A record's values as `apply_values` takes them, each record they name a `Lookup`.

        shaped(Partner, {"name": "ACME", "country_id": {"@key": "base.bo"}})
            ->  {"name": "ACME", "country_id": Lookup(Country, "@key", "base.bo")}
        shaped(Invoice, {"lines": [{"product_id": "SKU-7", "quantity": "2"}]})
            ->  {"lines": [{"product_id": Lookup(Product, "code", "SKU-7"), "quantity": "2"}]}
        shaped(Ticket, {"labels": "vip,retail"})
            ->  {"labels": [Lookup(Label, "name", "vip"), Lookup(Label, "name", "retail")]}
        shaped(Payment, {"member_id": {"id": "0192…"}})     # EntityID[Member], a Reference
            ->  {"member_id": "0192…"}
        shaped(Move, {"number": "F-1", "route": "R7"}, modules=modules)     # what a module adds
            ->  {"number": "F-1", "route": "R7"}

    1. A name that is a field of neither `entity` nor one of `modules` is left out
       (`unknown_names` says which).
    2. A key to another entity (`EntityID[Country]`, `list[EntityID[Label]]`) is looked up; one
       to another bounded context's (`EntityID[Member]`, a `Reference`) is carried as written; a
       blank cell clears it (`Slot.empty`).
    3. Records of another entity are looked up when the store names them by id (a many-to-many)
       or the cell names one by a key alone (`"SKU-7"`); a mapping is a child the record owns,
       read as a record of its own, its `@key` kept for the import to find the stored child it
       names (`EntityImports.resolve`). One cell names several by keys separated by commas, or
       as their JSON list; each item of a list is one key, never split.
    4. A to-one record is refused: the file names it by its key field.
    Final: every other value made what its field reads (`_scalar`).
    """
    slots = slots_of(entity, modules)
    out: dict[str, Any] = {}
    for name, value in values.items():
        here = (*path, name)
        slot = slots.get(name)
        if name == KEY and not is_blank(value):
            out[KEY] = str(value)
        if slot is None:
            continue
        target: type = slot.target or entity
        match slot.holds:
            case Holds.KEY:
                out[name] = slot.empty if is_blank(value) else _lookup(target, value, here)
            case Holds.KEYS:
                out[name] = _lookups(target, value, here)
            case Holds.RECORDS:
                related: list[Any] = []
                items: list[Any] = []
                if isinstance(value, list):
                    items = value
                elif is_blank(value):
                    pass
                elif slot.by_id or not isinstance(value, Mapping):
                    related = _lookups(target, value, here, True)
                else:
                    items = [value]
                for index, item in enumerate(items):
                    if slot.by_id or not isinstance(item, Mapping):
                        found = _lookup(target, item, (*here, index), True)
                        if found is not None:
                            related.append(found)
                    elif not is_blank(item):
                        related.append(shaped(target, item, cells, (*here, index)))
                out[name] = related
            case Holds.RECORD:
                raise exceptions.InvalidValue(
                    f"{entity.__name__}.{name} is another record: name it by its key field",
                    here,
                )
            case Holds.VALUE:
                out[name] = _scalar(slot, value, cells)
    return out
