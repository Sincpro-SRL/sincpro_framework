"""Tenant resolution: the tenant context of an execution — identified when the context names
none, validated against what the caller may reach.

    caller names "acme", a member of acme             ->  active acme
    caller names nothing, a header says "acme"        ->  identified, validated, active acme
    caller names nothing, member of one tenant        ->  that one, active
    caller names "globex", no membership there        ->  TenantNotAllowed
    anonymous caller names any tenant                 ->  TenantNotAllowed
    caller may cross tenants (`cross_tenant`)         ->  any tenant
    caller names a tenant the catalog holds suspended ->  TenantNotAllowed

Context: what a caller sends — through the context or an identifier — is judged against its
memberships; what the code says (`with_tenant`, `bus.context` in code, the deployment) is the
code's decision. Validated once per execution and never cached across them: a member taken out
of a tenant, or a tenant suspended, is refused from the next request on.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sincpro_framework.context.domain.keys import ContextKey
from sincpro_framework.context.domain.level import said_by_caller
from sincpro_framework.tenancy.domain.catalog import Tenant, TenantCatalog
from sincpro_framework.tenancy.domain.exceptions import TenantNotAllowed, TenantRequired
from sincpro_framework.tenancy.domain.identification import TenantIdentifier
from sincpro_framework.tenancy.domain.memberships import Memberships
from sincpro_framework.tenancy.domain.tenant_context import TenantContext

type CrossTenant = Callable[[], bool]
"""Whether the caller in play may work in any tenant — auth's to answer
(`lambda: auth.allows(P.SUPPORT)`), never tenancy's."""


@dataclass(frozen=True)
class Validated:
    """The tenant context this execution validated, for whom, and the catalog's record of each
    tenant — a typed key of the execution context: a nested call by the same subject in the same
    tenants is not validated again, and nothing outlives the execution."""

    tenants: TenantContext
    subject: str | None
    records: Mapping[str, Tenant] = field(default_factory=dict, compare=False)


class Resolution:
    """The ports and the policy a tenant context is identified and validated with."""

    def __init__(
        self,
        memberships: Memberships | None = None,
        catalog: TenantCatalog | None = None,
        cross_tenant: CrossTenant | None = None,
        identifiers: Sequence[TenantIdentifier] = (),
        hierarchy: bool = False,
    ) -> None:
        self.memberships = memberships
        self.catalog = catalog
        self.cross_tenant = cross_tenant
        self.identifiers = tuple(identifiers)
        self.hierarchy = hierarchy

    def _with_branches(self, tenants: Iterable[str]) -> tuple[str, ...]:
        """`tenants` and every tenant under them, in the catalog's hierarchy — each once, a
        cycle walked once."""
        found = list(dict.fromkeys(tenants))
        if not self.hierarchy or self.catalog is None:
            return tuple(found)
        pending = list(found)
        while pending:
            for child in self.catalog.children(pending.pop()):
                if child not in found:
                    found.append(child)
                    pending.append(child)
        return tuple(found)

    def _member_of(self, context: Any) -> frozenset[str] | None:
        """The tenants the caller is a member of — `None` when nothing limits it (no
        memberships, or a caller that crosses tenants); none for a caller nobody knows."""
        if self.memberships is None:
            return None
        if self.cross_tenant is not None and self.cross_tenant():
            return None
        subject = context.get(ContextKey.USER_ID)
        return frozenset(self.memberships.tenants_of(subject)) if subject else frozenset()

    def allowed(self, context: Any) -> frozenset[str] | None:
        """The tenants the caller may select — its memberships and, with a hierarchy, every
        tenant under them; `None` when nothing limits it."""
        member_of = self._member_of(context)
        return None if member_of is None else frozenset(self._with_branches(member_of))

    def _served(self, tenants: TenantContext) -> dict[str, Tenant]:
        """The catalog's record of each selected tenant — `TenantNotAllowed` for one it does not
        hold active."""
        if self.catalog is None:
            return {}
        records: dict[str, Tenant] = {}
        for one in tenants.selected:
            found = self.catalog.get(one)
            if found is None or not found.is_active:
                state = "unknown" if found is None else found.status.value
                raise TenantNotAllowed(f"the tenant {one!r} is {state}")
            records[one] = found
        return records

    def allows(self, context: Any, tenant: str) -> bool:
        """Whether the caller may work in `tenant`, asked without raising."""
        allowed = self.allowed(context)
        if allowed is not None and tenant not in allowed:
            return False
        if self.catalog is None:
            return True
        found = self.catalog.get(tenant)
        return found is not None and found.is_active

    def _identified(self) -> tuple[str, bool] | None:
        """The first tenant an identifier answers, and whether the caller asserted it."""
        for identifier in self.identifiers:
            found = identifier.identify()
            if found:
                return found, identifier.asserted_by_caller
        return None

    def resolved(self, context: Any) -> TenantContext:
        """Context: the tenant context of the execution, identified and validated — and chosen
        for the caller when it belongs to one tenant only.

        1. Validated already in this execution, by this subject, for these tenants: answered.
        2. Nothing named: the identifiers, in order — the first that answers names it.
        3. Named by the caller outside what it may select: `TenantNotAllowed`.
        4. Nothing named and one membership: that tenant.
        5. With a hierarchy, every tenant under the selected ones selected too.
        6. Every selected tenant active in the catalog.
        Final: the tenant context, marked validated for the rest of the execution.
        """
        tenants = TenantContext.of(context)
        subject = context.get(ContextKey.USER_ID)
        if context.get(Validated) == Validated(tenants, subject):
            return tenants
        asserted = said_by_caller(context, ContextKey.TENANT_ID) or said_by_caller(
            context, ContextKey.TENANT_IDS
        )
        if tenants.is_empty and (identified := self._identified()) is not None:
            tenants = TenantContext(identified[0], (identified[0],))
            asserted = identified[1]
            context.set(ContextKey.TENANT_ID, tenants.active)
        member_of = self._member_of(context)
        if member_of is not None:
            allowed = frozenset(self._with_branches(member_of))
            outside = (
                [one for one in tenants.selected if one not in allowed] if asserted else []
            )
            if outside:
                raise TenantNotAllowed(
                    f"{subject or 'nobody'} is no member of {', '.join(outside)}"
                )
            if tenants.is_empty and len(member_of) == 1:
                only = next(iter(member_of))
                tenants = TenantContext(only, (only,))
                context.set(ContextKey.TENANT_ID, only)
        branched = self._with_branches(tenants.selected)
        if branched != tenants.selected:
            tenants = TenantContext(tenants.active, branched)
            context.set(ContextKey.TENANT_IDS, list(branched))
        records = self._served(tenants)
        context.set(Validated, Validated(tenants, subject, records))
        return tenants

    def refuse_without_active(
        self, context: Any, tenants: TenantContext, use_case: str
    ) -> None:
        """`TenantRequired` when no tenant is active — telling a member of several to choose."""
        if tenants.active is not None:
            return
        allowed = self.allowed(context)
        if allowed is not None and len(allowed) > 1:
            raise TenantRequired(
                f"{use_case} runs in one tenant and you belong to several — choose one "
                "(tenant_id)"
            )
        raise TenantRequired(f"{use_case} runs in one tenant and this execution names none")

    def record_of(self, context: Any, tenant: str) -> Tenant | None:
        """The catalog's record of `tenant` — the one this execution validated, else the
        catalog's; `None` without a catalog."""
        validated = context.get(Validated)
        if isinstance(validated, Validated) and tenant in validated.records:
            return validated.records[tenant]
        return None if self.catalog is None else self.catalog.get(tenant)
