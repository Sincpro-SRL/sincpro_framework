"""Which aggregates are partitioned by tenant, and the data filter that confines an execution to its
tenants — the persistence side of tenancy.

    discriminators = Discriminators()
    discriminators.declare(Invoice, TenantDiscriminator("company_id"))
    TenantFilter(discriminators)            reads narrowed, new records stamped, writes checked

Context: nothing is partitioned by convention. An aggregate is partitioned because it was
declared, or because it inherits `TenantOwnedMixin` — a declaration written as a base class.
A field called `tenant_id` that nobody declared is a field like any other.
"""

from collections.abc import Callable, Sequence
from typing import Any

from sincpro_framework.context import use_context
from sincpro_framework.ddd.criteria import Any_, Condition, Criteria, Operator
from sincpro_framework.ddd.importing import ExternalKey
from sincpro_framework.ddd.repositories.data_filters import DataFilter
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.tenancy.domain import exceptions
from sincpro_framework.tenancy.domain.discriminator import (
    Shared,
    TenantDiscriminator,
    WhenMissing,
)
from sincpro_framework.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.tenancy.domain.tenant_owned import TenantOwnedMixin

TENANT_FILTER = "tenant"
"""The name the tenant filter is turned off by — `DataFilters.disabled(TENANT_FILTER)`."""


class Discriminators:
    """How each aggregate is partitioned — declared, inherited from `TenantOwnedMixin`, or not
    at all. The framework's own partitioned record is declared already: an external key lives
    in its tenant's scope — the shared ones (`""`) are read with `WhenMissing.SHARED`, so a name is
    never two records."""

    def __init__(
        self,
        shared: Shared = Shared.NEVER,
        ancestors: Callable[[TenantContext], tuple[str, ...]] | None = None,
    ) -> None:
        self.shared = shared
        """Whether an empty tenant is everyone's, for what is declared without saying."""
        self.ancestors = ancestors
        """The tenants above the selected ones — what a branch reads of an aggregate declared
        `read_by_branches`; answered by the catalog."""
        self._declared: dict[type, TenantDiscriminator | None] = {
            ExternalKey: TenantDiscriminator("scope", Shared.NEVER, empty="")
        }
        self._examined: set[type] = set()
        """The undeclared aggregates already looked at for a tenant field."""

    def _warn_undeclared(self, aggregate: type) -> None:
        """Context: an aggregate with a field named as a discriminator — `tenant_id`, or the
        field a declared one uses — that nobody declared is read by every tenant. Logged once,
        so an entity added later never leaks by omission; `shared(X)` says it is meant."""
        if aggregate in self._examined:
            return
        self._examined.add(aggregate)
        if any(one in self._declared for one in aggregate.__mro__):
            return
        names = {"tenant_id"} | {
            one.field
            for owner, one in self._declared.items()
            if one is not None and owner is not ExternalKey
        }
        fields = getattr(aggregate, "__dataclass_fields__", None) or getattr(
            aggregate, "__annotations__", {}
        )
        found = sorted(names.intersection(fields))
        if found:
            logger.warning(
                "an aggregate with a tenant field nobody declared, read by every tenant",
                aggregate=aggregate.__name__,
                field=found[0],
                remedy=f"tenancy.discriminator({aggregate.__name__}) to partition it, "
                f"tenancy.shared({aggregate.__name__}) if every tenant reads it",
            )

    def declare(self, aggregate: type, discriminator: TenantDiscriminator | None) -> None:
        """How `aggregate` — and what inherits it — is partitioned; `None`: every tenant reads
        it."""
        self._declared[aggregate] = discriminator

    def of(self, aggregate: type) -> TenantDiscriminator | None:
        """How `aggregate` is partitioned: declared for it or a class it inherits, else by
        `TenantOwnedMixin`, else not at all."""
        for one in aggregate.__mro__:
            if one in self._declared:
                return self._declared[one]
        if issubclass(aggregate, TenantOwnedMixin):
            return TenantDiscriminator("tenant_id", self.shared)
        return None

    def criteria(
        self,
        aggregate: type,
        tenants: TenantContext,
        when_missing: WhenMissing,
        writing: bool = False,
    ) -> Criteria | None:
        """What a read of `aggregate` in `tenants` adds — or, `writing`, what a record written
        must answer —; `None` when it is not partitioned.

        1. No tenant named: `TenantRequired`, or — when what is missing reads the shared —
           only the records of no tenant.
        2. A rule of the project's own: its criteria, the tenants named.
        3. Read by branches: a read sees the tenants above the selected ones too.
        Final: the selected tenants, and the empty ones too when an empty tenant is shared —
        for a write, only when every tenant also writes it.
        """
        discriminator = self.of(aggregate)
        if discriminator is None:
            self._warn_undeclared(aggregate)
            return None
        field = discriminator.field
        empty = (
            Condition(field=field, operator=Operator.IS_NULL, value=True)
            if discriminator.empty is None
            else Condition(field=field, value=discriminator.empty)
        )
        if tenants.is_empty:
            if when_missing is WhenMissing.SHARED:
                return Criteria(selection=empty)
            raise exceptions.TenantRequired(
                f"{aggregate.__name__} is partitioned by tenant and this execution names none "
                "— name one (tenant_id), or read across tenants with without_tenant"
            )
        if discriminator.criteria is not None:
            return discriminator.criteria(tenants)
        readers = list(tenants.selected)
        if discriminator.read_by_branches and not writing and self.ancestors is not None:
            readers += [one for one in self.ancestors(tenants) if one not in readers]
        selected = Condition(field=field, operator=Operator.IN, value=readers)
        shared = discriminator.shared is Shared.WHEN_EMPTY or (
            discriminator.shared is Shared.READ_ONLY_WHEN_EMPTY and not writing
        )
        if not shared:
            return Criteria(selection=selected)
        return Criteria(selection=Any_(any=[selected, empty]))


class TenantFilter(DataFilter):
    """The data filter that confines an execution to its tenants — applied by `isolated`, never
    registered on a store.

    Context: an execution may pass through several bounded contexts, each with a `Tenancy` — and
    discriminators — of its own. The filter knows the discriminators of every context it was
    applied or inherited in, the nearest first, so a use case of one context running inside
    another's isolation is narrowed by what its own context partitions too."""

    name = TENANT_FILTER

    def __init__(
        self,
        discriminators: Discriminators,
        when_missing: WhenMissing = WhenMissing.RAISE,
        inherited: Sequence[Discriminators] = (),
    ) -> None:
        self.discriminators = discriminators
        self.when_missing = when_missing
        self.known: tuple[Discriminators, ...] = tuple(
            dict.fromkeys((discriminators, *inherited))
        )
        """The discriminators of every bounded context this isolation was applied or inherited
        in — the nearest first."""

    def _partitioning(self, aggregate: type) -> Discriminators:
        """The discriminators that partition `aggregate` — the nearest that declares it —, else
        this context's own, which tell a tenant field nobody declared."""
        return next(
            (one for one in self.known if one.of(aggregate) is not None),
            self.discriminators,
        )

    def criteria(self, aggregate: type) -> Criteria | None:
        """The tenant context of the execution in play, as a criteria over `aggregate`."""
        return self._partitioning(aggregate).criteria(
            aggregate, TenantContext.of(use_context()), self.when_missing
        )

    def write_criteria(self, aggregate: type) -> Criteria | None:
        """What a record of `aggregate` written must answer in the tenant context in play —
        narrower than a read where a catalog is read-only, or a company's records are read by
        its branches."""
        return self._partitioning(aggregate).criteria(
            aggregate, TenantContext.of(use_context()), self.when_missing, writing=True
        )

    def immutable(self, aggregate: type) -> frozenset[str]:
        """The tenant field of a partitioned aggregate: a stored record keeps its tenant inside
        an isolation — unless declared `mutable`."""
        discriminator = self._partitioning(aggregate).of(aggregate)
        if discriminator is None or discriminator.mutable:
            return frozenset()
        return frozenset({discriminator.field})

    def stamp(self, record: Any) -> None:
        """Context: a new record with no tenant takes the active one; with several selected and
        none active it is `TenantRequired`, an empty tenant shared or not — a record is
        everyone's because the code decided it (`without_tenant`, or `WhenMissing.SHARED` with no
        tenant named), never because no tenant happened to be active."""
        discriminator = self._partitioning(type(record)).of(type(record))
        if discriminator is None or getattr(record, discriminator.field, None):
            return
        tenants = TenantContext.of(use_context())
        if tenants.active is not None:
            setattr(record, discriminator.field, tenants.active)
        elif not tenants.is_empty:
            raise exceptions.TenantRequired(
                f"{type(record).__name__} is written to the active tenant and several are "
                "selected with none active — name the one it goes to (tenant_id)"
            )

    def refusal(self, record: Any) -> Exception:
        """Context: a record that names a tenant outside the execution's is `TenantNotAllowed` —
        judged by what the record itself says, the same whether or not anything is stored under
        its id, so nothing stored is told. Refused for any other reason — a rule of the
        project's own, a record of no tenant — it is answered as missing, never told apart from
        one that does not exist."""
        discriminator = self._partitioning(type(record)).of(type(record))
        named = None if discriminator is None else getattr(record, discriminator.field, None)
        tenants = TenantContext.of(use_context())
        if named and discriminator is not None and discriminator.criteria is None:
            if named not in tenants.selected:
                return exceptions.TenantNotAllowed(
                    f"{type(record).__name__} is written to the tenant {named!r} and this "
                    f"execution works in {', '.join(tenants.selected) or 'no tenant'}"
                )
        if (
            not named
            and discriminator is not None
            and discriminator.shared is Shared.READ_ONLY_WHEN_EMPTY
            and not tenants.is_empty
        ):
            return exceptions.TenantNotAllowed(
                f"{type(record).__name__} {getattr(record, 'id', '')} is shared by every tenant "
                "and written only across tenants (without_tenant)"
            )
        return exceptions.AggregateNotFound(
            f"{type(record).__name__} {getattr(record, 'id', '')} not found"
        )

    def refusal_of_change(self, aggregate: type, field: str) -> Exception:
        """Context: a stored record moved to another tenant inside an isolation — the move is a
        decision across tenants, written as one."""
        return exceptions.TenantNotAllowed(
            f"{aggregate.__name__}.{field} names the tenant that owns the record and does not "
            "change inside an isolation — move it across tenants (without_tenant), or "
            f"declare it mutable: tenancy.discriminator({aggregate.__name__}, mutable=True)"
        )
