"""Someone of the platform let into a customer's tenant for a reason, until it ends — and a member
taken out of a tenant signed out of it:

- a support access lets its caller into a tenant it is no member of, every execution recorded
  with the reason and the end (`TenantEnteredAcross`); refused again once it ends or is closed;
- one is opened by a known caller, with a reason, for a while — eight hours at most by default —,
  in a tenant the catalog serves;
- the built-in use cases open and close one;
- a member who leaves a tenant — `tenancy.leave`, the built-in `LeaveTenant` — is signed out of
  its sessions in that tenant, and only there, through auth's `TokenIssuer`.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import EntrypointKind
from sincpro_framework.ddd.exceptions import InvalidValue
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.auth import Identity
from sincpro_framework.plugins.auth.accounts import IssuedTokens, TokenIssuer
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.common.domain.exceptions import (
    PermissionDenied,
    Unauthenticated,
)
from sincpro_framework.plugins.tenancy import (
    CloseSupportAccess,
    LeaveTenant,
    OpenSupportAccess,
    ResponseSupportAccess,
    SupportAccessClosed,
    SupportAccessOpened,
    Tenancy,
    Tenant,
    TenantEnteredAcross,
    TenantNotAllowed,
    TenantStatus,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.support import SupportAccesses
from sincpro_framework.test_environment.unit import ManualClock

CALLER = EntrypointKind.REST
SUPPORT = {"user_id": "user:soporte"}
IN_ACME = {"user_id": "user:soporte", "tenant_id": "acme"}


class Recorder:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def publish(self, event: Any, /) -> None:
        self.events.append(event)

    def of(self, kind: type) -> list[Any]:
        return [one for one in self.events if isinstance(one, kind)]


class QueryWhere(DataTransferObject):
    pass


class ResponseWhere(DataTransferObject):
    active: str | None = None


class CommandOpen(OpenSupportAccess):
    pass


class CommandClose(CloseSupportAccess):
    pass


class CommandLeave(LeaveTenant):
    pass


def billing(name: str, tenancy: Tenancy) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)
    tenancy.on(bus)

    @bus.feature(QueryWhere)
    @tenancy.required
    class Where(Feature):
        def execute(self, dto: QueryWhere) -> ResponseWhere:
            return ResponseWhere(active=self.tenancy.active)

    @bus.feature([CommandOpen, CommandClose, CommandLeave])
    class Tenants(TenantUseCases):
        pass

    return bus


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(datetime(2026, 11, 30, 12, 0, tzinfo=UTC))


@pytest.fixture
def told() -> Recorder:
    return Recorder()


@pytest.fixture
def tenancy(clock, told) -> Tenancy:
    return Tenancy(
        memberships=InMemoryMemberships({"user:ana": ["acme"]}),
        catalog=InMemoryTenantCatalog(
            Tenant("acme"), Tenant("globex"), Tenant("hooli", status=TenantStatus.SUSPENDED)
        ),
        support=SupportAccesses(now=clock.now),
        publisher=told,
    )


def where(bus: BoundedContext) -> str | None:
    with bus.context(IN_ACME, kind=CALLER):
        answer: Any = bus(QueryWhere(), ResponseWhere)
    return None if answer is None else answer.active


def test_support_enters_a_tenant_it_is_no_member_of_for_a_reason_until_it_ends(
    tenancy, clock, told
):
    bus = billing("support-enters", tenancy)
    with pytest.raises(TenantNotAllowed):
        where(bus)

    with bus.context(SUPPORT):
        access = tenancy.open_support_access(
            "acme", "ticket #4127: the invoice will not print", timedelta(minutes=30)
        )

    assert where(bus) == "acme"
    with bus.context(IN_ACME, kind=CALLER):
        assert tenancy.allows("acme") and not tenancy.allows("globex")
    [entered] = told.of(TenantEnteredAcross)
    assert (entered.entity_id, entered.reason, entered.until) == (
        "acme",
        "ticket #4127: the invoice will not print",
        access.until,
    )
    [opened] = told.of(SupportAccessOpened)
    assert (opened.entity_id, opened.actor, opened.until) == (
        "acme",
        "user:soporte",
        clock.now() + timedelta(minutes=30),
    )
    clock.advance(minutes=31)
    with pytest.raises(TenantNotAllowed):
        where(bus)


def test_a_support_access_closed_before_it_ends_lets_nobody_in(tenancy, told):
    bus = billing("support-closed", tenancy)
    with bus.context(SUPPORT):
        tenancy.open_support_access("acme", "ticket #4127")
        tenancy.close_support_access("acme")

    with pytest.raises(TenantNotAllowed):
        where(bus)
    assert [one.entity_id for one in told.of(SupportAccessClosed)] == ["acme"]


def test_one_is_opened_by_a_known_caller_with_a_reason_for_a_while_in_a_served_tenant(
    tenancy,
):
    bus = billing("support-refusals", tenancy)
    with bus.context(SUPPORT):
        with pytest.raises(InvalidValue, match="says why"):
            tenancy.open_support_access("acme", "  ")
        with pytest.raises(InvalidValue, match="lasts some time"):
            tenancy.open_support_access("acme", "ticket", timedelta(0))
        with pytest.raises(InvalidValue, match="at most 8:00:00"):
            tenancy.open_support_access("acme", "ticket", timedelta(days=3650))
        with pytest.raises(TenantNotAllowed, match="suspended"):
            tenancy.open_support_access("hooli", "ticket")
        with pytest.raises(TenantNotAllowed, match="unknown"):
            tenancy.open_support_access("nobody", "ticket")
    with bus.context({}):
        with pytest.raises(TenantNotAllowed, match="known caller"):
            tenancy.open_support_access("acme", "ticket")
    with bus.context(SUPPORT):
        with pytest.raises(ProgrammingError, match="support="):
            Tenancy().open_support_access("acme", "ticket")


def test_the_built_in_use_cases_open_and_close_a_support_access(tenancy):
    bus = billing("support-built-ins", tenancy)

    with bus.context(SUPPORT, kind=CALLER):
        opened = bus(
            CommandOpen(tenant="acme", reason="ticket #4127", minutes=15),
            ResponseSupportAccess,
        )
    assert opened is not None and opened.open
    assert where(bus) == "acme"

    with bus.context(SUPPORT, kind=CALLER):
        closed = bus(CommandClose(tenant="acme"), ResponseSupportAccess)
    assert closed is not None and not closed.open
    with pytest.raises(TenantNotAllowed):
        where(bus)


SECRET = "a token secret of thirty-two bytes!"


def refresh_of(tokens: IssuedTokens) -> str:
    assert tokens.refresh_token is not None
    return tokens.refresh_token.get_secret_value()


@pytest.mark.parametrize("door", ["tenancy.leave", "LeaveTenant"])
def test_a_member_who_leaves_a_tenant_is_signed_out_of_its_sessions_there_only(door):
    memberships = InMemoryMemberships({"user:ana": ["acme", "globex"]})
    issuer = TokenIssuer(
        "https://erp.sincpro.bo",
        audience="erp",
        keys=SigningKeys.hmac({"2026-11": SECRET}),
        refresh_tokens=InMemoryRefreshTokens(),
        revocations=InMemoryRevocations(),
        memberships=memberships,
    )
    tenancy = Tenancy(memberships=memberships, sessions=issuer)
    in_acme = issuer.issue(Identity.user("user:ana", tenant="acme"))
    in_globex = issuer.issue(Identity.user("user:ana", tenant="globex"))

    if door == "tenancy.leave":
        tenancy.leave("user:ana", "globex")
    else:
        billing("support-leave", tenancy)(CommandLeave(subject="user:ana", tenant="globex"))

    assert set(memberships.tenants_of("user:ana")) == {"acme"}
    with pytest.raises(Unauthenticated, match="session revoked"):
        issuer.refresh(refresh_of(in_globex))
    still = issuer.refresh(refresh_of(in_acme))
    with pytest.raises(PermissionDenied, match="no member of globex"):
        issuer.refresh(refresh_of(still), tenant="globex")


def test_with_no_sessions_leaving_ends_the_membership_alone():
    memberships = InMemoryMemberships({"user:ana": ["acme", "globex"]})

    Tenancy(memberships=memberships).leave("user:ana", "globex")

    assert set(memberships.tenants_of("user:ana")) == {"acme"}
    with pytest.raises(ProgrammingError, match="memberships="):
        Tenancy().leave("user:ana", "globex")
