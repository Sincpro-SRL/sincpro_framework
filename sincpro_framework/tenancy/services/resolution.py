"""Tenant resolution: the tenant context of an execution — identified when the context names
none, validated against what the caller may reach, widened to a company's branches.

    caller names "acme", a member of acme             ->  active acme
    caller names nothing, a header says "acme"        ->  identified, validated, active acme
    caller names nothing, member of one tenant        ->  that one, active
    caller names "globex", no membership there        ->  TenantNotAllowed
    anonymous caller names a tenant in the context    ->  TenantNotAllowed
    anonymous caller on acme's subdomain              ->  active acme, the catalog's to judge
    the same, with no catalog to judge it             ->  TenantNotAllowed
    a subdomain the catalog does not hold (`www`)     ->  no tenant
    a header naming a tenant the catalog does not hold ->  TenantNotAllowed
    caller may cross tenants (`cross_tenant`)         ->  any tenant
    caller names "acme", a support access open there  ->  active acme, entered with its reason
    caller names a tenant the catalog holds suspended ->  TenantNotAllowed
    caller names "acme", hierarchy on                 ->  acme and its active branches selected

Context: what a caller sends — through the context or an identifier — is judged against its
memberships and widened to the branches under it; what the code says (`with_tenant`,
`bus.context` in code, the deployment) is the code's decision, exact. A request that names a
tenant for nobody — a sign-in, a public page on the tenant's subdomain — is in that tenant if the
catalog serves it: what it may do there is auth's to decide. Validated once per execution and
never cached across them: a member taken out of a tenant, or a tenant suspended, is refused from
the next request on. Nothing is written until all of it passed, and never on a node every
execution shares — the process's, a bus's: there the answer is given, never stored.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sincpro_framework.context import (
    ContextKey,
    EntrypointKind,
    said_by_caller,
    use_context,
)
from sincpro_framework.context.domain.level import OWNED_LEVELS
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.tenancy.adapters.support import SupportAccesses
from sincpro_framework.tenancy.domain import exceptions
from sincpro_framework.tenancy.domain.catalog import Tenant, TenantCatalog, TenantStatus
from sincpro_framework.tenancy.domain.events import EventPublisher, TenantEnteredAcross
from sincpro_framework.tenancy.domain.identification import TenantIdentifier
from sincpro_framework.tenancy.domain.memberships import Memberships
from sincpro_framework.tenancy.domain.support import SupportAccess
from sincpro_framework.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.tenancy.services import publication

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


@dataclass(frozen=True)
class Ancestors:
    """The tenants above an execution's selected ones — a typed key of the execution context, so
    the catalog is asked once per execution and tenant context, never across them."""

    tenants: TenantContext
    found: tuple[str, ...]


class Resolution:
    """The ports and the policy a tenant context is identified and validated with."""

    def __init__(
        self,
        memberships: Memberships | None = None,
        catalog: TenantCatalog | None = None,
        cross_tenant: CrossTenant | None = None,
        identifiers: Sequence[TenantIdentifier] = (),
        hierarchy: bool = False,
        publisher: EventPublisher | None = None,
        support: SupportAccesses | None = None,
    ) -> None:
        if hierarchy and catalog is None:
            raise exceptions.ProgrammingError(
                "a hierarchy is read from the catalog — Tenancy(catalog=..., hierarchy=True)"
            )
        self.memberships = memberships
        self.catalog = catalog
        self.cross_tenant = cross_tenant
        self.identifiers = tuple(identifiers)
        self.hierarchy = hierarchy
        self.publisher = publisher
        """Where a caller entering tenants it is no member of is told."""
        self.support = support
        """The support accesses open now — what lets a caller into a tenant it is no member of,
        until each ends."""
        self._warned_unvalidated = False
        """Whether a caller's tenant taken with nothing to validate it was logged already."""

    def _active_under(self, root: str) -> list[Tenant]:
        """The active tenants under `root`, reached through active ones only — `root` too: a
        suspended company, or branch, takes what hangs from it out with it."""
        if self.catalog is None:
            return []
        top = self.catalog.get(root)
        if top is None or not top.is_active:
            return []
        under = self.catalog.descendants(root)
        reached = {root}
        found: list[Tenant] = []
        grew = True
        while grew:
            grew = False
            for one in under:
                if one.id not in reached and one.is_active and one.parent in reached:
                    reached.add(one.id)
                    found.append(one)
                    grew = True
        return found

    def branches_of(self, tenants: Iterable[str]) -> tuple[str, ...]:
        """`tenants` and every active branch under them, asked of the catalog — what the code
        asks for by name (`with_tenant(t, branches=True)`), hierarchy on or not."""
        if self.catalog is None:
            raise exceptions.ProgrammingError(
                "branches are read from the catalog — Tenancy(catalog=...)"
            )
        found = list(dict.fromkeys(tenants))
        for root in list(found):
            for one in self._active_under(root):
                if one.id not in found:
                    found.append(one.id)
        return tuple(found)

    def with_branches(self, tenants: Iterable[str]) -> tuple[str, ...]:
        """`tenants` widened to their active branches when the tenancy is a hierarchy — as given
        otherwise: what a caller's choice becomes."""
        if not self.hierarchy:
            return tuple(dict.fromkeys(tenants))
        return self.branches_of(tenants)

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
        """The tenants the caller may select — its memberships and the active branches under
        them; `None` when nothing limits it."""
        member_of = self._member_of(context)
        return None if member_of is None else frozenset(self.with_branches(member_of))

    def _served(
        self, tenants: TenantContext, known: Mapping[str, Tenant], status: TenantStatus
    ) -> dict[str, Tenant]:
        """The catalog's record of each selected tenant — the `known` ones not asked again —,
        `TenantNotAllowed` for one it does not hold active, or in `status` when the code asks.
        """
        if self.catalog is None:
            return {}
        records: dict[str, Tenant] = {}
        for one in tenants.selected:
            found = known.get(one) or self.catalog.get(one)
            if found is None or not (found.is_active or found.status is status):
                state = "unknown" if found is None else found.status.value
                raise exceptions.TenantNotAllowed(f"the tenant {one!r} is {state}")
            records[one] = found
        return records

    def _supported(self, context: Any, tenants: Sequence[str]) -> dict[str, SupportAccess]:
        """The support accesses of the caller open now in `tenants` — none without `support`, or
        for a caller nobody knows."""
        subject = context.get(ContextKey.USER_ID)
        if self.support is None or not subject:
            return {}
        found = {one: self.support.find(subject, one) for one in tenants}
        return {one: access for one, access in found.items() if access is not None}

    def allows(self, context: Any, tenant: str) -> bool:
        """Whether the caller may work in `tenant`, asked without raising — the branches under
        its memberships walked only when no membership names it, a support access asked only
        when neither reaches it."""
        member_of = self._member_of(context)
        if (
            member_of is not None
            and tenant not in member_of
            and tenant not in self.with_branches(member_of)
            and not self._supported(context, [tenant])
        ):
            return False
        if self.catalog is None:
            return True
        found = self.catalog.get(tenant)
        return found is not None and found.is_active

    def _identified(self) -> tuple[str, bool, Tenant | None] | None:
        """The first tenant an identifier answers — one the catalog does not hold skipped when
        the identifier ignores it (a host like `www`) —, whether the caller asserted it, and
        its record."""
        for identifier in self.identifiers:
            found = identifier.identify()
            if not found:
                continue
            record = None if self.catalog is None else self.catalog.get(found)
            if record is None and self.catalog is not None and identifier.ignores_unknown:
                continue
            return found, identifier.asserted_by_caller, record
        return None

    def _refuse_outside(
        self, context: Any, tenants: TenantContext, member_of: frozenset[str]
    ) -> dict[str, SupportAccess]:
        """`TenantNotAllowed` for a tenant the caller named and may not select — the branches
        under its memberships asked of the catalog only when a membership does not cover it, a
        support access only when neither does. Answers the support accesses that let it in.
        """
        outside = [one for one in tenants.selected if one not in member_of]
        if outside and self.hierarchy:
            reachable = self.with_branches(member_of)
            outside = [one for one in outside if one not in reachable]
        supported = self._supported(context, outside)
        outside = [one for one in outside if one not in supported]
        if outside:
            user = context.get(ContextKey.USER_ID)
            refused = (
                f"{user or 'a call with no user'} is not a member of {', '.join(outside)}"
            )
            if user is None and context.kind is EntrypointKind.QUEUE:
                refused += (
                    " — a queue that carries only this system's own messages takes their "
                    "tenant as the producer's: QueueOptions(trust_context=True)"
                )
            raise exceptions.TenantNotAllowed(refused)
        return supported

    def _warn_unvalidated(self, tenant: str | None) -> None:
        """A tenant named by the caller taken with no memberships to validate it — logged once."""
        if self.memberships is not None or self._warned_unvalidated:
            return
        self._warned_unvalidated = True
        logger.warning(
            "a tenant named by the caller is taken as it came: nothing validates it",
            tenant=tenant,
            remedy="Tenancy(memberships=...) says which tenants each caller may name",
        )

    def _record_across(self, context: Any, tenants: Sequence[str]) -> None:
        """Context: a caller let into tenants it is no member of — `cross_tenant` said so — is
        recorded: logged, and `TenantEnteredAcross` told to the publisher. Asked only once
        `cross_tenant` let it in, with memberships to tell a member from a visitor."""
        subject = context.get(ContextKey.USER_ID)
        if self.memberships is None:
            return
        member_of = (
            frozenset(self.memberships.tenants_of(subject)) if subject else frozenset()
        )
        reach = self.with_branches(member_of) if member_of else ()
        outside = [one for one in tenants if one not in reach]
        if not outside:
            return
        logger.info("tenants entered across tenants", actor=subject, tenants=outside)
        publication.publish(
            self.publisher, TenantEnteredAcross(entity_id=outside[0], tenants=outside)
        )

    def _record_supported(self, supported: Mapping[str, SupportAccess]) -> None:
        """Context: a caller let into a tenant by a support access is recorded — logged, and
        `TenantEnteredAcross` told with the access's reason and end."""
        for tenant, access in supported.items():
            logger.info(
                "a tenant entered for support",
                actor=access.subject,
                tenant=tenant,
                reason=access.reason,
                until=access.until.isoformat(),
            )
            publication.publish(
                self.publisher,
                TenantEnteredAcross(
                    entity_id=tenant,
                    tenants=[tenant],
                    reason=access.reason,
                    until=access.until,
                ),
            )

    def judged(self, context: Any, tenants: Sequence[str]) -> None:
        """Context: `tenants` judged as the caller's word — what a validated switch names, read
        from the request (a DTO's company) — as an entrance judges them: `TenantNotAllowed` for
        one outside the caller's memberships, or not served; with no memberships to judge them,
        logged once."""
        named = TenantContext(None, tuple(tenants))
        member_of = self._member_of(context)
        supported = (
            {} if member_of is None else self._refuse_outside(context, named, member_of)
        )
        self._served(named, {}, TenantStatus.ACTIVE)
        self._warn_unvalidated(next(iter(named.selected), None))
        if member_of is None and self.memberships is not None:
            self._record_across(context, named.selected)
        self._record_supported(supported)

    def resolved(
        self, context: Any, status: TenantStatus = TenantStatus.ACTIVE
    ) -> TenantContext:
        """Context: the tenant context of the execution, identified and validated — chosen for
        the caller when it belongs to one tenant only, widened to the branches of what it chose.
        `status` is a lifecycle state the code accepts besides active (`with_tenant(t,
        status=...)`); what a caller names is always active.

        1. Validated already in this execution, by this subject, for these tenants: answered.
        2. Nothing named: the identifiers, in order — the first that answers a tenant the
           catalog holds names it.
        3. Named by the caller outside what it may select: `TenantNotAllowed` — a tenant the
           request names for nobody is left to the catalog, when there is one.
        4. Nothing named and one membership: that tenant, chosen for the caller.
        5. What the caller chose, with a hierarchy: its active branches selected with it.
        6. Every selected tenant active in the catalog — or in `status`.
        7. A caller's tenant taken with no memberships to validate it: logged once; a caller
           let into tenants it is no member of by `cross_tenant`, or by a support access open
           there: recorded.
        Final: once all of it passed, what was identified, chosen or widened written on the
        execution's node and marked validated for the rest of it — on a node every execution
        shares (the process's, a bus's), answered and never stored.
        """
        said = TenantContext.of(context)
        subject = context.get(ContextKey.USER_ID)
        if context.get(Validated) == Validated(said, subject):
            return said
        tenants = said
        by_caller = said_by_caller(context, ContextKey.TENANT_ID) or said_by_caller(
            context, ContextKey.TENANT_IDS
        )
        judged = by_caller
        known: dict[str, Tenant] = {}
        if tenants.is_empty and (identified := self._identified()) is not None:
            tenant, by_caller, record = identified
            judged = by_caller and (bool(subject) or self.catalog is None)
            tenants = TenantContext(tenant, (tenant,))
            known = {} if record is None else {tenant: record}
        member_of = self._member_of(context)
        supported: dict[str, SupportAccess] = {}
        if member_of is not None:
            if judged:
                supported = self._refuse_outside(context, tenants, member_of)
            if tenants.is_empty and len(member_of) == 1:
                tenants = TenantContext(next(iter(member_of)), tuple(member_of))
                by_caller = True
        if by_caller and self.hierarchy:
            tenants = TenantContext(tenants.active, self.with_branches(tenants.selected))
        records = self._served(
            tenants, known, status if not by_caller else TenantStatus.ACTIVE
        )
        if by_caller:
            self._warn_unvalidated(tenants.active)
        if judged and member_of is None and self.memberships is not None:
            self._record_across(context, tenants.selected)
        self._record_supported(supported)
        if context.level not in OWNED_LEVELS:
            if tenants.active != said.active:
                context.set(ContextKey.TENANT_ID, tenants.active)
            if tenants.selected != said.selected:
                context.set(ContextKey.TENANT_IDS, list(tenants.selected))
            context.set(Validated, Validated(tenants, subject, records))
        return tenants

    def dropped(self, context: Any, refusal: exceptions.TenantNotAllowed) -> TenantContext:
        """No tenant, for an execution that names its own tenants — across them, once per
        tenant — where the caller named one it may not use: logged, never refused."""
        logger.info("a tenant the caller may not use, dropped", reason=str(refusal))
        context.set(ContextKey.TENANT_ID, None)
        context.set(ContextKey.TENANT_IDS, None)
        context.set(Validated, Validated(TenantContext(), context.get(ContextKey.USER_ID)))
        return TenantContext()

    def require(self, context: Any, use_case: str) -> TenantContext:
        """The tenant context of the execution, validated, with a tenant active —
        `TenantRequired` otherwise, telling a member of several tenants to choose one: what a
        use case, a block, a tenant's settings and its resources need."""
        tenants = self.resolved(context)
        if tenants.active is not None:
            return tenants
        member_of = self._member_of(context)
        if member_of is not None and len(member_of) > 1:
            raise exceptions.TenantRequired(
                f"{use_case} runs in one tenant and you belong to several — choose one "
                "(tenant_id)"
            )
        raise exceptions.TenantRequired(
            f"{use_case} runs in one tenant and this execution names none"
        )

    def validated_record(self, context: Any, tenant: str) -> Tenant | None:
        """The record of `tenant` this execution validated — in the status it was entered in —,
        `None` when it validated none."""
        validated = context.get(Validated)
        if isinstance(validated, Validated):
            return validated.records.get(tenant)
        return None

    def record_of(self, context: Any, tenant: str) -> Tenant | None:
        """The catalog's record of `tenant` — the one this execution validated, else the
        catalog's; `None` without a catalog."""
        found = self.validated_record(context, tenant)
        if found is not None or self.catalog is None:
            return found
        return self.catalog.get(tenant)

    def ancestors(self, tenants: TenantContext) -> tuple[str, ...]:
        """The active tenants above the selected ones, nearest first — what a branch reads of
        its company's records (`read_by_branches`). A tenant that is not active ends the walk:
        a suspended company's records are read by nobody.

        Context: asked of the catalog once per execution and tenant context; on a node every
        execution shares, answered and never stored.
        """
        context = use_context()
        held = context.get(Ancestors)
        if isinstance(held, Ancestors) and held.tenants == tenants:
            return held.found
        found: list[str] = []
        walked = set(tenants.selected)
        for one in tenants.selected:
            record = self.record_of(context, one)
            parent = None if record is None else record.parent
            while parent is not None and parent not in walked and self.catalog is not None:
                walked.add(parent)
                above = self.catalog.get(parent)
                if above is None or not above.is_active:
                    break
                found.append(parent)
                parent = above.parent
        if context.level not in OWNED_LEVELS:
            context.set(Ancestors, Ancestors(tenants, tuple(found)))
        return tuple(found)
