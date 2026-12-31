"""A person who works in several companies chooses the one to work in — `SwitchTenant` on a bus,
end to end: one sign-in, a resource per company, the session moved by a use case (#481).

What has to hold: the call that switches ends where it began and every later call with the same
token works in the new tenant, with its own address, credential and settings; two systems of one
company are two tenants; a tenant that is not the caller's, or not served, is refused and the
session stays; a caller whose tenant was suspended can still choose another; a credential with no
session is told so.
"""

from dataclasses import dataclass

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import EntrypointKind
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.auth import AccessControl, Credentials, Identity, security
from sincpro_framework.plugins.auth.accounts import IssuedTokens, TokenIssuer
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.session_attributes import (
    InMemorySessionAttributes,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.plugins.tenancy import (
    GetTenantContext,
    ResponseTenantContext,
    ResponseTenantSwitched,
    SwitchTenant,
    Tenancy,
    Tenant,
    TenantNotAllowed,
    TenantStatus,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)


@dataclass
class Odoo:
    """The client of one system: its address and its own credential."""

    url: str
    credential: str


class QueryWhereAmI(DataTransferObject):
    pass


class ResponseWhereAmI(DataTransferObject):
    url: str
    credential: str
    agents: list[str]


class SystemSettings(DataTransferObject):
    agents: list[str] = []


def system(tenant: str, url: str, credential: str, *agents: str) -> Tenant:
    return Tenant(
        tenant,
        placement={"url": url, "credential": credential},
        settings={"agents": list(agents)},
    )


class Platform:
    """The service: two systems of acme, one of globex, one nobody of these reaches."""

    def __init__(self) -> None:
        self.catalog = InMemoryTenantCatalog(
            system("acme-sales", "https://acme.example", "key-1", "sales"),
            system("acme-mail", "https://acme.example", "key-2", "mail"),
            system("globex", "https://globex.example", "key-3", "sales", "mail"),
            system("initech", "https://initech.example", "key-4"),
        )
        memberships = InMemoryMemberships()
        for one in ("acme-sales", "acme-mail", "globex"):
            memberships.join("user:ana", one)
        self.issuer = TokenIssuer(
            "https://platform.example",
            audience="platform",
            keys=SigningKeys.hmac({"k": "a token secret of thirty-two bytes!"}),
            refresh_tokens=InMemoryRefreshTokens(),
            revocations=InMemoryRevocations(),
            session_attributes=InMemorySessionAttributes(),
            memberships=memberships,
        )
        self.auth = AccessControl(providers=[JwtProvider.for_token_issuer(self.issuer)])
        self.tenancy = Tenancy(
            memberships=memberships, catalog=self.catalog, sessions=self.issuer
        )
        self.bus = BoundedContext("platform", log_after_execution=False)
        clients = self.tenancy.per_tenant(lambda tenant: Odoo(**tenant.placement))
        self.bus.add_dependency("odoo", clients.routed())
        self.auth.on(self.bus)
        self.tenancy.on(self.bus)

        @self.bus.feature(QueryWhereAmI)
        @self.auth.authenticated
        class WhereAmI(Feature):
            def execute(self, dto: QueryWhereAmI) -> ResponseWhereAmI:
                return ResponseWhereAmI(
                    url=self.odoo.url,
                    credential=self.odoo.credential,
                    agents=self.tenancy.settings(SystemSettings).agents,
                )

        @self.bus.feature([GetTenantContext, SwitchTenant])
        @self.tenancy.without_tenant(reason="a person choosing the company to work in")
        @self.auth.authenticated
        class MyTenants(TenantUseCases): ...

    def call(self, tokens: IssuedTokens, *dtos: DataTransferObject) -> list:
        """One request of the client holding `tokens`: each DTO, in the same call."""
        credentials = Credentials(
            transport="http",
            headers={"authorization": f"Bearer {tokens.access_token.get_secret_value()}"},
        )
        with (
            security.as_identity(self.auth.authenticate(credentials)),
            self.bus.context({}, kind=EntrypointKind.REST),
        ):
            return [self.bus(dto) for dto in dtos]


@pytest.fixture
def platform() -> Platform:
    return Platform()


@pytest.fixture
def ana(platform: Platform) -> IssuedTokens:
    return platform.issuer.issue(Identity.user("user:ana", tenant="acme-sales"))


def test_the_next_call_with_the_same_token_works_in_the_other_system(platform, ana):
    [before] = platform.call(ana, QueryWhereAmI())
    assert (before.url, before.credential) == ("https://acme.example", "key-1")

    [answer] = platform.call(ana, SwitchTenant(tenant="globex"))
    assert answer == ResponseTenantSwitched(tenant="globex", previous="acme-sales")

    [after] = platform.call(ana, QueryWhereAmI())
    assert (after.url, after.credential) == ("https://globex.example", "key-3")
    assert after.agents == ["sales", "mail"]


def test_two_systems_of_one_company_are_two_tenants(platform, ana):
    platform.call(ana, SwitchTenant(tenant="acme-mail"))

    [now] = platform.call(ana, QueryWhereAmI())
    assert (now.url, now.credential, now.agents) == (
        "https://acme.example",
        "key-2",
        ["mail"],
    )


def test_the_call_that_switches_ends_where_it_began(platform, ana):
    _, during = platform.call(ana, SwitchTenant(tenant="globex"), QueryWhereAmI())

    assert during.credential == "key-1"


def test_a_tenant_not_the_caller_s_or_not_served_is_refused_and_the_session_stays(
    platform, ana
):
    with pytest.raises(TenantNotAllowed):
        platform.call(ana, SwitchTenant(tenant="initech"))
    platform.catalog.put(Tenant("globex", status=TenantStatus.SUSPENDED))
    with pytest.raises(TenantNotAllowed):
        platform.call(ana, SwitchTenant(tenant="globex"))

    [still] = platform.call(ana, QueryWhereAmI())
    assert still.credential == "key-1"


def test_a_caller_whose_tenant_was_suspended_can_choose_another(platform, ana):
    platform.call(ana, SwitchTenant(tenant="globex"))
    platform.catalog.put(Tenant("globex", status=TenantStatus.SUSPENDED))
    with pytest.raises(TenantNotAllowed):
        platform.call(ana, QueryWhereAmI())

    platform.call(ana, SwitchTenant(tenant="acme-sales"))

    [now] = platform.call(ana, QueryWhereAmI())
    assert now.credential == "key-1"


def test_the_caller_is_told_the_tenants_to_choose_from(platform, ana):
    [context] = platform.call(ana, GetTenantContext())

    assert isinstance(context, ResponseTenantContext)
    assert context.allowed == ["acme-mail", "acme-sales", "globex"]


def test_a_member_who_leaves_is_signed_out_of_the_sessions_moved_there(platform, ana):
    platform.call(ana, SwitchTenant(tenant="globex"))

    platform.tenancy.leave("user:ana", "globex")

    assert platform.issuer.sessions_of("user:ana") == []


def test_a_credential_with_no_session_is_told_so(platform):
    service = Identity.service("importer")
    with security.as_identity(service), platform.bus.context({}, kind=EntrypointKind.REST):
        with pytest.raises(TenantNotAllowed, match="no session"):
            platform.bus(SwitchTenant(tenant="globex"))


def test_switching_needs_the_sessions_and_says_so():
    tenancy = Tenancy(memberships=InMemoryMemberships())
    with pytest.raises(ProgrammingError, match="sessions="):
        tenancy.switch_session("globex")
