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
    nothing named, "globex" chosen before             ->  globex, remembered (`ActiveTenants`)
    nothing named, a token of "acme"                  ->  acme
    a token of "acme", the caller names "globex"      ->  refused, or globex: `IdentityTenant`

**One order**, whichever way a tenant is said: the code (`with_tenant`), what the call names (its
context, then the identifiers), what was chosen before, the credential's own, the only membership.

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
from dataclasses import dataclass, field, replace
from typing import Any

from sincpro_framework.context import (
    ContextKey,
    EntrypointKind,
    said_by_caller,
    use_context,
)
from sincpro_framework.context.domain.level import OWNED_LEVELS
from sincpro_framework.plugins.auth import Identity, PermissionDenied
from sincpro_framework.plugins.tenancy.adapters.support import SupportAccesses
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.active_tenants import ActiveTenants
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.events import (
    EventPublisher,
    TenantEnteredAcross,
)
from sincpro_framework.plugins.tenancy.domain.identification import TenantIdentifier
from sincpro_framework.plugins.tenancy.domain.identity_tenant import (
    IdentityTenant,
    IdentityTenantPolicy,
)
from sincpro_framework.plugins.tenancy.domain.memberships import Memberships
from sincpro_framework.plugins.tenancy.domain.support import SupportAccess
from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.plugins.tenancy.services import publication
from sincpro_framework.sincpro_logger import logger

type CrossTenant = Callable[[], bool]
"""Whether the caller in play may work in any tenant — auth's to answer
(`lambda: auth.allows(P.SUPPORT)`), never tenancy's."""


@dataclass(frozen=True)
class Named:
    """The tenants an execution names, before any is validated, and by whom."""

    tenants: TenantContext
    by_caller: bool = False
    """The caller chose them, now or before: only active ones, widened to their branches."""
    judged: bool = False
    """Whether they are judged against the caller's memberships."""
    records: Mapping[str, Tenant] = field(default_factory=dict)
    """What the catalog already answered of them, never asked twice."""


@dataclass(frozen=True)
class Visited:
    """The tenants a caller is let into without being their member, and how."""

    across: tuple[str, ...]
    supported: Mapping[str, SupportAccess]


@dataclass(frozen=True)
class Validated:
    """The tenant context this execution validated, for whom, and the catalog's record of each
    tenant — a typed key of the execution context: a nested call by the same subject in the same
    tenants is not validated again, and nothing outlives the execution."""

    tenants: TenantContext
    subject: str | None
    records: Mapping[str, Tenant] = field(default_factory=dict, compare=False)
    chosen: str | None = field(default=None, compare=False)
    """The active tenant when it was chosen by the caller, or for it — the one its identity acts
    in; `None` for one the code named."""
    visited: "Visited | None" = field(default=None, compare=False)
    """What is still to be recorded, when the caller was only judged: a guard asks before it
    knows whether the call may run."""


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
        active_tenants: ActiveTenants | None = None,
        identity_tenant: IdentityTenantPolicy = IdentityTenant.FIXED,
    ) -> None:
        if identity_tenant is not IdentityTenant.FIXED and memberships is None:
            raise exceptions.ProgrammingError(
                "a caller names a tenant other than its credential's when its memberships say "
                "so — Tenancy(memberships=..., identity_tenant=...)"
            )
        if hierarchy and catalog is None:
            raise exceptions.ProgrammingError(
                "a hierarchy is read from the catalog — Tenancy(catalog=..., hierarchy=True)"
            )
        self.memberships = memberships
        self.catalog = catalog
        self.cross_tenant = cross_tenant
        self.identifiers: tuple[TenantIdentifier, ...] = tuple(identifiers)
        self.hierarchy = hierarchy
        self.publisher = publisher
        """Where a caller entering tenants it is no member of is told."""
        self.support = support
        """The support accesses open now — what lets a caller into a tenant it is no member of,
        until each ends."""
        self.active_tenants = active_tenants
        """The tenant each person chose, remembered between calls."""
        self.identity_tenant = identity_tenant
        """What the tenant of a verified identity means."""
        self._warned_unvalidated = False
        """Whether a caller's tenant taken with nothing to validate it was logged already."""

    def _active_under(self, root: str) -> dict[str, Tenant]:
        """The record of `root` and of the active tenants under it, reached through active ones
        only — none when `root` is not active: a suspended company, or branch, takes what hangs
        from it out with it."""
        top = None if self.catalog is None else self.catalog.get(root)
        if self.catalog is None or top is None or not top.is_active:
            return {}
        under = self.catalog.descendants(root)
        branches: dict[str | None, list[str]] = {}
        for one in under:
            if one.is_active:
                branches.setdefault(one.parent, []).append(one.id)
        reached = {root}
        pending = [root]
        while pending:
            found = [one for one in branches.get(pending.pop(), ()) if one not in reached]
            reached.update(found)
            pending.extend(found)
        return {root: top, **{one.id: one for one in under if one.id in reached}}

    def _widened(self, tenants: Iterable[str]) -> dict[str, Tenant | None]:
        """`tenants` and every active branch under them, each with the record this read of it —
        `None` for one of `tenants` that is not active, or not in the catalog."""
        if self.catalog is None:
            raise exceptions.ProgrammingError(
                "branches are read from the catalog — Tenancy(catalog=...)"
            )
        found: dict[str, Tenant | None] = dict.fromkeys(tenants)
        for root in list(found):
            found.update(self._active_under(root))
        return found

    def branches_of(self, tenants: Iterable[str]) -> tuple[str, ...]:
        """`tenants` and every active branch under them, asked of the catalog — what the code
        asks for by name (`with_tenant(t, branches=True)`), hierarchy on or not."""
        return tuple(self._widened(tenants))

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

    def _record_visited(self, context: Any, visited: Visited) -> None:
        """What `visited` says recorded: tenants entered across, or by a support access."""
        if visited.across:
            self._record_across(context, visited.across)
        self._record_supported(visited.supported)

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

    def fixed_tenant(self, identity: Identity | None) -> str | None:
        """The only tenant the credential of `identity` works in — `None` when it has none, or
        its tenant is where it starts (`IdentityTenant.DEFAULT`)."""
        if identity is None or identity.tenant is None:
            return None
        policy = self.identity_tenant
        meaning = policy if isinstance(policy, IdentityTenant) else policy(identity)
        return identity.tenant if meaning is IdentityTenant.FIXED else None

    def _remembered(self, context: Any, identity: Identity | None) -> str | None:
        """The tenant the caller chose before — `None` without `active_tenants`, or a choice.
        Nobody verified by auth, the caller is the context's `user_id`."""
        if self.active_tenants is None:
            return None
        subject = context.get(ContextKey.USER_ID) if identity is None else identity.subject
        session = None if identity is None else identity.session
        return self.active_tenants.find(subject, session) if subject else None

    def _refuse_leaving(
        self, identity: Identity | None, fixed: str | None, named: Iterable[str]
    ) -> None:
        """`PermissionDenied` when one of `named` is not `fixed`, the only tenant the credential
        works in."""
        other = next((one for one in named if one != fixed), None)
        if identity is not None and fixed is not None and other is not None:
            raise PermissionDenied.in_other_tenant(identity.subject, fixed, other)

    def _sent(self, context: Any, said: TenantContext) -> list[str]:
        """The tenants of `said` the caller sent, the active one first — never those the code
        named."""
        named = []
        if said.active and said_by_caller(context, ContextKey.TENANT_ID):
            named.append(said.active)
        if said_by_caller(context, ContextKey.TENANT_IDS):
            selection = {ContextKey.TENANT_IDS: context.get(ContextKey.TENANT_IDS)}
            named += TenantContext.of(selection).selected
        return named

    def _named(
        self, context: Any, said: TenantContext, identity: Identity | None, fixed: str | None
    ) -> Named:
        """The tenants the execution names, in this module's order; `said` is what its context
        does.

        1. The context's: the caller's word when a wire brought it, the code's otherwise.
        2. The first tenant an identifier answers — one asserted for nobody is left to the
           catalog, when there is one.
        3. What the caller chose before, judged as if named now; else the credential's own.
        Final: none — the only membership of the caller is still to be asked.
        `PermissionDenied` for a tenant named by the caller outside `fixed`, the only one its
        credential works in.
        """
        by_caller = said_by_caller(context, ContextKey.TENANT_ID) or said_by_caller(
            context, ContextKey.TENANT_IDS
        )
        if not said.is_empty:
            self._refuse_leaving(identity, fixed, self._sent(context, said))
            return Named(said, by_caller, judged=by_caller)
        identified = self._identified()
        if identified is not None:
            tenant, asserted, record = identified
            self._refuse_leaving(identity, fixed, [tenant])
            known_caller = bool(context.get(ContextKey.USER_ID))
            return Named(
                TenantContext(tenant, (tenant,)),
                by_caller=asserted,
                judged=asserted and (known_caller or self.catalog is None),
                records={} if record is None else {tenant: record},
            )
        remembered = None if fixed is not None else self._remembered(context, identity)
        if remembered is not None:
            return Named(
                TenantContext(remembered, (remembered,)), by_caller=True, judged=True
            )
        if identity is not None and identity.tenant is not None:
            return Named(TenantContext(identity.tenant, (identity.tenant,)))
        return Named(said, by_caller, judged=by_caller)

    def _store(self, context: Any, said: TenantContext, validated: Validated) -> None:
        """Context: what was identified, chosen or widened written on the execution's node and
        marked validated for the rest of it — on a node every execution shares (the process's, a
        bus's), answered and never stored."""
        if context.level in OWNED_LEVELS:
            return
        if validated.tenants.active != said.active:
            context.set(ContextKey.TENANT_ID, validated.tenants.active)
        if validated.tenants.selected != said.selected:
            context.set(ContextKey.TENANT_IDS, list(validated.tenants.selected))
        context.set(Validated, validated)

    def _already_validated(
        self, context: Any, validated: Validated, identity: Identity | None, entering: bool
    ) -> TenantContext:
        """What this execution validated already, asked again: the credential judged by every
        tenant the caller sent or chose, and what was only judged before recorded now."""
        named = self._sent(context, validated.tenants)
        if validated.chosen is not None:
            named.append(validated.chosen)
        self._refuse_leaving(identity, self.fixed_tenant(identity), named)
        if entering and validated.visited is not None:
            self._record_visited(context, validated.visited)
            context.set(Validated, replace(validated, visited=None))
        return validated.tenants

    def resolved(
        self,
        context: Any,
        status: TenantStatus = TenantStatus.ACTIVE,
        identity: Identity | None = None,
        entering: bool = True,
    ) -> TenantContext:
        """Context: the tenant context of the execution, identified and validated — chosen for
        the caller when it belongs to one tenant only, widened to the branches of what it chose.
        `status` is a lifecycle state the code accepts besides active (`with_tenant(t,
        status=...)`); what a caller names is always active. `identity` is who a guard verified;
        `entering=False`, the tenants judged and nothing recorded: the call may yet be refused.

        1. Validated already in this execution, by this subject, for these tenants: answered
           (`_already_validated`) — unless nothing is named and the credential has a tenant of its own.
        2. What the execution names (`_named`) — a credential that works in its own tenant
           alone, and another named: refused, `PermissionDenied`.
        3. Named by the caller outside what it may select: `TenantNotAllowed`.
        4. Nothing named and one membership: that tenant, chosen for the caller.
        5. What the caller chose, with a hierarchy: its active branches selected with it.
        6. Every selected tenant active in the catalog — or in `status`.
        7. A caller's tenant taken with no memberships to validate it: logged once; a caller
           let into tenants it is no member of by `cross_tenant`, or by a support access open
           there: recorded.
        Final: once all of it passed, stored for the rest of the execution (`_store`).
        """
        said = TenantContext.of(context)
        subject = context.get(ContextKey.USER_ID)
        validated = context.get(Validated)
        has_own = identity is not None and identity.tenant is not None
        if validated == Validated(said, subject) and not (said.is_empty and has_own):
            return self._already_validated(context, validated, identity, entering)
        named = self._named(context, said, identity, self.fixed_tenant(identity))
        tenants, by_caller = named.tenants, named.by_caller
        member_of = self._member_of(context)
        supported: dict[str, SupportAccess] = {}
        if member_of is not None and named.judged:
            supported = self._refuse_outside(context, tenants, member_of)
        if member_of is not None and tenants.is_empty and len(member_of) == 1:
            tenants, by_caller = TenantContext(next(iter(member_of)), tuple(member_of)), True
        known = dict(named.records)
        if by_caller and self.hierarchy:
            widened = self._widened(tenants.selected)
            known.update((one, record) for one, record in widened.items() if record)
            tenants = TenantContext(tenants.active, tuple(widened))
        accepted = TenantStatus.ACTIVE if by_caller else status
        records = self._served(tenants, known, accepted)
        if by_caller:
            self._warn_unvalidated(tenants.active)
        across = named.judged and member_of is None and self.memberships is not None
        visited = Visited(tenants.selected if across else (), supported)
        if entering:
            self._record_visited(context, visited)
        chosen = tenants.active if by_caller else None
        pending = None if entering or not (across or supported) else visited
        self._store(context, said, Validated(tenants, subject, records, chosen, pending))
        return tenants

    def chosen(self, context: Any) -> str | None:
        """The active tenant this execution validated when its caller chose it, now or before, or
        belongs to it alone — `None` for one the code named, or the credential's own."""
        validated = context.get(Validated)
        return validated.chosen if isinstance(validated, Validated) else None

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
