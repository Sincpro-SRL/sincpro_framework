"""The record a form edits: what is read of the stored one, the copy the form works on, how it is
told and what a draft of it saves.

    reading = with_rule_relations(Sale, detail_of(Sale) or Criteria())
    reading = with_sent_relations(Sale, reading, [values])
    copied(sale)                    another sale, holding what the stored one holds
    dumped(sale, reading)           the sale as a form is told it: its values, its lines
    draft_values(Sale, was, now)    what a draft of it saves

Context: a preview, a draft, an edit and an import work on one record the same way, and agree on
four things. **The parts a record owns are whole**: a list a form sends is every line there is, so
what it is compared with is every line stored. **What nobody read is not told**: a relation left
unread is absent, never an empty list — sent back, that list would take out what it never showed.
**What belongs to another aggregate is read, never taken from the form**: a key names it. **An
empty list says something only when there is something it can say**: the record holds the relation,
`changed` names it, or its count says how many there were.
"""

import copy
import dataclasses
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import Any, Literal

from sincpro_framework.ddd.criteria import (
    Condition,
    Criteria,
    Expression,
    FromField,
    Pagination,
    Specification,
    Through,
)
from sincpro_framework.ddd.editing.editing import holds_parts, paths_by_record
from sincpro_framework.ddd.entity.entity_collection import (
    EntityCollection,
    identity_name,
)
from sincpro_framework.ddd.entity.entity_meta import collection_class, related_class
from sincpro_framework.ddd.entity.relation_attribute import (
    UNREAD,
    held_value,
    relation_attribute,
)
from sincpro_framework.ddd.entity.relations import EVERY_RELATED
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.query import (
    cut_record,
    writing_out,
    written_list,
    written_values,
)
from sincpro_framework.ddd.stored_file import linking


def with_relations(criteria: Criteria, nodes: Mapping[str, Criteria]) -> Criteria:
    """`criteria`, also bringing the relations of `nodes`, and inside each one the ones its node
    names. What it named already stays as it named it, and it comes back as it is when nothing is
    missing.

        # Sale: DEFAULT_READING names customer_id
        with_relations(Criteria(specification={"customer_id": {}}), {"lines": Criteria()})
            ->  Criteria(specification={"customer_id": {}, "lines": {}})
    """
    named = criteria.specification.root if criteria.specification is not None else {}
    read = dict(named)
    for name, node in nodes.items():
        held = named.get(name)
        if held is None:
            read[name] = node
        elif node.specification is not None:
            read[name] = with_relations(held, node.specification.root)
    if read == named:
        return criteria
    return criteria.model_copy(update={"specification": Specification(read)})


def relations_in_filter(entity: type, expression: Expression | None) -> dict[str, Criteria]:
    """The relations of `entity` a filter looks into, each with the ones it looks into inside: what
    a record in hand holds for the filter to be judged over it.

        relations_in_filter(Sale, customer through (group through (code = "A")))
            ->  {"customer": Criteria(specification={"group": {}})}
        relations_in_filter(Sale, discount > 10)    ->  {}
    """
    if expression is None:
        return {}
    model = model_of(entity)
    asked = Criteria()

    def leaf(condition: Condition) -> Condition:
        """A condition on the relation itself, as in `customer is null`."""
        nonlocal asked
        compared = condition.value.name if isinstance(condition.value, FromField) else None
        for name in (condition.field, compared):
            if name in model.relations:
                asked = with_relations(asked, {name: Criteria()})
        return condition

    def crossed(node: Through) -> Through:
        """A crossing: the relation, with what the filter looks into inside its records."""
        nonlocal asked
        related, _ = related_class(model.annotations.get(node.through))
        if node.through in model.relations and related is not None:
            inside = with_relations(Criteria(), relations_in_filter(related, node.selection))
            asked = with_relations(asked, {node.through: inside})
        return node

    expression.mapped(leaf, crossed)
    return asked.specification.root if asked.specification is not None else {}


def _whole(entity: type, name: str, node: Criteria) -> Criteria:
    """`node`, asking for every record of a relation a save of `entity` writes — its parts, the
    pairs of a many-to-many. A node that filters or pages them says which ones a form shows, and
    so does a page the relation declares: those stay as they are."""
    attribute = relation_attribute(entity, name)
    if attribute is None or not attribute.written_with(entity):
        return node
    scope = attribute.declared().scope
    if (
        node.expression is not None
        or node.pagination.asked
        or (scope is not None and scope.pagination.asked)
    ):
        return node
    return node.model_copy(update={"pagination": Pagination(limit=EVERY_RELATED)})


def with_rule_relations(
    entity: type, criteria: Criteria, above: tuple[type, ...] = ()
) -> Criteria:
    """`criteria` as a form reads a record of `entity`: what it names, the parts whole, and every
    relation the computations, the checks and the hints of the class read — at every level of what
    the record owns.

        # Sale: DEFAULT_READING names customer_id; subtotal ← lines; a line's amount ← product
        with_rule_relations(Sale, Criteria(specification={"customer_id": {}}))
            ->  Criteria(specification={"customer_id": {}, "lines": <every one, with its product>})
        with_rule_relations(Sale, Criteria(specification={"lines": {"pagination": {"limit": 9}}}))
            ->  nine lines: the reading says so, and a total over nine of ninety is left out

    1. The relations the class's own rules read: what a computation depends on, a check watches or
       the condition of a hint looks into; and the parts that compute or check something themselves.
       A list of another aggregate that computes something is not this record's to compute: it is
       read only when a rule names it.
    2. Each relation the criteria then names: the ones a save writes, whole (`_whole`); the parts,
       with what their own rules read. `above` are the classes on the way down: a part of one of
       them is read only when the criteria names it, so a tree of one class ends.
    Final: the criteria — as it came when nothing is missing.
    """
    model = model_of(entity)
    presented = model.presented
    declared = {
        name
        for names in (
            *(one.depends for one in model.computations),
            *(one.watches for one in model.checks),
        )
        for name in names
    }
    read: dict[str, Criteria] = {}
    for name in model.owned:
        part = holds_parts(entity, name)
        if part and related_class(model.annotations[name])[0] in above:
            continue
        if part or name in declared:
            read[name] = Criteria()
    asked = with_relations(criteria, read)
    for hints in (presented.readonly_when, presented.required_when, presented.visible_when):
        for condition in hints.values():
            asked = with_relations(asked, relations_in_filter(entity, condition))
    if asked.specification is None:
        return criteria
    nodes: dict[str, Criteria] = {}
    for name, node in asked.specification.root.items():
        node = _whole(entity, name, node)
        if relation_attribute(entity, name) is not None and holds_parts(entity, name):
            kind, _ = related_class(model.annotations[name])
            if kind is not None:
                node = with_rule_relations(kind, node, (*above, entity))
        nodes[name] = node
    if criteria.specification is not None and nodes == criteria.specification.root:
        return criteria
    return criteria.model_copy(update={"specification": Specification(nodes)})


def _items(value: Any) -> list[Any] | None:
    """The records of a list as a form, an answer or a draft writes it — the array, or the `items`
    of a page —; `None` for any other value, which `apply_values` judges."""
    held = value.get("items") if isinstance(value, Mapping) else value
    return held if isinstance(held, list) else None


def _with_items(value: Any, items: list[Any]) -> Any:
    """The same list, or the same page, holding `items`."""
    return {**value, "items": items} if isinstance(value, Mapping) else items


def _emptied(value: Any) -> bool:
    """Whether an empty page says there were records in it: whoever sent it took them all out."""
    count = value.get("count") if isinstance(value, Mapping) else None
    return isinstance(count, Mapping) and bool(count.get("value"))


def without_unread_lists(
    kind: type,
    values: Mapping[str, Any],
    reading: Specification | None,
    changed: Sequence[str] = (),
) -> dict[str, Any]:
    """The values without each empty list that says nothing: of a relation `reading` does not
    bring, that `changed` does not name, and whose count does not say there were records in it.

        # Order: its form reads the lines, and nothing reads the taxes of a line
        without_unread_lists(Order, {"lines": [{"id": "l1", "taxes": []}]}, reading)
            ->  {"lines": [{"id": "l1"}]}
        without_unread_lists(Order, {"lines": [{"id": "l1", "taxes": []}]}, reading,
                             ["lines.l1.taxes"])
            ->  as it came: the form took the taxes out
        without_unread_lists(Order, {"lines": []}, reading)     ->  as it came: every line out
        without_unread_lists(Order, {"lines": []}, None)        ->  {}      a draft says how many

    Context: a list a form sends is every record there is, and an empty one takes them all out. A
    client that fills a list it was never told of with nothing — a class whose fields have
    defaults — would delete what it never saw. A store that manages no relation (memory) holds
    every record whole, and says nothing here.
    """
    if not model_of(kind).relations:
        return dict(values)
    written: dict[str, Any] = {}
    for name, value in values.items():
        attribute = relation_attribute(kind, name)
        items = _items(value)
        if attribute is None or items is None or not attribute.written_with(kind):
            written[name] = value
            continue
        node = reading.root.get(name) if reading is not None else None
        if not items and node is None and name not in changed and not _emptied(value):
            continue
        related, _ = related_class(model_of(kind).annotations.get(name))
        if related is not None and holds_parts(kind, name):
            inside = paths_by_record(
                [path.partition(".")[2] for path in changed if path.startswith(f"{name}.")]
            )
            identity = identity_name(related)
            nested = node.specification if node is not None else None
            value = _with_items(
                value,
                [
                    (
                        without_unread_lists(
                            related,
                            one,
                            nested,
                            [
                                *inside.get(str(one.get(identity)), []),
                                *inside.get(str(index), []),
                            ],
                        )
                        if isinstance(one, Mapping)
                        else one
                    )
                    for index, one in enumerate(items)
                ],
            )
        written[name] = value
    return written


def with_sent_relations(
    entity: type, criteria: Criteria, values: Sequence[Mapping[str, Any]]
) -> Criteria:
    """`criteria`, also bringing whole each relation the values a form sends write: the lines its
    reading does not name, the lines of a line. What a form sends of them is every one there is,
    and is compared with every one stored.

        # Order: DEFAULT_READING names no relation
        with_sent_relations(Order, Criteria(), [{"lines": [{"id": "l1", "qty": 2}]}])
            ->  Criteria(specification={"lines": <every one>})
        with_sent_relations(Order, Criteria(), [{"discount": "5"}])    ->  as it came

    The values say what they mean already (`without_unread_lists`): an empty list left in them
    takes every record out. A relation the reading pages or filters stays as it says (`_whole`).
    """
    relations = model_of(entity).relations
    sent = [name for name in dict.fromkeys(one for each in values for one in each)]
    read: dict[str, Criteria] = {}
    for name in sent:
        attribute = relation_attribute(entity, name) if name in relations else None
        if attribute is None or not attribute.written_with(entity):
            continue
        held = [items for one in values if (items := _items(one.get(name))) is not None]
        if not held:
            continue
        named = criteria.specification.root if criteria.specification is not None else {}
        node = _whole(entity, name, named.get(name, Criteria()))
        related, _ = related_class(model_of(entity).annotations.get(name))
        if related is not None and holds_parts(entity, name):
            records = [one for items in held for one in items if isinstance(one, Mapping)]
            node = with_sent_relations(related, node, records)
        read[name] = node
    if not read:
        return criteria
    named = criteria.specification.root if criteria.specification is not None else {}
    return criteria.model_copy(update={"specification": Specification({**named, **read})})


def _is_required(field: Any) -> bool:
    """Whether a dataclass field has no default to be built with."""
    return (
        field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING
    )


def _in_progress(value: Any, seen: dict[int, Any]) -> list[int]:
    """The records in `value` whose copy is being built right now — `seen` still holds the
    original itself, not its copy —: whatever points at one waits for its copy."""
    records = value if isinstance(value, (list, EntityCollection)) else [value]
    return [
        id(one)
        for one in records
        if seen.get(id(one)) is one and dataclasses.is_dataclass(one)
    ]


def _place(record: Any, built: Any, name: str, value: Any) -> None:
    """`built` holds `value` in the field `name` the way `record` holds what it was copied from: a
    relation read whole, a page of one, assigned, or never read (`UNREAD`)."""
    attribute = relation_attribute(type(built), name)
    if attribute is not None:
        attribute.hold_as(record, built, value)
    elif value is not UNREAD:
        setattr(built, name, value)


def _copied(
    record: Any, seen: dict[int, Any], pending: dict[int, list[Callable[[], None]]]
) -> Any:
    """One record copied. While its fields are copied it stands for itself in `seen`; whatever
    met it then is pointed at its copy once the copy exists (`pending`).

        Invoice(lines=[Line(invoice=<that invoice>)])
        ->  Invoice'(lines=[Line'(invoice=Invoice')])          the cycle closed on the copies

    1. Not a dataclass: a shallow `copy.copy`.
    2. Met before: its copy — or, while still in progress, the original, fixed up in step 5.
    3. Marked in progress, then what it holds in each field, and in each relation a store
       manages, copied; nothing is read for it, and a relation nobody read is left unread.
    4. Built through its own constructor — `None` for a required field nobody read —, the copy
       put in `seen`, and each relation held on it as the record holds it.
    5. Every field that met a record in progress is copied again once that one's copy exists.
    Final: every point that waited for this record is pointed at the copy, which is answered.
    """
    entity = type(record)
    if not dataclasses.is_dataclass(entity):
        return copy.copy(record)
    if id(record) in seen:
        return seen[id(record)]
    seen[id(record)] = record
    fields = [one for one in dataclasses.fields(entity) if one.init]
    relations = [
        name
        for name in model_of(entity).relations
        if relation_attribute(entity, name) is not None
    ]
    copies: dict[str, Any] = {}
    waiting: dict[str, list[int]] = {}
    for name in dict.fromkeys((*(one.name for one in fields), *relations)):
        value = held_value(record, name)
        if value is UNREAD:
            continue
        copies[name] = _copied_value(entity, name, value, seen, pending)
        awaited = _in_progress(value, seen)
        if awaited:
            waiting[name] = awaited
    built = entity(
        **{
            one.name: copies.get(one.name)
            for one in fields
            if one.name in copies or _is_required(one)
        }
    )
    seen[id(record)] = built
    for name in relations:
        _place(record, built, name, copies.get(name, UNREAD))

    def copied_again(name: str) -> None:
        """The field copied over, now that a record in it has its copy."""
        value = held_value(record, name)
        _place(record, built, name, _copied_value(entity, name, value, seen, pending))

    for name, awaited in waiting.items():
        for one in awaited:
            if one == id(record):
                copied_again(name)
            else:
                pending.setdefault(one, []).append(partial(copied_again, name))
    for point in pending.pop(id(record), []):
        point()
    return built


def copied(record: Any) -> Any:
    """A new record holding what `record` holds, built through its own constructor — and so is
    every record inside it — so nothing done to it reaches what a store holds: a store in
    memory hands back its own instances.

    in      the stored Invoice(discount=0, lines=[line 1, line 2])
    out     another Invoice(discount=0, lines=[another line 1, another line 2])

    Nothing is read for it. A relation nobody read is not read on the copy either, and a page of
    one is a page there too. A record met twice is copied once, and a back-reference (a line
    pointing at its invoice) points at the copy.
    """
    seen: dict[int, Any] = {}
    pending: dict[int, list[Callable[[], None]]] = {}
    return _copied(record, seen, pending)


def _copied_value(
    owner: type,
    name: str,
    value: Any,
    seen: dict[int, Any],
    pending: dict[int, list[Callable[[], None]]],
) -> Any:
    """What the field `name` of an `owner` holds, copied: a record, a list of them one by one, a
    collection as the same page of the copies. A whole collection held where the class declares a
    `list[…]` is copied as that list, the one the domain's own code works on."""
    if isinstance(value, (list, EntityCollection)):
        records = [_copied_value(owner, name, one, seen, pending) for one in value]
        if isinstance(value, list):
            return records
        declared = collection_class(model_of(owner).annotations.get(name))
        if declared is None and not value.is_partial:
            return records
        return value.with_items(records)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _copied(value, seen, pending)
    return value


def blank(entity: type) -> Any:
    """A new record of `entity` built through its own constructor: each default, and `None`
    for a field the class requires — a form fills it in.

    in      Invoice(partner_id: str, currency_id: str = "BOB")
    out     Invoice(partner_id=None, currency_id="BOB")
    """
    if not dataclasses.is_dataclass(entity):
        return entity()
    return entity(
        **{
            one.name: None
            for one in dataclasses.fields(entity)
            if one.init and _is_required(one)
        }
    )


def promoted(record: Any, extension: type) -> Any:
    """A new record of a class that extends the one of `record`: every field `record` has, and the
    ones the extension adds at their defaults. A relation nobody read on it stays unread.

        promoted(Move(id="0192…", number="F-1"), MoveDelivery)
            ->  MoveDelivery(id="0192…", number="F-1", route=None)
    """
    extended = blank(extension)
    for one in dataclasses.fields(record):
        _place(record, extended, one.name, held_value(record, one.name))
    return extended


def written_for_form(
    record: Any,
    reading: Specification | None,
    mode: Literal["json", "python"],
    access: FieldAccess,
) -> dict[str, Any]:
    """A record as a form is told it: every value, and each relation as the record holds it.

        written_for_form(sale, Specification({"customer": …}), "json", access)
            ->  {"id": "0192…", "discount": "5", …, "customer": {"id": "c1", "name": "ACME"},
                 "lines": [{"id": "l1", "qty": 2, …, "taxes": [{…}]}]}

    1. The values, without those `access` says may not be read — of the record, and of every
       record inside it.
    2. Each relation the record holds; one nobody read is left out, at every level.
       2.1 Its parts, each told the same way, and the records of a many-to-many.
       2.2 The record of another aggregate — the customer — only when the reading names it, cut
           to what its node names: it is shown beside the key the form writes.
    Final: a list in the shape its field declares (`written_list`).
    """
    kind = type(record)
    model = model_of(kind)
    written = written_values(record, model.relations, mode, access, False)
    unreadable = access.unreadable(kind)
    for name in model.annotations:
        if name not in model.relations or name in unreadable:
            continue
        held = held_value(record, name)
        if held is UNREAD:
            continue
        node = reading.root.get(name) if reading is not None else None
        inside = node.specification if node is not None else None
        attribute = relation_attribute(kind, name)
        part = holds_parts(kind, name)
        referenced = attribute is not None and attribute.named_by_id()
        if not part and not referenced and node is None:
            continue
        declared = model.annotations[name]
        if not related_class(declared)[1]:
            written[name] = (
                None
                if held is None
                else (
                    written_for_form(held, inside, mode, access)
                    if part
                    else cut_record(held, inside, None, mode, access)
                )
            )
            continue
        written[name] = written_list(
            held,
            [
                (
                    written_for_form(one, inside, mode, access)
                    if part
                    else cut_record(one, inside, None, mode, access)
                )
                for one in held or ()
            ],
            declared,
            mode,
        )
    return written


def dumped(record: Any, reading: Specification | None = None) -> dict[str, Any]:
    """The record as a form is told it (`written_for_form`), as JSON, held to the fields the
    execution in play may read. A file is written as the record holds it, never as a link: a link
    is another one each time it is made, and this is compared with, and saved.

        dumped(invoice)     ->  {"number": "F-1", ...}    no "lines": nobody read them
    """
    with writing_out(), linking(None):
        return written_for_form(record, reading, "json", FieldAccess.current())


def draft_values(
    kind: type, was: Mapping[str, Any], now: Mapping[str, Any]
) -> dict[str, Any]:
    """What a draft saves of a record: the values `now`, and of its lists only the ones a form
    changed — `was` is the stored record, written the same way. A list a form emptied says how
    many records there were in it, at any level: an empty list of a draft says nothing by itself.

        # the stored order has two lines, and the form changed its discount
        draft_values(Order, {"discount": "0", "lines": [l1, l2]}, {"discount": "5", "lines": [l1, l2]})
            ->  {"discount": "5"}
        # the form took both lines out
        draft_values(Order, {"discount": "0", "lines": [l1, l2]}, {"discount": "0", "lines": []})
            ->  {"discount": "0",
                 "lines": {"items": [], "count": {"value": 2, "exact": True}, "cursor": None}}

    Context: a draft outlives the code that saved it. One saved when a relation nobody read was
    written as an empty list holds lists that were never emptied; applied as they are, they would
    delete what the form never saw.
    """
    model = model_of(kind)
    saved: dict[str, Any] = {}
    for name, value in now.items():
        items = _items(value) if name in model.relations else None
        if items is None:
            saved[name] = value
            continue
        before = was.get(name)
        held = _items(before) or []
        if value == before or not (items or held):
            continue
        if not items:
            saved[name] = {
                "items": [],
                "count": {"value": len(held), "exact": True},
                "cursor": None,
            }
            continue
        related, _ = related_class(model.annotations[name])
        if related is not None and holds_parts(kind, name):
            identity = identity_name(related)
            stored = {str(one.get(identity)): one for one in held}
            items = [
                draft_values(related, stored.get(str(one.get(identity)), {}), one)
                for one in items
            ]
        saved[name] = _with_items(value, items)
    return saved
