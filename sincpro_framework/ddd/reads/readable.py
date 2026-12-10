"""What a caller asks of an aggregate, held to the fields the execution in play may read
(`FieldAccess`): the criteria every built-in read takes from its caller passes here before a
store sees it.

    readable_criteria(Order, Criteria(selection=margin > 50))
        ->  (Criteria(), [Dropped(field="margin", reason="not_readable")])
    readable_criteria(Order, Criteria(order=(Sort(field="margin"),)))
        ->  raises the field access's refusal — `PermissionDenied` under auth

Context: only what the caller sent — never what the framework adds to it (the key a record is
read by, the execution's data filters, the entity's own reading and order): those read every
field, as the code does. A condition is dropped rather than refused, as every condition a model
cannot use is: the page is never narrowed by a value its caller may not see, and `dropped` says
so. An order or a fold cannot be dropped without answering something else: refused.
"""

from sincpro_framework.ddd.criteria import (
    Bucket,
    Condition,
    Criteria,
    Expression,
    FromField,
    Grouping,
    Specification,
    Through,
)
from sincpro_framework.ddd.entity.entity_collection import Dropped
from sincpro_framework.ddd.entity.entity_meta import related_class
from sincpro_framework.ddd.field_access import UNRESTRICTED, FieldAccess
from sincpro_framework.ddd.metamodel import model_of


def _related(entity: type, name: str) -> type | None:
    """The aggregate the relation `name` of `entity` points at — `None` for a field that is no
    relation, which the store judges."""
    annotation = model_of(entity).annotations.get(name)
    return related_class(annotation)[0] if annotation is not None else None


def _selection(
    access: FieldAccess,
    entity: type,
    expression: Expression | None,
    dropped: list[Dropped],
    path: str,
) -> Expression | None:
    """`expression` without a condition on a field of `entity` the execution may not read —
    compared with another column too —, each one noted in `dropped` under its path (`lines.qty`
    across a relation); a crossing held to the related aggregate's fields."""
    if expression is None:
        return None
    unreadable = access.unreadable(entity)

    def leaf(condition: Condition) -> Condition | None:
        """One condition: kept, or dropped when it reads a field the caller may not."""
        compared = condition.value.name if isinstance(condition.value, FromField) else None
        if condition.field in unreadable or compared in unreadable:
            dropped.append(Dropped(field=f"{path}{condition.field}", reason="not_readable"))
            return None
        return condition

    def crossed(node: Through) -> Through | None:
        """A crossing of a relation, held to what the related aggregate lets read."""
        related = _related(entity, node.through)
        if related is None:
            return node
        inner = _selection(access, related, node.selection, dropped, f"{path}{node.through}.")
        return Through(through=node.through, selection=inner) if inner is not None else None

    return expression.mapped(leaf, crossed)


def _refuse_an_unreadable_step(access: FieldAccess, entity: type, written: str) -> None:
    """Refuses a field, or a path to one, that crosses a field the execution may not read — each
    step judged on the aggregate it is a field of: `customer.country` asks `Order` about
    `customer` and `Customer` about `country`.

    Context: a step that is no relation ends the walk; the store judges what is left.
    """
    owner: type | None = entity
    for name in written.split("."):
        if owner is None:
            return
        if name in access.unreadable(owner):
            raise access.refusal(owner, name, False)
        owner = _related(owner, name)


def _held(
    access: FieldAccess, entity: type, criteria: Criteria, dropped: list[Dropped], path: str
) -> Criteria:
    """`criteria` of `entity` held to what the execution may read.

    1. An order, a grouping level or a measure on a field it may not read — a level's path
       judged step by step (`_refuse_an_unreadable_step`): the refusal.
    2. The selection without the conditions on one (`_selection`).
    3. Each relation the specification names: its own criteria, held to the related aggregate.
    Final: the criteria with what survived — a part the caller never named still unnamed.
    """
    folded = [
        *(sort.field for sort in criteria.order),
        *(level.field for level in criteria.grouping.group_by),
        *(measure.field for measure in criteria.grouping.measures.values()),
    ]
    for name in folded:
        _refuse_an_unreadable_step(access, entity, name)
    selection = _selection(access, entity, criteria.expression, dropped, path)
    specification = criteria.specification
    if specification is not None:
        nested: dict[str, Criteria] = {}
        for name, node in specification.root.items():
            related = _related(entity, name)
            nested[name] = (
                node
                if related is None
                else _held(access, related, node, dropped, f"{path}{name}.")
            )
        specification = Specification(nested)
    # Only the parts the caller sent: a specification it never named stays unnamed, so the
    # entity's default one (`DEFAULT_READING`) still applies (`Criteria.replaced_by`).
    held: dict[str, object] = {"selection": selection}
    if "specification" in criteria.model_fields_set:
        held["specification"] = specification
    return criteria.model_copy(update=held)


def readable_criteria(entity: type, criteria: Criteria) -> tuple[Criteria, list[Dropped]]:
    """The criteria a caller sent for `entity`, held to the fields the execution in play may
    read, and what was dropped of it — as it came when nothing is restricted.

        readable_criteria(Order, Criteria(selection=All([number = "O-1", margin > 9])))
            ->  (Criteria(selection=number = "O-1"),
                 [Dropped(field="margin", reason="not_readable")])
    """
    access = FieldAccess.current()
    if access is UNRESTRICTED:
        return criteria, []
    dropped: list[Dropped] = []
    return _held(access, entity, criteria, dropped, ""), dropped


def readable_groups(entity: type, grouping: Grouping, groups: list[Bucket]) -> list[Bucket]:
    """The groups a grouping of `entity` answered, without the display of a record whose display
    field the execution in play may not read — as they came when nothing is restricted.

        a level `customer`, `Customer.name` unreadable
            ->  every group of that level with `display=None`; its value, count and criteria kept

    Context: the group is not withheld — the caller grouped by a field it may read, and its key
    and count are what that field says; only the name of the record behind it is the related
    aggregate's to show. A record the caller may not read at all never reached a display: the
    execution's data filters kept it out of the store's join.
    """
    access = FieldAccess.current()
    if access is UNRESTRICTED:
        return groups
    hidden = []
    for level in grouping.group_by:
        named: type | None = entity
        for name in level.path:
            named = _related(named, name) if named is not None else None
        display = model_of(named).presented.display if named is not None else ""
        hidden.append(
            named is not None and bool(display) and display in access.unreadable(named)
        )

    def held(buckets: list[Bucket], depth: int) -> list[Bucket]:
        """One level's groups and those below them, each display kept or withheld."""
        return [
            one.model_copy(
                update={
                    "display": None if depth < len(hidden) and hidden[depth] else one.display,
                    "groups": held(one.groups, depth + 1),
                }
            )
            for one in buckets
        ]

    return held(groups, 0) if any(hidden) else groups
