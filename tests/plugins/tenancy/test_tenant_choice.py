"""Which tenant a call works in, whoever chooses it: the code, the client of the call, the choice
stored by the backend, or the credential — one order for all, judged by the memberships, and with
the permissions the caller holds in the tenant chosen.

    the code (`with_tenant`)  >  what the call names  >  what was chosen before  >  the credential's
"""

from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import ContextKey, EntrypointKind
from sincpro_framework.entrypoints import Profile, RestGateway
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.auth import (
    AccessControl,
    Credentials,
    Identity,
    Permission,
    PermissionDenied,
    security,
    select_tenants,
)
from sincpro_framework.plugins.auth.accounts import IssuedTokens, TokenIssuer
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    acting_tenant,
)
from sincpro_framework.plugins.auth.grants import GrantCatalog, GrantResolver, Role
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.plugins.tenancy import (
    ActiveTenants,
    GetTenantContext,
    IdentityTenant,
    ResponseTenantContext,
    ResponseTenantSwitched,
    SwitchTenant,
    Tenancy,
    TenantNotAllowed,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.active_tenants import (
    InMemoryActiveTenants,
    RememberedBy,
)
from sincpro_framework.plugins.tenancy.adapters.grants import MembershipRoles
from sincpro_framework.plugins.tenancy.adapters.identification import ByHeader
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryMemberships

HEADER = "x-tenant-id"


class ShopPermission(Permission):
    READ = "shop.read"
    PAY = "shop.pay"


class QueryWhere(DataTransferObject):
    pass


class CommandPay(DataTransferObject):
    pass


class CommandPayIn(DataTransferObject):
    company: str


class Answer(DataTransferObject):
    tenant: str | None
    identity_tenant: str | None = None


class MyTenants(GetTenantContext):
    """The tenants of whoever calls."""


class Switch(SwitchTenant):
    """Another company chosen."""


class Shop:
    """One service: ana is a clerk in acme and a cashier — who may pay — in globex."""

    def __init__(self, **tenancy: Any) -> None:
        self.memberships = InMemoryMemberships()
        self.memberships.join("user:ana", "acme", role="clerk")
        self.memberships.join("user:ana", "globex", role="cashier")
        roles = GrantCatalog(
            [
                Role("clerk", grants={ShopPermission.READ}),
                Role("cashier", grants={ShopPermission.READ, ShopPermission.PAY}),
            ]
        )
        self.issuer = TokenIssuer(
            "https://shop.example",
            audience="shop",
            keys=SigningKeys.hmac({"k": "a token secret of thirty-two bytes!"}),
        )
        self.auth = AccessControl[ShopPermission](
            providers=[
                JwtProvider.for_token_issuer(
                    self.issuer,
                    resolvers=[GrantResolver(roles, MembershipRoles(self.memberships))],
                )
            ]
        )
        self.tenancy = Tenancy(
            memberships=self.memberships, identifiers=[ByHeader(HEADER)], **tenancy
        )
        self.bus = BoundedContext("shop", log_after_execution=False)
        self.auth.on(self.bus)
        self.tenancy.on(self.bus)
        bus, auth, choice = self.bus, self.auth, self.tenancy

        @bus.feature(QueryWhere)
        @auth.requires(ShopPermission.READ)
        class Where(Feature):
            def execute(self, dto: QueryWhere) -> Answer:
                return Answer(
                    tenant=self.tenancy.active, identity_tenant=security.identity.tenant
                )

        @bus.feature(CommandPay)
        @auth.requires(ShopPermission.PAY)
        class Pay(Feature):
            def execute(self, dto: CommandPay) -> Answer:
                return Answer(tenant=self.tenancy.active)

        @bus.feature([MyTenants, Switch])
        @choice.without_tenant(reason="a person choosing the company to work in")
        class Tenants(TenantUseCases):
            pass

    def token(self, tenant: str | None = None, **identity: Any) -> str:
        """What ana holds: a token nothing is stored of."""
        who = Identity.user("user:ana", tenant=tenant).model_copy(update=identity)
        tokens: IssuedTokens = self.issuer.issue(who)
        return tokens.access_token.get_secret_value()

    def call[R: DataTransferObject](
        self,
        token: str,
        dto: DataTransferObject,
        answer: type[R],
        context: dict[str, Any] | None = None,
        header: str | None = None,
    ) -> R:
        """A call as a wire opens it: the credentials, then the context it carried."""
        headers = {"authorization": f"Bearer {token}"} | ({HEADER: header} if header else {})
        with security.authenticated_as(
            self.bus, Credentials(transport="http", headers=headers)
        ):
            with self.bus.context(context or {}, kind=EntrypointKind.REST):
                answered = self.bus(dto, answer)
        assert answered is not None
        return answered

    def where(self, token: str, **named: Any) -> str | None:
        return self.call(token, QueryWhere(), Answer, **named).tenant

    def switch(self, token: str, tenant: str) -> ResponseTenantSwitched:
        return self.call(token, Switch(tenant=tenant), ResponseTenantSwitched)


NAMED = [{"context": {"tenant_id": "globex"}}, {"header": "globex"}]
"""The two ways a client names a tenant: the context it carries, and a header of its own."""


@pytest.fixture(params=NAMED, ids=["context", "header"])
def named(request) -> Iterator[dict[str, Any]]:
    yield request.param


# the client chooses ---------------------------------------------------------------------


def test_a_client_lists_its_tenants_and_names_one_per_call(named) -> None:
    shop = Shop()
    token = shop.token()
    listed = shop.call(token, MyTenants(), ResponseTenantContext)
    assert sorted(listed.allowed or []) == ["acme", "globex"]
    assert shop.where(token, **named) == "globex"


def test_a_tenant_that_is_not_the_callers_is_refused(named) -> None:
    shop = Shop(identity_tenant=IdentityTenant.DEFAULT)
    shop.memberships.leave("user:ana", "globex")
    with pytest.raises(TenantNotAllowed):
        shop.where(shop.token("acme"), **named)


def test_the_permissions_are_the_ones_held_in_the_tenant_named(named) -> None:
    """The incident: a role held in globex alone was resolved before the call said globex, so
    who may pay there was refused."""
    shop = Shop()
    token = shop.token()
    assert shop.call(token, CommandPay(), Answer, **named).tenant == "globex"
    with pytest.raises(PermissionDenied, match="shop.pay"):
        shop.call(token, CommandPay(), Answer, context={"tenant_id": "acme"})


def test_a_fixed_credential_refuses_another_tenant_never_ignores_it(named) -> None:
    """The incident: a token of acme with `x-tenant-id: globex` worked in acme, and said
    nothing."""
    shop = Shop()
    with pytest.raises(PermissionDenied, match="acts in tenant 'acme', the call names 'glob"):
        shop.where(shop.token("acme"), **named)
    assert shop.where(shop.token("acme"), header="acme") == "acme"
    assert shop.where(shop.token("acme")) == "acme"


def test_a_credential_starts_in_its_tenant_and_the_client_names_another(named) -> None:
    shop = Shop(identity_tenant=IdentityTenant.DEFAULT)
    token = shop.token("acme")
    assert shop.where(token) == "acme"
    assert shop.where(token, **named) == "globex"
    moved = shop.call(token, QueryWhere(), Answer, **named)
    assert moved.identity_tenant == "globex"  # who acts and where never disagree


def test_what_is_held_in_the_credentials_tenant_stays_there(named) -> None:
    """A role of acme's, written in the token, opens nothing in globex."""
    shop = Shop(identity_tenant=IdentityTenant.DEFAULT)
    shop.memberships.join("user:ana", "globex", role="clerk")
    of_acme = shop.token("acme", roles=frozenset({"cashier"}))
    with pytest.raises(PermissionDenied, match="shop.pay"):
        shop.call(of_acme, CommandPay(), Answer, **named)


def test_which_credentials_are_fixed_is_said_by_who_calls() -> None:
    """A partner's application, given access to one company, never leaves it; the product's own
    moves among the person's."""
    shop = Shop(
        identity_tenant=lambda who: (
            IdentityTenant.FIXED if who.client == "partner" else IdentityTenant.DEFAULT
        )
    )
    assert shop.where(shop.token("acme", client="web"), header="globex") == "globex"
    with pytest.raises(PermissionDenied):
        shop.where(shop.token("acme", client="partner"), header="globex")


def test_a_tenant_named_beyond_the_credentials_needs_the_memberships() -> None:
    with pytest.raises(ProgrammingError, match="memberships"):
        Tenancy(identity_tenant=IdentityTenant.DEFAULT)


# the backend remembers the choice ---------------------------------------------------------


def test_the_choice_is_stored_for_tokens_somebody_else_issues() -> None:
    """Nothing of the sessions is the service's — a Keycloak, an Entra —: the choice is."""
    shop = Shop(
        identity_tenant=IdentityTenant.DEFAULT, active_tenants=InMemoryActiveTenants()
    )
    token, other_device = shop.token("acme"), shop.token("acme")
    assert shop.switch(token, "globex").previous == "acme"
    assert shop.where(token) == "globex"
    assert shop.call(token, CommandPay(), Answer).tenant == "globex"
    assert shop.where(other_device) == "acme"


def test_what_the_call_names_comes_before_what_was_chosen() -> None:
    """Two tabs, each in its company: one names it, and the choice of the other stands."""
    shop = Shop(
        identity_tenant=IdentityTenant.DEFAULT, active_tenants=InMemoryActiveTenants()
    )
    token = shop.token("acme")
    shop.switch(token, "globex")
    assert shop.where(token, header="acme") == "acme"
    assert shop.where(token) == "globex"


def test_the_choice_of_a_person_holds_on_every_device() -> None:
    shop = Shop(
        identity_tenant=IdentityTenant.DEFAULT,
        active_tenants=InMemoryActiveTenants(by=RememberedBy.SUBJECT),
    )
    shop.switch(shop.token("acme"), "globex")
    assert shop.where(shop.token("acme")) == "globex"


def test_a_persons_choice_never_moves_a_fixed_credential() -> None:
    """Chosen in the web application, the company of a partner's token is still acme."""
    shop = Shop(
        identity_tenant=lambda who: (
            IdentityTenant.FIXED if who.client == "partner" else IdentityTenant.DEFAULT
        ),
        active_tenants=InMemoryActiveTenants(by=RememberedBy.SUBJECT),
    )
    partner = shop.token("acme", client="partner")
    shop.switch(shop.token("acme", client="web"), "globex")
    assert shop.where(partner) == "acme"
    with pytest.raises(PermissionDenied):
        shop.switch(partner, "globex")


def test_who_left_the_tenant_it_chose_is_told_and_can_choose_another() -> None:
    """Never moved in silence to another company — the next write would land there —, and never
    locked out: the switcher still answers."""
    shop = Shop(active_tenants=InMemoryActiveTenants())
    shop.memberships.join("user:ana", "initech", role="clerk")
    token = shop.token()
    shop.switch(token, "globex")
    shop.memberships.leave("user:ana", "globex")
    with pytest.raises(TenantNotAllowed):
        shop.where(token)
    assert shop.call(token, MyTenants(), ResponseTenantContext).allowed
    shop.switch(token, "acme")
    assert shop.where(token) == "acme"


def test_a_switch_with_nowhere_to_store_it_says_the_ways() -> None:
    shop = Shop()
    with pytest.raises(ProgrammingError, match="names the tenant in each call"):
        shop.switch(shop.token(), "globex")


def test_the_choice_is_stored_where_the_project_says() -> None:
    """A column of the project's own user table: two methods."""
    last_company: dict[str, str] = {}

    class LastCompany(ActiveTenants):
        def find(self, subject: str, session: str | None) -> str | None:
            return last_company.get(subject)

        def save(self, subject: str, session: str | None, tenant: str) -> None:
            last_company[subject] = tenant

    shop = Shop(active_tenants=LastCompany())
    shop.switch(shop.token(), "globex")
    assert last_company == {"user:ana": "globex"}
    assert shop.where(shop.token()) == "globex"


# the code chooses, inside the use case -----------------------------------------------------


def test_a_use_case_takes_the_tenant_from_its_own_command() -> None:
    """No decorator, no header: the company is a field of the command, judged where it is
    used."""
    shop = Shop()

    @shop.bus.feature(CommandPayIn)
    class PayIn(Feature):
        def execute(self, dto: CommandPayIn) -> Answer:
            with self.tenancy.with_tenant(dto.company, validated=True):
                return Answer(tenant=self.tenancy.active)

    token = shop.token()
    assert shop.call(token, CommandPayIn(company="globex"), Answer).tenant == "globex"
    with pytest.raises(TenantNotAllowed):
        shop.call(token, CommandPayIn(company="initech"), Answer)


def test_a_project_judges_tenant_and_permission_with_an_adapter_of_its_own() -> None:
    """Neither `Tenancy`, nor decorators, nor the context: a dependency of the project's, called
    where it is needed."""

    class Companies:
        def __init__(self, of: dict[str, set[str]]) -> None:
            self.of = of

        def require(self, subject: str, company: str) -> None:
            if company not in self.of.get(subject, set()):
                raise PermissionDenied(subject, company)

    bus = BoundedContext("own", log_after_execution=False)
    bus.add_dependency("companies", Companies({"user:ana": {"globex"}}))
    AccessControl().on(bus)

    @bus.feature(CommandPayIn)
    class PayIn(Feature):
        def execute(self, dto: CommandPayIn) -> Answer:
            self.companies.require(security.identity.subject, dto.company)
            return Answer(tenant=dto.company)

    with security.as_identity(Identity.user("user:ana")):
        assert bus(CommandPayIn(company="globex"), Answer) == Answer(tenant="globex")
        with pytest.raises(PermissionDenied):
            bus(CommandPayIn(company="acme"), Answer)


def test_a_project_without_tenancy_says_how_the_tenant_is_selected() -> None:
    """The port the guard asks, answered by the project: the permission is judged there."""

    class ByCompanyHeader:
        def select(self, command: type, identity: Identity, context: Any) -> str | None:
            arrived = security.credentials
            company = None if arrived is None else arrived.headers.get("x-company")
            context.set(ContextKey.TENANT_ID, company)
            return company

    class PaysInGlobex:
        def resolve(self, identity: Identity) -> Identity:
            may = {ShopPermission.PAY} if acting_tenant(identity) == "globex" else set()
            return identity.model_copy(update={"permissions": frozenset(may)})

    issuer = TokenIssuer(
        "https://shop.example",
        audience="shop",
        keys=SigningKeys.hmac({"k": "a token secret of thirty-two bytes!"}),
    )
    auth = AccessControl[ShopPermission](
        providers=[JwtProvider.for_token_issuer(issuer, resolvers=[PaysInGlobex()])]
    )
    bus = BoundedContext("own-selection", log_after_execution=False)
    auth.on(bus)
    select_tenants(bus, ByCompanyHeader())

    @bus.feature(CommandPay)
    @auth.requires(ShopPermission.PAY)
    class Pay(Feature):
        def execute(self, dto: CommandPay) -> Answer:
            return Answer(tenant=security.identity.tenant)

    token = issuer.issue(Identity.user("user:ana", tenant="acme")).access_token

    def pays(company: str) -> Answer | None:
        headers = {
            "authorization": f"Bearer {token.get_secret_value()}",
            "x-company": company,
        }
        with security.authenticated_as(bus, Credentials(transport="http", headers=headers)):
            with bus.context({}, kind=EntrypointKind.REST):
                return bus(CommandPay(), Answer)

    assert pays("globex") == Answer(tenant="globex")
    with pytest.raises(PermissionDenied, match="shop.pay"):
        pays("acme")


# over a wire --------------------------------------------------------------------------------


def test_over_rest_the_header_chooses_the_tenant_and_its_permissions() -> None:
    shop = Shop(
        identity_tenant=IdentityTenant.DEFAULT, active_tenants=InMemoryActiveTenants()
    )
    app = RestGateway([shop.bus], profile=Profile.RPC).app()
    path = {one.rsplit("/", 1)[-1]: one for one in app.openapi()["paths"]}
    client = TestClient(app, headers={"authorization": f"Bearer {shop.token('acme')}"})

    def post(use_case: str, body: dict | None = None, tenant: str | None = None):
        found = next(url for name, url in path.items() if use_case in name.lower())
        return client.post(found, json=body or {}, headers={HEADER: tenant} if tenant else {})

    assert post("pay").status_code == 403
    assert post("pay", tenant="globex").json()["tenant"] == "globex"
    assert post("pay", tenant="initech").status_code == 403
    assert post("switch", {"tenant": "globex"}).json()["previous"] == "acme"
    assert post("pay").json()["tenant"] == "globex"


# asked without running ------------------------------------------------------------------------


def test_asking_whether_a_call_may_run_enters_no_tenant() -> None:
    """A catalog asks `may_run` of every use case: the answer is the tenant's the call names, and
    the support let into it is recorded once, when the call runs."""
    told: list[object] = []

    class Audit:
        def publish(self, event: object) -> None:
            told.append(event)

    shop = Shop(cross_tenant=lambda: True, publisher=Audit())
    token = shop.token(permissions=frozenset({ShopPermission.READ}))
    headers = {"authorization": f"Bearer {token}"}
    with security.authenticated_as(shop.bus, Credentials(transport="http", headers=headers)):
        with shop.bus.context({"tenant_id": "globex"}, kind=EntrypointKind.REST):
            assert shop.auth.may_run(shop.bus, CommandPay)
        with shop.bus.context({"tenant_id": "acme"}, kind=EntrypointKind.REST):
            assert not shop.auth.may_run(shop.bus, CommandPay)
            assert shop.auth.may_run(shop.bus, QueryWhere)
        with shop.bus.context({"tenant_id": "initech"}, kind=EntrypointKind.REST):
            assert not shop.auth.may_run(shop.bus, CommandPay)
            assert told == []
            with pytest.raises(PermissionDenied):
                shop.bus(CommandPay(), Answer)
            assert told == []
    shop.memberships.join("user:eve", "acme", role="clerk")
    with shop.bus.context(
        {"user_id": "user:eve", "tenant_id": "initech"}, kind=EntrypointKind.REST
    ):
        with security.as_identity(
            Identity.user("user:eve", permissions={ShopPermission.READ})
        ):
            assert shop.bus(QueryWhere(), Answer)
    assert len(told) == 1
