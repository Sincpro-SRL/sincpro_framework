"""What an administrator requires of a use case at runtime, beside what its code declares — for
every tenant or for one — stored, read per tenant, and judged on every call as an
`every_call` check.

Context: it only restricts. What the code declares holds whatever is required here, so a mistake
on the screen never opens what the code closed; a caller of tenant `bo` meets what every tenant
is required and what `bo` is. A requirement is judged as `requires` judges — the same providers,
the same refusal naming what was missing; a permission this replica does not know — a newer
replica's, a renamed one — is never met. Changing them is bounded as every administration is
(`AdministrationPolicy`, `DelegatedAdministration` by default) and done under the tenant's
administration lease: the platform for every tenant; a tenant's administrator for its own, and
only requiring, replacing or releasing what it holds itself. A requirement still refuses every
administrator who lacks it — whoever holds it, or the platform, releases it. Read at most once
each `check_interval` per tenant, one caller each; the writer's instance at once. A store that does
not answer leaves the last requirements read in effect — and a tenant never read is refused (503)
until it answers: what only restricts fails closed.
"""

import copy
import time
from collections.abc import Callable, Hashable, Iterable
from datetime import timedelta
from typing import Any

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.plugins.auth.access_control.domain.access import Access
from sincpro_framework.plugins.auth.access_control.domain.access_policies import (
    AccessPolicies,
    AccessPolicy,
    AccessPolicyStore,
)
from sincpro_framework.plugins.auth.access_control.services.decisions import Decisions
from sincpro_framework.plugins.auth.administration.adapters.locks import AdministrationLocks
from sincpro_framework.plugins.auth.administration.domain.policy import (
    AdministrationPolicy,
    DelegatedAdministration,
)
from sincpro_framework.plugins.auth.administration.domain.versioned_store import (
    fingerprint,
    update_versioned,
)
from sincpro_framework.plugins.auth.administration.infrastructure.tenant_cache import (
    TenantCache,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.events import (
    USE_CASE,
    AccessPolicyAdded,
    AccessPolicyRemoved,
    EventPublisher,
)
from sincpro_framework.plugins.auth.common.domain.identity import Identity
from sincpro_framework.plugins.auth.common.domain.permissions import (
    AccessCall,
    AccessDeclaration,
    AccessRequirement,
    DeclarationKind,
    Permission,
    RoleRequirement,
    Rule,
    declared_permissions,
)
from sincpro_framework.plugins.auth.common.infrastructure.event_publishing import (
    publish_event,
)
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    acting_tenant,
    current_identity,
)
from sincpro_framework.sincpro_logger import logger

RequirementsByCommand = dict[str, list[AccessRequirement]]
"""What holds for a tenant, by Command: every tenant's and its own."""


def _build_added_requirement(
    command: str, tenant: str | None, required: Iterable[str | RoleRequirement]
) -> AccessPolicy:
    """What `require` was given, as it is stored: the permissions by value, the roles of the one
    `auth.role(...)` — any other requirement is the code's to declare."""
    roles = [one for one in required if isinstance(one, RoleRequirement)]
    if len(roles) > 1:
        raise exceptions.InvalidGrant(
            f"{command}: name the roles in one auth.role(...) — any of them meets it"
        )
    others = [one for one in required if not isinstance(one, (str, RoleRequirement))]
    if others:
        raise exceptions.InvalidGrant(
            f"{command}: only permissions and auth.role(...) are required at runtime"
        )
    return AccessPolicy(
        command=command,
        tenant=tenant,
        permissions=frozenset(str(one) for one in required if isinstance(one, str)),
        roles=frozenset(roles[0].roles) if roles else frozenset(),
    )


def _unknown_permission(value: str) -> Rule:
    """A requirement never met: a permission this replica's code does not declare."""
    return Rule(f"{value}, which this service does not know", lambda call: False)


class PolicyAdministration:
    """The requirements `store` holds, judged by `access` on every call."""

    def __init__(
        self,
        access: Access,
        store: AccessPolicyStore,
        permissions: Iterable[Permission] | None = None,
        policy: AdministrationPolicy | None = None,
        locks: AdministrationLocks | None = None,
        check_interval: timedelta = timedelta(seconds=1),
        clock: Callable[[], float] = time.monotonic,
        publisher: EventPublisher | None = None,
    ) -> None:
        """`permissions` is what may be required — every `Permission` the code declares when not
        given, read when asked: a permission no code declares protects nothing."""
        self.decisions: Decisions = Decisions(access)
        self.store = store
        self._permissions = (
            None if permissions is None else {member.value: member for member in permissions}
        )
        self.policy: AdministrationPolicy = policy or DelegatedAdministration()
        self.locks: AdministrationLocks = locks or AdministrationLocks()
        self.publisher = publisher
        self._cache: TenantCache[RequirementsByCommand] = TenantCache(
            read=self._load,
            build=self._index_by_command,
            what="the access policies",
            check_interval=check_interval,
            clock=clock,
        )

    def with_access(self, access: Access) -> "PolicyAdministration":
        """These requirements — the same store, bound, leases and what was read — judged by
        `access`: what `AccessControl.using` gives the copy it makes."""
        copied = copy.copy(self)
        copied.decisions = Decisions(access)
        return copied

    @property
    def permissions(self) -> dict[str, Permission]:
        """What may be required, by value."""
        return declared_permissions() if self._permissions is None else self._permissions

    def _load(self, tenant: str | None) -> tuple[tuple[Hashable, ...], Any]:
        """The fingerprint and the requirements of every tenant and of `tenant`."""
        shared = self.store.read(None)
        own = AccessPolicies() if tenant is None else self.store.read(tenant)
        return fingerprint(shared, own), (shared.requirements, own.requirements)

    def _to_requirements(self, added: AccessPolicy) -> list[AccessRequirement]:
        """`added` as `requires` takes it: every permission — one this replica does not know
        never met, and logged — and one of the roles."""
        required: list[AccessRequirement] = []
        known = self.permissions
        for value in sorted(added.permissions):
            member = known.get(value)
            if member is None:
                logger.warning(
                    "a requirement added at runtime names a permission this service does not "
                    "know: never met",
                    command=added.command,
                    permission=value,
                )
                required.append(_unknown_permission(value))
            else:
                required.append(member)
        if added.roles:
            required.append(RoleRequirement(tuple(sorted(added.roles))))
        return required

    def _index_by_command(
        self, content: tuple[Iterable[AccessPolicy], ...]
    ) -> RequirementsByCommand:
        """What every tenant and the tenant require, by Command, as `requires` takes it.

        Context: converted once per read of the store — never on each call — so a permission
        this replica does not know is logged once per change, not on every request.
        """
        by_command: RequirementsByCommand = {}
        for requirements in content:
            for one in requirements:
                by_command.setdefault(one.command, []).extend(self._to_requirements(one))
        return by_command

    def check(self, call: AccessCall) -> bool:
        """The `every_call` check: what is required of `call.command` in the tenant the caller
        acts in (`acting_tenant`) — its own, else the one the call names, so a token of no
        tenant never steps around a tenant's requirements —,
        judged as `requires` judges — its refusal raised, so it names what was missing; the
        store's error raised for a tenant never read while it does not answer."""
        required = self._cache.get(acting_tenant(call.identity, call.context)).get(
            call.command, []
        )
        if not required:
            return True
        refused = self.decisions.evaluate_declaration(
            call.identity,
            AccessDeclaration(DeclarationKind.REQUIRES, tuple(required)),
            call.use_case,
            call.resource,
            call.context,
            call.dto,
        )
        if refused is not None:
            raise refused
        return True

    def required(self, tenant: str | None = None) -> tuple[AccessPolicy, ...]:
        """The requirements added for exactly this scope — what a screen lists."""
        return self.store.read(tenant).requirements

    def _validate_holds(
        self, actor: Identity, added: AccessPolicy | None, action: str
    ) -> None:
        """`actor` holds every permission and role `added` names — what it may require or
        release."""
        if added is not None:
            self.policy.validate_holds(
                actor, action, permissions=added.permissions, roles=added.roles
            )

    def _write(
        self, tenant: str | None, change: Callable[[AccessPolicies], AccessPolicies]
    ) -> None:
        """Apply `change` under the tenant's lease, over the version read; this instance reads
        again on its next call."""
        with self.locks.acquire(tenant):
            update_versioned(self.store, tenant, change)
        self._cache.invalidate(tenant, everything=tenant is None)

    def require(
        self,
        command: type | str,
        *required: str | RoleRequirement,
        tenant: str | None = None,
    ) -> AccessPolicy:
        """From now on `command`'s use case also requires every permission named and, with an
        `auth.role(...)`, one of its roles — for `tenant`, or every tenant — replacing what was
        required of it in that scope before. A permission is a `Permission` member or its value,
        as a screen sends it.

            auth.policies.require(CommandRefund, BillingPermission.APPROVE, tenant="bo")
            auth.policies.require(CommandRefund, auth.role("cash.lead@bo"), tenant="bo")

        1. Who acts may administer the scope — every tenant's is the platform's.
        2. A use case no guarded bus answers, a permission no code declares, more than one
           `auth.role(...)`, or nothing named: `InvalidGrant`.
        3. Under the tenant's lease: who acts holds what it requires, and what it replaces.
        Final: written over the version read, and published (`AccessPolicyAdded`).
        """
        name = command if isinstance(command, str) else qualified_name(command)
        actor = current_identity()
        action = f"requiring more of {name}"
        self.policy.validate_tenant(actor, tenant, action)
        wanted = _build_added_requirement(name, tenant, required)
        if name not in self.decisions.access.guarded_use_cases():
            raise exceptions.InvalidGrant(f"{name} is not a use case of a bus guarded")
        unknown = sorted(wanted.permissions - self.permissions.keys())
        if unknown:
            raise exceptions.InvalidGrant(f"{', '.join(unknown)}: no code declares it")
        if not wanted.permissions and not wanted.roles:
            raise exceptions.InvalidGrant(f"{name}: name a permission or a role to require")

        def requiring(added: AccessPolicies) -> AccessPolicies:
            self._validate_holds(actor, added.find(name), action)
            self._validate_holds(actor, wanted, action)
            return added.replace(wanted)

        self._write(tenant, requiring)
        publish_event(
            self.publisher,
            AccessPolicyAdded(
                entity_type=USE_CASE,
                entity_id=name,
                tenant=tenant,
                permissions=sorted(wanted.permissions),
                roles=sorted(wanted.roles),
            ),
        )
        return wanted

    def release(self, command: type | str, tenant: str | None = None) -> None:
        """Nothing required of `command`'s use case at runtime in that scope any more — by
        whoever may administer it and holds what was required; published (`AccessPolicyRemoved`).
        Nothing when nothing was required."""
        name = command if isinstance(command, str) else qualified_name(command)
        actor = current_identity()
        action = f"releasing {name}"
        self.policy.validate_tenant(actor, tenant, action)
        released = [False]

        def releasing(added: AccessPolicies) -> AccessPolicies:
            before = added.find(name)
            self._validate_holds(actor, before, action)
            released[0] = before is not None
            return added.remove(name)

        if self.store.read(tenant).find(name) is None:
            return
        self._write(tenant, releasing)
        if released[0]:
            publish_event(
                self.publisher,
                AccessPolicyRemoved(entity_type=USE_CASE, entity_id=name, tenant=tenant),
            )
