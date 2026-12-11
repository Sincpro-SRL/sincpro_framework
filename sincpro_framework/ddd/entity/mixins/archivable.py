"""Put away rather than deleted."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sincpro_framework.ddd.criteria import (
    All,
    Any_,
    Archived,
    Condition,
    Criteria,
    Expression,
    Operator,
)
from sincpro_framework.ddd.entity.entity import utc_now


@dataclass(kw_only=True)
class ArchivableMixin:
    """Put away rather than deleted: a mixin an aggregate opts into.

        @dataclass
        class Account(ArchivableMixin, Entity):
            code: str

        repository.archive(account)         →  archived_at stamped, the row stays
        repository.remove(account)          →  DELETE, when it really has to go
        repository.search(Accounts)         →  the live ones
        repository.get(Account, account.id) →  the account, archived or not
        repository.search(Accounts, Criteria(archived=Archived.ONLY))
                                            →  the archived ones, asked for

    **An archived record still exists: a list leaves it out by default.** A criteria brings it
    with `archived` (`only`, `included`) or a selection naming `archived_at`; a read by identity
    — `get`, `browse`, the built-in `Get`, a to-one relation — always finds it
    (`docs/core/persistence/access.md`). What a business calls deleting is almost always this: the
    record has to stop appearing and cannot be lost, because invoices point at it. Odoo spells
    it `active`; the column here says when.

    The column goes on the table with `archive_columns()`.
    """

    archived_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Archived at", "es": "Archivado el"}}
    )

    @property
    def is_archived(self) -> bool:
        """Whether the record was put away — it has a moment it left."""
        return self.archived_at is not None

    def archive(self) -> None:
        """Puts the record away. Already archived, nothing moves: the moment it left is the
        first one, not the last time somebody asked again."""
        if self.archived_at is None:
            self.archived_at = utc_now()

    def restore(self) -> None:
        """Brings the record back: readings that leave archived records out see it again."""
        self.archived_at = None


def archived_too(entity: type, where: Expression | None) -> Expression | None:
    """`where` read by identity: an archivable entity's archived records found too — a search
    leaves them out only by default, while nothing names `archived_at`. What `where` asks of
    `archived_at` itself still narrows it: the caller's explicit filter wins.

        archived_too(Account, id = "1.2")   ->  id = "1.2" and (archived_at is null or not null)
        archived_too(Account, None)         ->  archived_at is null or not null
        archived_too(Invoice, id = "F-1")   ->  id = "F-1", not archivable
    """
    if not issubclass(entity, ArchivableMixin):
        return where
    either = Any_(
        any=[
            Condition(field="archived_at", operator=Operator.IS_NULL, value=True),
            Condition(field="archived_at", operator=Operator.IS_NULL, value=False),
        ]
    )
    return either if where is None else All(all=[where, either])


def archived_mask(entity: Any, criteria: Criteria) -> Expression | None:
    """What a reading of `entity` adds for its archived records — the one rule every store reads.

        Criteria()                                  ->  archived_at is null
        Criteria(archived="only")                   ->  archived_at is not null
        Criteria(archived="included")               ->  nothing
        Criteria(selection=archived_at < "2026-01") ->  nothing: the explicit filter decides
        any criteria, an entity not archivable      ->  nothing

    1. `None` for an entity that cannot be archived.
    2. `archived` left unset and a selection that names `archived_at`: the selection decides.
    Final: the condition `archived` asks for — none for `INCLUDED`.
    """
    if not (isinstance(entity, type) and issubclass(entity, ArchivableMixin)):
        return None
    where = criteria.expression
    if "archived" not in criteria.model_fields_set and any(
        one.field == "archived_at"
        for one in (where.conditions() if where is not None else [])
    ):
        return None
    if criteria.archived is Archived.INCLUDED:
        return None
    return Condition(
        field="archived_at",
        operator=Operator.IS_NULL,
        value=criteria.archived is Archived.EXCLUDED,
    )
