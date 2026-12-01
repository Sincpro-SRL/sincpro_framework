"""What a caller may read and write of the data itself — which records of an aggregate
(`RecordRule`) and which of its fields (`FieldRule`) — as `AccessControl` declares them. Data
only: the guard applies them on every call, for the identity in play, as a data filter and a
field access.

    RecordRule(Order, lambda me: Condition(field="seller_id", value=me.subject),
               granted_by=SalesPermission.SELL, name="own orders")
    FieldRule(Invoice, read={"margin": FinancePermission.READ_MARGIN})
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sincpro_framework.auth.common.domain.identity import Identity
from sincpro_framework.ddd.criteria import Criteria, Expression

type RecordCondition = (
    Expression | Criteria | Callable[[Identity], Expression | Criteria | None] | None
)
"""The records a rule names: an expression, a `Criteria`, or a function of the verified identity
answering one — `None` for every record."""


@dataclass(frozen=True)
class RecordRule:
    """Which records of `aggregate` a caller reads and writes. With `granted_by`, it grants: a
    caller meeting the requirement reads what `condition` names. Without it, it restricts every
    caller."""

    aggregate: type
    condition: RecordCondition
    granted_by: Any = None
    """A permission, a role, any requirement `AccessControl.allows` takes — `None` for a rule
    every caller is held to."""
    name: str = ""
    """What `describe()` calls it."""

    def expression_for(self, identity: Identity) -> Expression | None:
        """The records it names for `identity` — `None` for every record.

        own orders, user:ana   ->  Condition(field="seller_id", value="user:ana")
        every order            ->  None
        """
        named = self.condition(identity) if callable(self.condition) else self.condition
        return named.expression if isinstance(named, Criteria) else named


@dataclass(frozen=True)
class FieldRule:
    """Which fields of `aggregate` a caller reads and changes: each field named with the
    requirement it takes. A field a caller may not read it may not change either."""

    aggregate: type
    read: Mapping[str, Any] = field(default_factory=dict)
    """Each field, with what reading it takes."""
    write: Mapping[str, Any] = field(default_factory=dict)
    """Each field, with what changing it takes."""
