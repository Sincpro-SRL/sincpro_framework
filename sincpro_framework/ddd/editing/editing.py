"""What a form's values do to an aggregate in hand: `apply_values` puts them on it, read as each
field's type, and `recompute` runs the computations they reach.

    changed = apply_values(invoice, {"discount": "50", "lines": [{"qty": 2, "price": "10.00"}]})
    recompute(invoice, changed)              subtotal, then total

Neither stores anything nor refuses a value because of a form hint: a hint is a client's
default, not a rule. A save runs `recompute_whole` itself, so the stored record and the preview
of it agree.
"""

import dataclasses
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar
from functools import cache
from typing import Any

from pydantic import TypeAdapter, ValidationError

from sincpro_framework.common.changes import differs
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.by_tenant import ByTenant, by_tenant_value
from sincpro_framework.ddd.editing.preview import (
    is_read_only,
    located,
    warn_form_at,
    warnings_at,
)
from sincpro_framework.ddd.entity.declarations import Check, Computation
from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.ddd.entity.entity_collection import (
    EntityCollection,
    identity_name,
    identity_of,
)
from sincpro_framework.ddd.entity.entity_meta import (
    collection_class,
    records_class,
    related_class,
    without_optional,
)
from sincpro_framework.ddd.entity.relation_attribute import (
    UNREAD,
    held_value,
    relation_attribute,
)
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.sincpro_logger import logger

_SKIPPED: ContextVar[tuple[Any, ...] | None] = ContextVar(
    "sincpro_checks_skipped", default=None
)
"""The last (execution, entity, reason) whose skipped checks were logged — said once, not per row."""


@cache
def adapter_of(annotation: Any) -> TypeAdapter[Any]:
    """The one pydantic reader and writer of an annotation, built once."""
    return TypeAdapter(annotation)


def _current(record: Any, name: str) -> Any:
    """What the field holds now, read as the domain reads it: a relation nobody read is read
    whole inside a unit of work, so what a form sends is compared with what is stored; outside
    one it answers `UNREAD`, and assigning over it is a replacement, as `record.lines = [...]`
    is."""
    try:
        return getattr(record, name, None)
    except exceptions.RelationNotResolved:
        return UNREAD


def _as_held(value: Any) -> Any:
    """What a field holds, to be compared with what it holds after: a collection of records as
    their fields, at every level, and a collection of entities by identity.

        [InvoiceLine(id="l2", qty=1), InvoiceLine(id="l1", qty=2)]
            ->  [{"id": "l1", "qty": 2, …}, {"id": "l2", "qty": 1, …}]
        [Step("a"), Step("b")]   ->  [{"name": "a"}, {"name": "b"}]     a value's order is kept

    Context: the fields are copied before `_read` edits a held record in place — a line, or a
    line's own line —, which would make the record after equal to itself before; a relation the
    record did not read stays unread. Entities are ordered by identity because a store hands its
    children back in an order of its own — an order that matters is a field of the child, and
    changing it is a change; a list of values holds its order, and reordering it is a change.
    """
    if not isinstance(value, (list, EntityCollection)) or not all(
        dataclasses.is_dataclass(item) for item in value
    ):
        return value
    items = list(value)
    if all(isinstance(item, Entity) for item in items):
        items.sort(key=lambda item: str(identity_of(item)))
    return [
        {name: _as_held(held_value(item, name)) for name in model_of(type(item)).annotations}
        for item in items
    ]


def apply_values(record: Any, values: Mapping[str, Any]) -> tuple[str, ...]:
    """Put a form's values on `record`, each read as its field's type, and answer which fields
    now hold another value.

        in      Invoice(discount=0), {"discount": "50", "state": "draft"}
        out     ("discount",)                   discount is Decimal("50"); state was already draft

    1. A name that is not a field of the record is refused, naming it.
    2. A field the framework writes (`id`, `version`, `created_at`, a mixin's) is refused: a
       user's values never set an identity or the version a save is checked against.
    3. Each value is read through the field's annotation: `"50"` into a `Decimal`, `"card"`
       into its enum, a list of mappings into the line records. A collection is compared by its
       records, a many-to-many by which records it names, so the same records sent again — in
       any order, for a many-to-many — are no change.
       3.1 A mapping carrying an identity is the record the field already holds with it,
           edited in place, so its row is updated; an identity the field does not hold is a new
           record built under it: a form mints the identity of a line it creates (UUID v7), and
           names it by that identity from then on — in `changed`, in the warnings, in a draft
           read back the same each time.
       3.2 A mapping without one is a new record built through its own class, so a mapped
           one is a record its store can write.
       3.3 A value the type cannot read is refused, naming the field and why.
    4. A relation nobody read is replaced by a list without identities, exactly as assigning
       it directly does — blind: a save then leaves what reads it at its stored value, and
       says so. An empty list says nothing of one: there is nothing to compare it with, and
       written blind it would take nothing out. Nor does the empty collection an answer writes
       for a relation nobody read, sent back (`sent_whole`).
    5. A field the execution in play may not read (`FieldAccess`) is refused whatever its
       value — an answer that told which value is held would read it —; one it may read and
       not change, when the values change it: never dropped in silence, and sent as it already
       was it is no change. A line built new is held to the same, against what it is built
       with otherwise.
    Final: the fields whose value changed, in the order the values came.

    Each refusal of the values is an `InvalidValue` — a `ClientError`: they came from whoever
    sent the form, and every wire answers it as a request to fix — carrying where the value is
    in the form, a line's cell included (`lines.3.quantity` → `#/values/lines/3/quantity`). Relations the code never read are the code's
    (`ProgrammingError`).
    """
    owner = type(record)
    annotations = model_of(owner).annotations
    unknown = [name for name in values if name not in annotations]
    if unknown:
        raise exceptions.InvalidValue(
            f"{owner.__name__} has no field {', '.join(unknown)} to assign", (unknown[0],)
        )
    written = sorted(set(values) & model_of(owner).framework_fields)
    if written:
        raise exceptions.InvalidValue(
            f"{owner.__name__}.{', '.join(written)} is written by the framework, not assigned",
            (written[0],),
        )
    access = FieldAccess.current()
    hidden = [name for name in values if name in access.unreadable(owner)]
    if hidden:
        raise access.refusal(owner, hidden[0], True)
    unwritable = access.unwritable(owner)
    changed: list[str] = []
    for name, value in values.items():
        current = _current(record, name)
        held = _as_held(current)
        read = _read(record, name, annotations[name], value)
        if read is UNREAD:
            continue
        sent = _as_held(read)
        attribute = relation_attribute(owner, name) if isinstance(sent, list) else None
        if attribute is not None and attribute.named_by_id():
            held = {identity_of(one) for one in current or ()} if held is not UNREAD else held
            sent = {identity_of(one) for one in read}
        if held == sent or (current is UNREAD and not sent):
            continue
        if name in unwritable:
            raise access.refusal(owner, name, True)
        changed.append(name)
        setattr(record, name, read)
    return tuple(changed)


def _identity_of(kind: type) -> str:
    """The identity a mapping names a held record by: the framework's own (`Entity.id`); a plain
    value record has none to match on."""
    identity = identity_name(kind)
    return identity if identity in model_of(kind).framework_fields else ""


def placed(
    record: Any, path: tuple[str | int, ...], form: Mapping[str, Any] | None = None
) -> tuple[str | int, ...]:
    """A path into the record with each line named by its place, instead of by the identity a check
    names it by.

        # the lines of the order: 0192… (pen), 0193… (paper)
        placed(order, ("lines", "0193…", "qty"))                          ->  ("lines", 1, "qty")
        # the form sent {"lines": [{"id": "0192…", …}, {"product": "paper", …}]}
        placed(order, ("lines", "0193…", "qty"), form)                    ->  ("lines", 1, "qty")
        placed(order, ("lines", "0192…", "qty"), form)                    ->  as it is

    Context: a file names no line by the identity it is given here, and a form only the ones it
    read. With the `form`, a line keeps its identity unless the form sent it without one.
    """
    found: list[str | int] = []
    value, sent = record, form
    for part in path:
        if not isinstance(value, (list, EntityCollection)):
            found.append(part)
            value = getattr(value, str(part), None)
            sent = sent.get(str(part)) if isinstance(sent, Mapping) else None
            continue
        lines = list(value)
        place = next(
            (at for at, one in enumerate(lines) if part in (at, str(identity_of(one)))), None
        )
        if place is None:
            found.append(part)
            value = sent = None
            continue
        value = lines[place]
        sent = sent[place] if isinstance(sent, list) and place < len(sent) else None
        typed = isinstance(sent, Mapping) and not sent.get(identity_name(type(value)) or "")
        found.append(place if form is None or typed else part)
    return tuple(found)


def _is_record_class(annotation: Any) -> bool:
    """Whether `annotation` is a record class — a dataclass, an entity or a value record — so
    a mapping for it is built or edited field by field instead of validated as one value."""
    return isinstance(annotation, type) and dataclasses.is_dataclass(annotation)


def holds_parts(owner: type, name: str) -> bool:
    """Whether what the field `name` of an `owner` holds is part of it — its save writes it and
    judges it, its form changes it — and not the record of another aggregate.

        holds_parts(Sale, "lines")       ->  True
        holds_parts(Sale, "customer")    ->  False    written by its own save: a key names it here
        holds_parts(Ticket, "labels")    ->  False    many, each named by its id
        holds_parts(Sale, "discount")    ->  True     a value of the sale itself

    Context: the store's own declaration says it (`joined_by`). In memory, where nothing does, a
    list of entities is the owner's and one entity is another aggregate, as a to-one is on SQL.
    """
    attribute = relation_attribute(owner, name)
    if attribute is not None:
        return attribute.joined_by(owner) is not None
    held, many = related_class(model_of(owner).annotations.get(name))
    return many or held is None or not issubclass(held, Entity)


def form_values(
    kind: type, values: Mapping[str, Any], nested: bool = False
) -> dict[str, Any]:
    """A record's values as a form sends them back to `apply_values`: what the framework writes left
    out at every level — a nested record retaining its identity, the way a form names the line
    it edits — and so is the record of another aggregate, which comes back as the form was shown
    it.

        form_values(Sale, {"id": "s1", "version": 2, "discount": "5", "customer_id": "c1",
                           "customer": {"id": "c1", "name": "ACME"},
                           "lines": [{"id": "l1", "version": 1, "qty": 2}]})
            ->  {"discount": "5", "customer_id": "c1", "lines": [{"id": "l1", "qty": 2}]}

    1. What to leave out: every field the framework writes and every computed one — derived
       from the others, never a form's to write —; at a nested level, all but the record's own
       identity.
    2. Each value, in order, its field's optional stripped:
       2.1 a field left out is skipped; so is another aggregate's record (`holds_parts`), unless
           the store names it by id: a sale's customer is changed by `customer_id`, and what the
           customer says of itself by its own form;
       2.2 a list of records — or the collection a reading answered, `{items, …}`, as its
           items — each mapping in it read the same way, nested; anything else in the list
           left as it is;
       2.3 one record held as a mapping — read the same way, nested;
       2.4 anything else left as it is.
    Final: the values a form edits, ready for `apply_values`.
    """
    model = model_of(kind)
    annotations = model.annotations
    own_identity = _identity_of(kind) if nested else ""
    left_out = (model.framework_fields | set(model.computed)) - {own_identity}
    written: dict[str, Any] = {}
    for name, value in values.items():
        if name in left_out:
            continue
        if not holds_parts(kind, name):
            attribute = relation_attribute(kind, name)
            if attribute is None or not attribute.named_by_id():
                continue
        base = without_optional(annotations.get(name))
        record, many = records_class(base)
        if many and record is not None and _is_record_class(record):
            if isinstance(value, list):
                value = [
                    form_values(record, one, True) if isinstance(one, Mapping) else one
                    for one in value
                ]
            elif isinstance(value, Mapping) and isinstance(value.get("items"), list):
                # The collection a reading answered: its records read the same way, its count
                # and cursor kept, so a page is still told from the whole when applied.
                value = {
                    **value,
                    "items": [
                        (form_values(record, one, True) if isinstance(one, Mapping) else one)
                        for one in value["items"]
                    ],
                }
        elif _is_record_class(base) and isinstance(value, Mapping):
            value = form_values(base, value, True)
        written[name] = value
    return written


def _tied_to(record: Any, name: str, kind: type) -> dict[str, Any]:
    """The key a record of `record.name` holds pointing back at `record`, filled in for it.

    in      Sale(id="s1"), "lines"     →  out  {"sale_id": "s1"}
    in      a relation a save does not write, a plain list    →  out  {}

    A form sends a line without the sale's key: it cannot know it, and for a sale previewed
    before it is stored the identity changes on every call. The relation knows the pair
    (`joined_by`, answered by the persistence adapter without reading anything), and the value
    is always the record's own — one sent by the form is replaced.
    """
    attribute = relation_attribute(type(record), name)
    pair = attribute.joined_by(type(record)) if attribute is not None else None
    if pair is None:
        return {}
    mine, theirs = pair
    if theirs not in model_of(kind).annotations:
        return {}
    return {theirs: getattr(record, mine)}


def _held_by_identity(record: Any, name: str, kind: type, value: list[Any]) -> dict[str, Any]:
    """The records the field holds now, by identity — read only when a mapping names one.

    in      Order.lines holding l1 and l2, [{"id": "l1", "qty": 5}]   →  {"l1": line l1, "l2": …}
    in      the same, [{"qty": 5}]                                      →  {}   nothing to match
    """
    identity = _identity_of(kind)
    if not identity or not any(isinstance(one, Mapping) and identity in one for one in value):
        return {}
    try:
        current = getattr(record, name)
    except exceptions.RelationNotResolved as error:
        raise exceptions.ProgrammingError(
            f"{type(record).__name__}.{name} names records by {identity}, and they were not "
            "read: read them inside context(), or name them in the criteria's specification"
        ) from error
    held = (
        current
        if isinstance(current, (list, EntityCollection))
        else ([] if current is None else [current])
    )
    return {str(getattr(one, identity)): one for one in held}


def _records(
    owner: type,
    name: str,
    kind: type,
    value: list[Any],
    made: Callable[[Mapping[str, Any]], Any],
) -> list[Any]:
    """Each item of a list of records as the field holds it, in order.

        in      [{"qty": 2}, <InvoiceLine l1>]    →  [InvoiceLine(qty=2), <InvoiceLine l1>]
        in      ["l1"]                            →  InvalidValue pointing at lines/0
        in      [{"id": "0192…", "qty": "x"}]     →  InvalidValue pointing at lines/0192…/qty

    1. A mapping is a record to make — built, or a held one edited (`made`).
    2. A record of the line's class is taken as it is.
    3. Anything else — an id, a number — is refused: a list of records holds records. An id
       of another aggregate is read as its record before `apply_values` (`EntityReads.referenced`)
       only where the store names it by id; here it would be held as a bare value.
    Final: the records; a refusal inside one points at it (`within`) by its identity — the one
    the mapping names, or the record's — and by its position when it has none.
    """
    identity = _identity_of(kind)
    records: list[Any] = []
    for index, one in enumerate(value):
        try:
            if isinstance(one, Mapping):
                records.append(made(one))
            elif isinstance(one, kind):
                records.append(one)
            else:
                raise exceptions.InvalidValue(
                    f"{owner.__name__}.{name} holds {kind.__name__} records, given as a "
                    f"mapping or as the record; it was given {one!r}",
                    (),
                )
        except exceptions.InvalidValue as error:
            named = (
                (
                    one.get(identity)
                    if isinstance(one, Mapping)
                    else getattr(one, identity, None)
                )
                if identity
                else None
            )
            raise error.within(name, str(named) if named else index) from error
    return records


def _as_declared(annotation: Any, records: list[Any]) -> Any:
    """Built records as their field declares them: the whole collection for one declared
    `EntityCollection[…]`, the list for one declared `list[…]`."""
    collection = collection_class(annotation)
    return collection.whole(records) if collection is not None else records


def sent_whole(owner: type, name: str, value: Any) -> Any:
    """A list of records as a form sends it: the list itself, or the collection a reading
    answered — `{items, count, cursor}` — sent back whole, as the records it holds. A page of it
    is refused: written back, it would remove every record it did not bring. What an answer
    writes of a relation nobody read — empty, neither counted nor a page — is `UNREAD`: sent
    back, it takes nothing out.

        [{"qty": 2}]                                                  ->  [{"qty": 2}]
        {"items": [{"qty": 2}], "count": {"value": 1, "exact": true}}   ->  [{"qty": 2}]
        {"items": [l1, l2], "count": {"value": 30, …}, "cursor": "…"}    ->  InvalidValue
        {"items": [], "count": {"value": 0, "exact": true}}              ->  []
        {"items": [], "count": null, "cursor": null}                     ->  UNREAD
    """
    if not isinstance(value, Mapping) or "items" not in value:
        return value
    items = value.get("items")
    if not isinstance(items, list):
        raise exceptions.InvalidValue(
            f"{owner.__name__}.{name} holds records: send them as a list", (name,)
        )
    if not items and {"count", "cursor"} <= value.keys():
        if value["count"] is None and value["cursor"] is None:
            return UNREAD
    count = value.get("count")
    counted = count if isinstance(count, Mapping) else {}
    total = counted.get("value", len(items))
    # A page says so with its cursor, or with a floor for a count. An exact count above what it
    # holds is a whole collection a form edited — a record removed, the count left as it read it.
    partial = value.get("cursor") is not None or counted.get("exact", True) is False
    if partial:
        raise exceptions.InvalidValue(
            f"{owner.__name__}.{name} was sent as a page — {len(items)} of "
            f"{'at least ' if counted.get('exact', True) is False else ''}{total} — and a page "
            "written back would remove every record it did not bring: send all of them",
            (name,),
        )
    return items


def _read(record: Any, name: str, annotation: Any, value: Any) -> Any:
    """`value` as the field `name` of `record` holds it.

    in      list[InvoiceLine], [{"qty": 2, "price": "10"}]   →  [InvoiceLine(qty=2, price=10)]
    in      list[InvoiceLine], [{"id": "l1", "qty": 5}]      →  [the held line l1, qty now 5]
    in      Decimal, "50"                                     →  Decimal("50")
    in      ByTenant[Decimal], "11", in acme                 →  the held values, acme's now 11

    in      list[InvoiceLine], what an answer wrote of lines nobody read   →  UNREAD

    A value per tenant sent as one is the tenant in play's: the others the record holds stay.
    """
    owner = type(record)
    per_tenant = by_tenant_value(annotation)
    if per_tenant is not None:
        held = getattr(record, name, None)
        merged = (
            ByTenant(held.values, held.default) if isinstance(held, ByTenant) else ByTenant()
        )
        merged.set(_read(record, name, per_tenant | None, value))
        return merged
    base = without_optional(annotation)
    kind, many = records_class(base)
    if many and kind is not None and _is_record_class(kind):
        value = sent_whole(owner, name, value)
        if value is UNREAD:
            return UNREAD
        if isinstance(value, list):
            held = _held_by_identity(record, name, kind, value)
            tied = _tied_to(record, name, kind)
            built = _records(
                owner,
                name,
                kind,
                value,
                lambda one: _edited_or_built(kind, {**one, **tied}, held),
            )
            return _as_declared(base, built)
    if _is_record_class(base) and isinstance(value, Mapping):
        held = _held_by_identity(record, name, base, [value])
        try:
            return _edited_or_built(base, value, held)
        except exceptions.InvalidValue as error:
            raise error.within(name) from error
    try:
        return adapter_of(annotation).validate_python(value)
    except ValidationError as error:
        raise exceptions.InvalidValue(
            f"{owner.__name__}.{name} cannot take {value!r}: {error.errors()[0]['msg']}",
            (name,),
        ) from error


def _built(kind: type, values: Mapping[str, Any]) -> Any:
    """A new nested record built through its own constructor, each value read as its field's
    type. Nothing else the framework writes comes with it; the identity it names, it takes —
    the one the form minted for it. A field the execution may not read is refused whatever its
    value, one it may not change when the value differs from what the record is built with
    otherwise (`FieldAccess`) — as `apply_values` holds a stored record."""
    identity = _identity_of(kind)
    adopted = values.get(identity) if identity else None
    values = {name: one for name, one in values.items() if not (adopted and name == identity)}
    annotations = model_of(kind).annotations
    unknown = [name for name in values if name not in annotations]
    if unknown:
        raise exceptions.InvalidValue(
            f"{kind.__name__} has no field {', '.join(unknown)} to assign", (unknown[0],)
        )
    written = sorted(set(values) & model_of(kind).framework_fields)
    if written:
        raise exceptions.InvalidValue(
            f"{kind.__name__}.{', '.join(written)} is written by the framework, not assigned",
            (written[0],),
        )
    access = FieldAccess.current()
    hidden = [name for name in values if name in access.unreadable(kind)]
    if hidden:
        raise access.refusal(kind, hidden[0], True)
    read = {name: _plain(kind, name, annotations[name], one) for name, one in values.items()}
    read = {name: one for name, one in read.items() if one is not UNREAD}
    try:
        built = kind(**read)
    except TypeError as error:
        raise exceptions.InvalidValue(
            f"{kind.__name__} cannot be built from {dict(values)!r}: {error}", ()
        ) from error
    refused = sorted(access.unwritable(kind) & read.keys())
    if refused:
        try:
            plain = kind(**{name: one for name, one in read.items() if name not in refused})
        except TypeError:
            plain = None
        for name in refused:
            if plain is None or getattr(plain, name) != getattr(built, name):
                raise access.refusal(kind, name, True)
    if adopted:
        setattr(built, identity, adopted)
    return built


def _edited_or_built(kind: type, values: Mapping[str, Any], held: dict[str, Any]) -> Any:
    """The held record a mapping names by its identity, edited in place; or a new one, under
    the identity it names when it names one."""
    identity = _identity_of(kind)
    found = held.get(str(values[identity])) if identity and identity in values else None
    if found is None:
        return _built(kind, values)
    apply_values(found, {name: one for name, one in values.items() if name != identity})
    return found


def _plain(kind: type, name: str, annotation: Any, value: Any) -> Any:
    """A value for a record being built: nothing is held yet, so every nested one is new;
    `UNREAD` when the form says nothing of the field."""
    base = without_optional(annotation)
    held, many = records_class(base)
    if many and held is not None and _is_record_class(held):
        value = sent_whole(kind, name, value)
        if value is UNREAD:
            return UNREAD
        if isinstance(value, list):
            return _as_declared(
                base, _records(kind, name, held, value, lambda one: _built(held, one))
            )
    if _is_record_class(base) and isinstance(value, Mapping):
        try:
            return _built(base, value)
        except exceptions.InvalidValue as error:
            raise error.within(name) from error
    try:
        return adapter_of(annotation).validate_python(value)
    except ValidationError as error:
        raise exceptions.InvalidValue(
            f"{kind.__name__}.{name} cannot take {value!r}: {error.errors()[0]['msg']}",
            (name,),
        ) from error


def _holds_whole(record: Any, name: str) -> bool:
    """Whether `record` holds the field `name` whole, answered without reading anything.

    A plain field is held. A relation an adapter manages answers for itself (`holds_whole`):
    not loaded, cut by a specification or assigned blind is not held whole.
    """
    attribute = relation_attribute(type(record), name)
    return attribute.holds_whole(record) if attribute is not None else True


def _held_in_part(record: Any, name: str) -> str:
    """How `record` holds part of the relation `name` — `"cut"`, `"blind"` — or `""`, answered
    without reading anything. A plain field, and a relation never read, hold no part."""
    attribute = relation_attribute(type(record), name)
    return attribute.held_in_part(record) if attribute is not None else ""


def _why_not_run(record: Any, names: Iterable[str]) -> str:
    """Why a rule of `record` cannot be run over the relations it reads, and the way out, in
    words — `""` when each is held whole, or nobody read it.

        lines read with a filter    ->  "Sale.lines is held cut: read lines whole — inside
                                         context(), or with a specification that does not …"
        customer_id given anew      ->  "Sale.customer is not the one customer_id names: assign
                                         it beside customer_id, or read it again inside …"
    """
    owner = type(record).__name__
    for name in names:
        attribute = relation_attribute(type(record), name)
        if attribute is None:
            continue
        if attribute.outdated(record):
            key, _ = model_of(type(record)).foreign_keys[name]
            return (
                f"{owner}.{name} is not the one {key} names: assign it beside {key}, or read it "
                "again inside context()"
            )
        if how := attribute.held_in_part(record):
            return (
                f"{owner}.{name} is held {how}: read {name} whole — inside context(), or with a "
                "specification that does not filter or page it"
            )
    return ""


def held_records(record: Any, name: str) -> int:
    """How many records `record` holds in the field `name`, answered without reading anything:
    a relation nobody read holds none.

        held_records(Sale(lines=[desk, chair]), "lines")    ->  2
        held_records(a sale read without its lines, "lines") ->  0
        held_records(Sale(customer=acme), "customer")       ->  1
    """
    value = held_value(record, name)
    if value is UNREAD or value is None:
        return 0
    if isinstance(value, (list, tuple, EntityCollection)):
        return len(value)
    return 1


def _warn_unread(record: Any, method: str, error: exceptions.RelationNotResolved) -> None:
    """A computation or a check of a form's record read a relation nobody read: it is left out,
    and what it reads and does not declare is named — a form reads what the rules declare."""
    logger.warning(
        f"{type(record).__name__}.{method} is left out: {error}. Name what it reads in its "
        "declaration, and a form reads it"
    )


@dataclasses.dataclass
class _Pass:
    """One run over an aggregate and the records it owns.

    `saving` is a save: what reads a relation the record does not hold whole is skipped, no
    editable computation runs, and a failed check is collected in `failures` to refuse.
    Otherwise a failed check is warned to the form — and checks run at all only when `checking`:
    inside `read_only()`, where a warning has somewhere to go.

    `root` is the record the pass was asked for, by its `id()`; the others are what it holds.
    `decided` is what a write of one row decides of it (an upsert): a rule that reads, or a
    computation that writes, any other field of it is left out, silently — the write refused it
    already, or the call skips the rules and said so.
    """

    saving: bool
    checking: bool
    failures: list[exceptions.InvalidValue] = dataclasses.field(default_factory=list)
    seen: set[int] = dataclasses.field(default_factory=set)
    decided: frozenset[str] | None = None
    root: int | None = None

    def left_out(self, record: Any, names: Iterable[str]) -> bool:
        """Whether any of `names` of `record` is outside what this write decides."""
        if self.decided is None or id(record) != self.root:
            return False
        return any(name not in self.decided for name in names)


def _split(owner: type, changed: Sequence[str]) -> tuple[set[str], dict[str, list[str]]]:
    """The fields of `owner` a change names, and what it names inside the records each holds.

        _split(Invoice, ["discount", "lines.2.qty", "lines.3"])
            ->  ({"discount"}, {"lines": ["2.qty", "3"]})

    A name that is not a field of `owner` is refused, naming it: the change came from a form.
    """
    named: set[str] = set()
    inside: dict[str, list[str]] = {}
    for one in changed:
        head, dot, rest = one.partition(".")
        if dot:
            inside.setdefault(head, []).append(rest)
        else:
            named.add(head)
    unknown = (
        sorted((named | set(inside)) - set(model_of(owner).annotations)) if changed else []
    )
    if unknown:
        raise exceptions.ClientError(
            f"{owner.__name__} has no field {', '.join(unknown)} to recompute"
        )
    return named, inside


def paths_by_record(paths: Sequence[str]) -> dict[str, list[str]]:
    """What a change names inside each record of a list, by the record it names first — its
    identity, or its position for a record that has none: `"0192….qty"` is `qty` of the line
    `0192…`, `"2"` the third whole (`""`).

        paths_by_record(["0192….qty", "0192….price", "2"])
            ->  {"0192…": ["qty", "price"], "2": [""]}
    """
    found: dict[str, list[str]] = {}
    for path in paths:
        key, _, rest = path.partition(".")
        found.setdefault(key, []).append(rest)
    return found


def _ran(
    record: Any,
    computations: tuple[Computation, ...],
    reached: set[str],
    every: bool,
    run: _Pass,
) -> tuple[str, ...]:
    """Runs, in order, the computations of `record` the pass asks for, and answers the fields
    whose value moved.

    1. A computation runs when `every` asks for all of them or a change reached a field it
       reads; an editable one only when a change reached it, and never in a save — it proposes
       a value, and the one typed over it is the one stored.
    2. One that reads a relation the record holds in part, or one its key no longer names, is
       skipped and its field retains what it holds, in a form as in the save of it: the two agree,
       and it is said with the way out (`_why_not_run`). One that reads a relation nobody asked
       for is skipped too, in silence in a save. In a form it is said (`_warn_unread`) when a
       change reached it, or the record is the root: the total of a customer over orders this
       reading did not bring stays as it is stored. Outside both it is the code's mistake, raised.
    3. A field computed because a change reached it is reached in turn, so what reads it follows.
    Final: the fields whose value moved.
    """
    moved: list[str] = []
    for computation in computations:
        reaches = not reached.isdisjoint(computation.depends)
        if computation.editable:
            if run.saving or not reaches:
                continue
        elif not (every or reaches):
            continue
        if run.left_out(record, (*computation.depends, computation.field)):
            continue
        partial = [name for name in computation.depends if not _holds_whole(record, name)]
        why = _why_not_run(record, partial)
        if why and (run.saving or run.checking):
            logger.warning(
                f"{type(record).__name__}.{computation.field} is not recomputed"
                f"{' on save' if run.saving else ''}, and its stored value may not match. {why}"
            )
            continue
        if partial and run.saving:
            continue
        try:
            value = getattr(record, computation.method)()
        except exceptions.RelationNotResolved as error:
            if not run.saving and (reaches or id(record) == run.root):
                if not run.checking:
                    raise
                _warn_unread(record, computation.method, error)
            continue
        before = getattr(record, computation.field, None)
        setattr(record, computation.field, value)
        if reaches:
            reached.add(computation.field)
        if differs(value, before):
            moved.append(computation.field)
    return tuple(moved)


def _checked(
    record: Any, checks: tuple[Check, ...], reached: set[str], whole: bool, run: _Pass
) -> None:
    """Runs the checks of `record` the pass asks for: each failure collected to refuse, in a
    save, or warned to the form.

    1. A check runs when `whole` asks for all of them or a change reached a field it watches.
    2. One that watches a relation the record holds in part, or one its key no longer names, is
       skipped, in a form as in the save of it: a rule over lines nobody read whole cannot be
       judged, and they may break it unseen, so that skip is said (`_why_not_run`). One that
       watches a relation nobody read is skipped too: in silence in a save, since what nobody read
       cannot have changed; said in a form (`_warn_unread`).
    3. A failure with no path points at the first field the check watches; where the record
       sits in the aggregate goes in front (`located`), so a line's failure reaches its cell.
       Either way it names its rule (`Sale.delivery_when_confirmed`); a warning says the save
       would refuse it (`blocks_save`).
    """
    owner = type(record).__name__
    for one in checks:
        if not (whole or not reached.isdisjoint(one.watches)):
            continue
        if run.left_out(record, one.watches):
            continue
        partial = [name for name in one.watches if not _holds_whole(record, name)]
        if why := _why_not_run(record, partial):
            logger.warning(
                f"{owner}.{one.method} is not checked{' on save' if run.saving else ''}. {why}"
            )
        if why or (partial and run.saving):
            continue
        try:
            getattr(record, one.method)()
        except exceptions.RelationNotResolved as error:
            if not run.saving:
                _warn_unread(record, one.method, error)
        except exceptions.InvalidValue as error:
            path = located(error.path or one.watches[:1])
            rule = f"{owner}.{one.method}"
            if run.saving:
                run.failures.append(
                    exceptions.InvalidValue(str(error), path, error.field, rule)
                )
            else:
                warn_form_at(str(error), path, rule, True)


def _moved_inside(
    record: Any, name: str, paths: list[str], whole: bool, judged: bool, run: _Pass
) -> bool:
    """Whether a computation moved in the records `record` holds in `name`, once each ran its
    own tree (`_tree`); `paths` is what the change names inside the field.

    1. Every computation of each runs, and the checks a path names inside it — or all of them,
       when the pass or the change took the field `whole`. Records a save of `record` does not
       write — another aggregate's (`holds_parts`) — are computed but not judged: their rules
       are their own save's.
    2. Its warnings and failures point at it: by its identity when it is an entity
       (`("lines", "0192…")`), the same line wherever it moves, by its position when it is a
       plain value (`("lines", 2)`). A path names a record either way.
    Final: a path that names no record is refused, showing the form it takes.
    """
    value = getattr(record, name)
    judged = judged and holds_parts(type(record), name)
    if not isinstance(value, (list, EntityCollection)):
        if not dataclasses.is_dataclass(value) or isinstance(value, type):
            return False
        inner = [path for path in paths if path]
        with warnings_at((name,)):
            return bool(_tree(value, inner, True, whole or "" in paths, judged, run))
    keyed = paths_by_record(paths)
    unnamed = set(keyed)
    moved = False
    for index, one in enumerate(value):
        if not dataclasses.is_dataclass(one) or isinstance(one, type):
            continue
        identity = _identity_of(type(one))
        key: str | int = str(getattr(one, identity)) if identity else index
        within = keyed.get(str(key), [])
        if identity:
            within = [*within, *keyed.get(str(index), [])]
        unnamed -= {str(key), str(index)}
        inner = [path for path in within if path]
        with warnings_at((name, key)):
            if _tree(one, inner, True, whole or "" in within, judged, run):
                moved = True
    if unnamed:
        raise exceptions.ClientError(
            f"{type(record).__name__}.{name}.{min(unnamed)} names no record of {name}: one is "
            f"named by its identity — by its position when it has none —, as in {name}.2.qty"
        )
    return moved


def _tree(
    record: Any,
    changed: Sequence[str],
    every: bool,
    whole: bool,
    judged: bool,
    run: _Pass,
) -> tuple[str, ...]:
    """The computations and checks of `record` and of the records it owns, innermost first —
    what both `recompute` and `recompute_whole` run.

    1. A record already visited answers nothing: a cycle of references ends here.
    2. What the change names: fields of the record, and paths inside the records it holds
       (`lines.0192….qty`); each of those fields is reached, and so is the record a key names
       (`foreign_keys`): a change of `customer_id` is one of `customer`.
    3. Each owned field (`owned`) the record holds, whole or in part: each line's own amount
       reads only the line, so its records are computed either way (`_moved_inside`); what reads
       the relation is decided in `_ran`. When one of them moved and the change named fields,
       the owned field is reached, so what sums it runs.
    4. Its computations run (`_ran`), then, when the pass checks and `record` is `judged`, its
       checks (`_checked`).
    Final: the computed fields of `record` that moved.
    """
    if id(record) in run.seen:
        return ()
    run.seen.add(id(record))
    model = model_of(type(record))
    named, inside = _split(type(record), changed)
    pointed = {name for name, (key, _) in model.foreign_keys.items() if key in named}
    reached = named | set(inside) | pointed
    for name in model.owned:
        if run.left_out(record, (name,)):
            continue
        if not (_holds_whole(record, name) or _held_in_part(record, name)):
            continue
        paths = inside.get(name, [])
        moved = _moved_inside(record, name, paths, whole or name in named, judged, run)
        if moved and not every:
            reached.add(name)
    moved_here = _ran(record, model.computations, reached, every, run)
    if run.checking and judged:
        _checked(record, model.checks, reached, whole, run)
    return moved_here


def recompute(record: Any, changed: Iterable[str] = ()) -> tuple[str, ...]:
    """Run, in order, every computation the change reaches — the records inside it first — and
    answer the fields of `record` it changed; inside `read_only()`, warn the form of every check
    the change reaches.

        in      Invoice, ("discount",)          →  total runs; subtotal does not
        in      Invoice, ("lines",)             →  each line's amount, then subtotal, then total
        in      Invoice, ("lines.2.product",)   →  the third line's editable price, then the rest
        in      Invoice, ()                     →  every computation, no check

    1. A name in `changed` that is not a field is refused, naming it; a path names a field of a
       record the aggregate owns, by the record's identity (`lines.0192….qty`) — by its position
       when it has none (`lines.2.qty`).
    2. The records it owns are computed first, whole (`owned`): a line's amount before the
       subtotal that sums it; a field whose records moved is reached.
    3. With `changed` empty every computation of the record runs, in order, but no editable one
       and no check: nothing was changed yet.
    4. Otherwise a computation runs when it reads a field the change reached; its own field is
       then reached too, so a computation of a computation follows. An editable one runs only so.
    5. Inside `read_only()`, each check whose fields the change reached warns the form when it
       fails (`FormWarning`); outside it no check runs — the save checks them all.
    Final: the computed fields of `record` whose value moved.
    """
    asked = list(changed)
    run = _Pass(saving=False, checking=is_read_only(), root=id(record))
    return _tree(record, asked, not asked, False, True, run)


def skipping_checks(entity: type, doing: str = "saved without its checks") -> bool:
    """Whether this call writes past the rules of `entity` (`ContextKey.SKIP_CHECKS`): said once
    per execution, entity and what was done, with the reason and who asked, so a skipped rule is
    never silent — outside an execution, once per thread for the same reason.

        # billing.context({ContextKey.SKIP_CHECKS: "legacy import 2026-11"}), user ana, 10 000 saves
        ->  True for each; one warning: "Sale saved without its checks: legacy import
            2026-11 (asked by ana)"
        # the same call, then update_all over Sale
        ->  True; one more warning: "Sale written by update_all past its rules — …: legacy
            import 2026-11 (asked by ana)"

    It is the one switch every write reads — `save`, `upsert`, `update_all`, `remove_all`.
    """
    context = use_context()
    reason = context.get(ContextKey.SKIP_CHECKS)
    if not reason:
        return False
    said = (context.get(ContextKey.EXECUTION_ID), entity.__name__, doing, reason)
    if _SKIPPED.get() != said:
        _SKIPPED.set(said)
        logger.warning(
            f"{entity.__name__} {doing}: {reason} "
            f"(asked by {context.get(ContextKey.USER_ID) or 'nobody named'})"
        )
    return True


def recompute_whole(record: Any) -> tuple[str, ...]:
    """Every computation of the record, the records it owns first, then every check — what a save
    runs, so a total over its lines reads lines already computed and a broken rule is refused.

    in      Sale(lines=[Line(qty=2, price=10, amount=0)], subtotal=0)
    out     Line.amount = 20, then Sale.subtotal = 20

    **A save never reads, and never computes or checks over a relation it does not hold whole.**
    A computation that reads a relation not loaded, cut by a specification, or assigned without
    a whole reading behind it is skipped and retains its stored value; a computation that reads
    it computes from that stored value; a check that watches it is not judged. A relation never
    read cannot have changed, so that skip is silent; one held in part may have, and a customer
    whose key was given anew is another one: a warning names the field, the relation and how to
    read it. The records held are computed either
    way. An editable computation does not run: what the user typed is stored. An aggregate with
    no computations and no checks is not looked into at all.

    Raises `ChecksFailed` with every failure — the lines' first — when any check failed, unless
    the call skips the checks (`ContextKey.SKIP_CHECKS`, logged).
    """
    run = _Pass(saving=True, checking=not skipping_checks(type(record)))
    moved = _tree(record, (), True, True, True, run)
    if run.failures:
        raise exceptions.ChecksFailed(tuple(run.failures))
    return moved


def recompute_row(
    record: Any, decided: Iterable[str], verb: str = "upsert"
) -> tuple[str, ...]:
    """What a save runs, over the one row a write decides of `record` — an upsert's: every
    computation and every check that reads only fields in `decided`, the records held in a
    decided field first.

        in      Rate(currency="USD", per_usd=7), decided: the columns of rate
        out     ("cents",) — Rate.cents_of computed; Rate.positive_rate judged
        in      Rate(currency="USD", per_usd=0)
        out     ChecksFailed(("per_usd",) "A rate is at least one")

    A rule that reads a field outside `decided` — a relation, whose records live in other rows —
    is left out here: the write refuses it before calling this (`bulk_rules.keep_or_skip`),
    unless the call skips the rules, which it then said. Raises `ChecksFailed` like
    `recompute_whole`, and skips the checks the same way (`ContextKey.SKIP_CHECKS`, logged as
    written by `verb`).
    """
    run = _Pass(
        saving=True,
        checking=not skipping_checks(type(record), f"written by {verb} without its checks"),
        decided=frozenset(decided),
        root=id(record),
    )
    moved = _tree(record, (), True, True, True, run)
    if run.failures:
        raise exceptions.ChecksFailed(tuple(run.failures))
    return moved
