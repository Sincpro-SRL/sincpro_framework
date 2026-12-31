"""Tenancy beside auth: one rule for the tenant an identity acts in — its own, else the one the
call names (`acting_tenant`) — read alike by the requirements added at runtime, the roles
assigned per tenant and the entitlements; and tenancy validating, inside the guard, that the
verified subject may name that tenant.

Each test below was a gap the audit of 2026-11 found and confirmed by running it.
"""

from dataclasses import dataclass
from typing import Any

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import EntrypointKind
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.plugins.auth import (
    AccessControl,
    Identity,
    PermissionDenied,
    Unauthenticated,
    security,
)
from sincpro_framework.plugins.auth.access_control.adapters.access_policies import (
    InMemoryAccessPolicies,
)
from sincpro_framework.plugins.auth.common.domain.claim_mapping import ClaimMapping
from sincpro_framework.plugins.auth.grants import Assignment, GrantResolver
from sincpro_framework.plugins.auth.grants.adapters.stores import InMemoryGrants
from sincpro_framework.plugins.tenancy import Tenancy, TenantNotAllowed, TenantRequired
from sincpro_framework.plugins.tenancy.adapters.identity import IdentityMemberships
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryMemberships
from tests.plugins.auth.test_grants import BillingPermission, catalog
from tests.plugins.auth.test_runtime_policies import (
    APPROVE,
    Answer,
    CommandApprovePayment,
    PaymentPermission,
    billing,
)


def _run(bus: BoundedContext, dto: Any, identity: Identity, context: dict) -> Answer:
    with security.as_identity(identity), bus.context(context, kind=EntrypointKind.REST):
        answered = bus(dto, Answer)
    assert answered is not None
    return answered


def test_a_token_of_no_tenant_meets_the_requirements_of_the_tenant_it_acts_in():
    auth = AccessControl[PaymentPermission](policies=InMemoryAccessPolicies())
    bus = billing(auth)
    with security.as_identity(
        Identity.user("user:root-bo", tenant="bo", roles={"cash.supervisor@bo"})
    ):
        auth.policies.require(APPROVE, auth.role("cash.supervisor@bo"), tenant="bo")
    of_several = Identity.user("user:multi", permissions={PaymentPermission.READ})

    with pytest.raises(PermissionDenied, match="cash.supervisor@bo"):
        _run(bus, CommandApprovePayment(number="F-1"), of_several, {"tenant_id": "bo"})
    assert _run(bus, CommandApprovePayment(number="F-1"), of_several, {"tenant_id": "pe"}).by


def test_the_roles_assigned_in_a_tenant_hold_where_the_call_acts():
    grants = InMemoryGrants()
    grants.assign(Assignment(subject="user:ana", tenant="bo", role="billing.manager"))
    resolver = GrantResolver(catalog, grants)
    of_several = Identity.user("user:ana")
    with BoundedContext("acting", log_after_execution=False).context({"tenant_id": "bo"}):
        assert BillingPermission.ISSUE in resolver.resolve(of_several).permissions
    assert resolver.resolve(of_several).permissions == frozenset()


def test_a_platform_identity_keeps_what_entitlements_gate():
    grants = InMemoryGrants()
    grants.assign(Assignment(subject="user:root", tenant=None, role="billing.manager"))
    resolver = GrantResolver(catalog, grants, entitlements=True)
    assert BillingPermission.ISSUE in resolver.resolve(Identity.user("user:root")).permissions


def test_a_tenant_claim_that_is_a_list_is_refused_never_read_as_text():
    mapping = ClaimMapping(tenant="orgs")
    with pytest.raises(Unauthenticated, match="as list"):
        mapping.identity({"sub": "ana", "orgs": ["bo", "pe"]}, "idp")
    assert mapping.identity({"sub": "ana", "orgs": "bo"}, "idp").tenant == "bo"


class CommandWhere(DataTransferObject):
    pass


def test_tenancy_validates_the_verified_subject_inside_the_guard():
    """auth binds who the caller is (`user_id`); tenancy, just inside the guard, checks the
    tenant the caller names against that subject's memberships."""
    auth = AccessControl[PaymentPermission]()
    tenancy = Tenancy(memberships=InMemoryMemberships({"user:ana": ["bo", "pe"]}))
    bus = BoundedContext("tenancy-guarded", log_after_execution=False)

    @bus.feature(CommandWhere)
    class Where(Feature):
        def execute(self, dto: CommandWhere) -> Answer:
            return Answer(by=self.tenancy.active or "")

    auth.on(bus)
    tenancy.on(bus)
    ana = Identity.user("user:ana")
    assert _run(bus, CommandWhere(), ana, {"tenant_id": "pe"}).by == "pe"
    with pytest.raises(TenantNotAllowed):
        _run(bus, CommandWhere(), ana, {"tenant_id": "cl"})
    with pytest.raises(TenantNotAllowed):  # a verified subject of no membership there
        _run(bus, CommandWhere(), Identity.user("user:eve"), {"tenant_id": "bo"})


def test_a_platform_role_holds_in_every_tenant_the_platform_enters():
    """root holds billing.manager in no tenant — the platform's —, and keeps it when the call
    names a tenant, beside what it holds there; a tenant's entitlements never take it away."""
    grants = InMemoryGrants()
    grants.assign(Assignment(subject="user:root", tenant=None, role="billing.manager"))
    resolver = GrantResolver(catalog, grants, entitlements=True)
    with BoundedContext("acting-platform", log_after_execution=False).context(
        {"tenant_id": "pe"}
    ):
        assert (
            BillingPermission.ISSUE
            in resolver.resolve(Identity.user("user:root")).permissions
        )


def test_a_token_of_no_tenant_never_embeds_the_tenant_its_sign_in_named():
    """Signed in while the request named tenant A, a token of no tenant embeds only what holds in
    no tenant — A's admin role would otherwise travel into every other tenant."""
    from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
    from tests.plugins.auth.test_token_issuer import bearer, issuer

    grants = InMemoryGrants()
    grants.assign(Assignment(subject="user:ana", tenant="bo", role="billing.manager"))
    sessions = issuer(embed_permissions=True, resolvers=[GrantResolver(catalog, grants)])
    with BoundedContext("sign-in", log_after_execution=False).context({"tenant_id": "bo"}):
        tokens = sessions.issue(Identity.user("user:ana"))
    verified = JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    assert verified is not None and BillingPermission.ISSUE not in verified.permissions


@dataclass
class Receipt(Entity):
    tenant_id: str | None = None


class QueryReceipts(DataTransferObject):
    pass


class ResponseReceipts(DataTransferObject):
    count: int


def test_the_token_is_the_only_word_on_which_tenants_a_caller_reaches():
    """With `IdentityMemberships`, what the verified token carries — its tenant, or the ones a
    claim lists — is what a caller may name: a token of no company names none, and, the bus
    isolating what declares nothing, reads nothing partitioned."""
    tenancy = Tenancy(memberships=IdentityMemberships(claim="organization"))
    tenancy.discriminator(Receipt)
    store = MemoryRepository().add(Receipt(tenant_id="acme"), Receipt(tenant_id="globex"))
    bus = BoundedContext("tenancy-token", log_after_execution=False)
    bus.add_dependency("store", store)
    AccessControl().on(bus)
    tenancy.on(bus)

    @bus.feature(QueryReceipts)
    class Receipts(Feature):
        def execute(self, dto: QueryReceipts) -> ResponseReceipts:
            return ResponseReceipts(count=self.store.count(Receipt, Criteria()).value)

    def count(identity: Identity, context: dict) -> int:
        with security.as_identity(identity), bus.context(context, kind=EntrypointKind.REST):
            return bus(QueryReceipts(), ResponseReceipts).count

    of_acme = Identity.user("user:ana", tenant="acme")
    of_none = Identity.user("user:bob")
    of_two = Identity.user("user:eve").model_copy(
        update={"claims": {"organization": {"acme": {}, "globex": {}}}}
    )

    assert count(of_acme, {}) == 1
    with pytest.raises(PermissionDenied, match="acts in tenant 'acme'"):
        count(of_acme, {"tenant_id": "globex"})
    with pytest.raises(TenantNotAllowed, match="user:bob is not a member of acme"):
        count(of_none, {"tenant_id": "acme"})
    with pytest.raises(TenantRequired):
        count(of_none, {})
    assert count(of_two, {"tenant_id": "globex"}) == 1
    assert count(of_two, {"tenant_ids": ["acme", "globex"]}) == 2


def test_identity_memberships_answer_only_for_the_identity_in_play():
    """Nobody calling reaches nothing; another subject than the identity's reaches nothing; a
    claim of one text names one tenant."""
    memberships = IdentityMemberships(claim="org")
    of_ana = Identity.user("user:ana", tenant="acme").model_copy(
        update={"claims": {"org": "globex"}}
    )

    assert memberships.tenants_of("user:ana") == {}
    with security.as_identity(of_ana):
        assert set(memberships.tenants_of("user:ana")) == {"acme", "globex"}
        assert memberships.tenants_of("user:bob") == {}
