"""What a record holds of its relations, asked without reading anything.

    relation_attribute(Sale, "lines")    ->  the attribute an adapter put on the class
    held_value(sale, "lines")            ->  the lines the sale holds, or `UNREAD`

Context: touching a relation reads it — whole, inside a unit of work — or refuses outside one.
Whoever only wants to know what a record already brought asks here: a form copies a record,
compares it and writes it out without one more statement than its reading made.
"""

from functools import cache
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from sincpro_framework.ddd.entity.relations import Relation

UNREAD = object()
"""What a record holds of a relation nobody read (`held_value`): not nothing, and not an empty
list either."""


@runtime_checkable
class RelationAttribute(Protocol):
    """What a persistence adapter puts on an entity's class for each relation it manages, and
    what the domain asks it — every answer given without reading anything.

        attribute = relation_attribute(Sale, "lines")
        attribute.declared()             ->  the `Relation`: its records, and what matches them
        attribute.written_with(Sale)     ->  True                 a save of the sale writes them
        attribute.joined_by(Sale)        ->  ("id", "sale_id")    a new line takes the sale's id
        attribute.named_by_id()          ->  False                lines are parts, sent whole
        attribute.holds_whole(sale)      ->  True                 read whole, or assigned over it
        attribute.held_in_part(sale)     ->  ""                   or "cut", "blind"
        attribute.outdated(sale)         ->  False                its key names the one it holds
        attribute.value_held(sale)       ->  the lines            or `UNREAD`

    Context: the vocabulary cannot import the adapter, so this is the contract between them —
    `apply_values` ties a new line by it, `recompute` asks whether a total can be computed, a form's
    ids of a many-to-many are read as records by it, and what a save never writes — the customer a
    sale points at — is left out of what a form may change. A store with no such attribute
    (memory) holds its relations as plain fields: whole, tied by nobody, named by nobody.
    """

    def declared(self) -> "Relation":
        """The relation as it was declared: the related class, and what the two sides match by."""
        ...

    def written_with(self, owner: type) -> bool:
        """Whether a save of an `owner` writes this relation: the parts it owns, or the pairs of a
        many-to-many. The record it points at, and a list of other aggregates, are not."""
        ...

    def joined_by(self, owner: type) -> tuple[str, str] | None:
        """The field of an `owner` and the field of a part of it that holds its value; `None` when
        the relation holds no parts of an `owner`."""
        ...

    def pointed_by(self, owner: type) -> tuple[str, str] | None:
        """The field of an `owner` that names the one record this relation points at, and the
        field of that record it is matched with; `None` when that record names the owner instead.
        Asked only of a relation that holds one record (`Model.foreign_keys`)."""
        ...

    def named_by_id(self) -> bool:
        """Whether a form names this relation's records by id — a many-to-many."""
        ...

    def holds_whole(self, record: Any) -> bool:
        """Whether `record` holds this relation whole."""
        ...

    def held_in_part(self, record: Any) -> str:
        """`"cut"`, `"blind"`, or `""` — held whole, or not held at all."""
        ...

    def outdated(self, record: Any) -> bool:
        """Whether the key of `record` names another record than the one it holds here, or than
        the one it was read with: `customer_id` changed, and `customer` is still the one before.
        """
        ...

    def value_held(self, record: Any) -> Any:
        """What `record` holds of this relation, as it was read or assigned; `UNREAD` when it was
        neither."""
        ...

    def hold(self, record: Any, value: Any) -> None:
        """`record` holds `value` as a reading brought it whole: there is nothing to save in it."""
        ...

    def hold_as(self, record: Any, copy: Any, value: Any) -> None:
        """`copy` holds this relation the way `record` does — read whole, a page of it, assigned —,
        with `value` in it; not at all when nobody read it on `record`."""
        ...


@cache
def relation_attribute(owner: type, name: str) -> RelationAttribute | None:
    """The attribute an adapter manages the relation `name` of `owner` with; `None` for a plain
    field, or on a store that manages none. Read off the class without triggering it.

        relation_attribute(Sale, "lines")       ->  the adapter's attribute
        relation_attribute(Sale, "discount")    ->  None

    Context: a form asks it of every field of every line, so each class is looked into once. An
    adapter that puts an attribute on a class clears what was remembered before it
    (`relation_attribute.cache_clear()`).
    """
    for base in owner.__mro__:
        declared = vars(base)
        if name in declared:
            attribute = declared[name]
            return attribute if issubclass(type(attribute), RelationAttribute) else None
    return None


def held_value(record: Any, name: str) -> Any:
    """What `record` holds in the field `name`, never reading for it: `UNREAD` for a relation
    nobody read.

        held_value(sale, "discount")    ->  Decimal("5")
        held_value(sale, "lines")       ->  the lines read, or the page of them a reading brought
        held_value(sale, "customer")    ->  UNREAD      nobody asked for it
    """
    attribute = relation_attribute(type(record), name)
    return (
        attribute.value_held(record) if attribute is not None else getattr(record, name, None)
    )
