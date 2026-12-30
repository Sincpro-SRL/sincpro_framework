"""`RuntimePolicies`: what an administrator requires of a use case at runtime, beside what its
code declares — for every tenant or for one — without a deploy.

    auth = AccessControl[BillingPermission](providers=jwt, policies=True)
    auth.policies.require(CommandApprovePayment, BillingPermission.APPROVE)         every tenant
    auth.policies.require(CommandApprovePayment, auth.role("cash.lead@bo"), tenant="bo")
    auth.policies.release(CommandApprovePayment, tenant="bo")

Context: the facade of `PolicyAdministration`, where what it only restricts, who may change
it and how each replica reads it are decided.
"""

import copy
import time
from collections.abc import Callable, Iterable
from datetime import timedelta

from sincpro_framework.plugins.auth.access_control.domain.access import Access
from sincpro_framework.plugins.auth.access_control.domain.access_policies import (
    AccessPolicy,
    AccessPolicyStore,
)
from sincpro_framework.plugins.auth.access_control.services.policy_administration import (
    PolicyAdministration,
)
from sincpro_framework.plugins.auth.administration.adapters.locks import AdministrationLocks
from sincpro_framework.plugins.auth.administration.domain.policy import AdministrationPolicy
from sincpro_framework.plugins.auth.common.domain.events import EventPublisher
from sincpro_framework.plugins.auth.common.domain.permissions import (
    AccessCall,
    Permission,
    RoleRequirement,
)


class RuntimePolicies:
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
        given, read when asked: a permission no code declares protects nothing. `policy` bounds
        who may change them (`DelegatedAdministration()` when not given)."""
        self._administration = PolicyAdministration(
            access, store, permissions, policy, locks, check_interval, clock, publisher
        )

    @property
    def store(self) -> AccessPolicyStore:
        """Where the requirements are stored — shared by every replica reading it."""
        return self._administration.store

    @property
    def permissions(self) -> dict[str, Permission]:
        """What may be required, by value."""
        return self._administration.permissions

    def with_access(self, access: Access) -> "RuntimePolicies":
        """These requirements — the same store, bound, leases and what was read — judged by
        `access`: what `AccessControl.using` gives the copy it makes."""
        copied = copy.copy(self)
        copied._administration = self._administration.with_access(access)
        return copied

    def check(self, call: AccessCall) -> bool:
        """The `every_call` check: what is required of `call.command` for the caller's tenant,
        its refusal raised naming what was missing."""
        return self._administration.check(call)

    def required(self, tenant: str | None = None) -> tuple[AccessPolicy, ...]:
        """The requirements added for exactly this scope — what a screen lists."""
        return self._administration.required(tenant)

    def require(
        self,
        command: type | str,
        *required: str | RoleRequirement,
        tenant: str | None = None,
    ) -> AccessPolicy:
        """From now on `command`'s use case also requires every permission named and, with an
        `auth.role(...)`, one of its roles — for `tenant`, or every tenant — replacing what was
        required of it in that scope before; published (`AccessPolicyAdded`).

            auth.policies.require(CommandRefund, BillingPermission.APPROVE, tenant="bo")
            auth.policies.require(CommandRefund, auth.role("cash.lead@bo"), tenant="bo")
        """
        return self._administration.require(command, *required, tenant=tenant)

    def release(self, command: type | str, tenant: str | None = None) -> None:
        """Nothing required of `command`'s use case at runtime in that scope any more;
        published (`AccessPolicyRemoved`)."""
        self._administration.release(command, tenant)
