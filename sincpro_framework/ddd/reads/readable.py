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
    Condition,
    Criteria,
    Expression,
    FromField,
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


def _held(
    access: FieldAccess, entity: type, criteria: Criteria, dropped: list[Dropped], path: str
) -> Criteria:
    """`criteria` of `entity` held to what the execution may read.

    1. An order, a grouping level or a measure on a field it may not read: the refusal.
    2. The selection without the conditions on one (`_selection`).
    3. Each relation the specification names: its own criteria, held to the related aggregate.
    Final: the criteria with what survived.
    """
    unreadable = access.unreadable(entity)
    folded = [
        *(sort.field for sort in criteria.order),
        *(level.field for level in criteria.grouping.group_by),
        *(measure.field for measure in criteria.grouping.measures.values()),
    ]
    for name in folded:
        if name in unreadable:
            raise access.refusal(entity, name, False)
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
    return criteria.model_copy(
        update={"selection": selection, "specification": specification}
    )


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
