# How callers stay signed in, and in which company they work

A manager is dismissed at ten in the morning. When does their phone stop approving payments? And an accountant
of two companies opens an invoice: of which one? Every service answers both questions, on purpose or by
accident, and the answers do not depend on each other:

1. **How long is a token good once somebody wants it to stop?** From *until its time* to *not one more call*.
2. **In which company does a call work, and who says so?** The client, the service, the token or the code.

This page is to choose. Each row is complete on its own: start at the top of each table, and go down only when
the case asks for it. Every step adds something to store, or somebody to ask.

## How soon a token stops working

| Your case | Use | Stored | Cost per call |
|---|---|---|---|
| Expiring is enough: a short token, nothing to invalidate | `TokenIssuer(...)` alone, or [`JwtProvider`](authentication.md#jwts-the-issuers-a-service-trusts) for a provider's | nothing | a signature |
| Sign out one device, or everywhere, at once | `revocations=` on the issuer and the provider | one entry per sign-out, until the token would have expired | one read |
| Stay signed in for weeks, with a short access token | `refresh_tokens=` — rotated; [a token used again](accounts.md#a-refresh-token-used-again) gets what the project says | about 1.5 KB per open session, however often it refreshes | none: only a refresh reads it |
| The server changes what a session holds — its tenant, its plan | `session_attributes=` | a small record per session | one read |
| The identity provider tells you who signed out | [back-channel logout](authentication.md#when-the-identity-provider-signs-a-session-out--back-channel-logout) | one entry per sign-out | one read |
| Ask the identity provider every few minutes | `IntrospectionProvider(skip_jwts=False, cache_for=timedelta(minutes=5))` in place of `JwtProvider` | the last answer, in the cache | a request every five minutes per token |
| Ask it at each call | the same, `cache_for=timedelta(0)` | nothing | a request |
| Your own: a table, an API, a device | an [`AuthProvider`](README.md#a-provider-the-one-contract): one method | what you decide | what you decide |

When the provider does not respond, nobody is let in: 503. `stale_if_error=timedelta(minutes=10)`
lets its last answer count that much longer, never past the token's own expiry. That is the trade
to decide: an outage of the provider stops the service, or a person it just blocked works ten
minutes more.

```python
import time
from datetime import timedelta

from sincpro_framework.plugins.auth import Credentials, Identity, Unauthenticated
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.accounts import TokenIssuer
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.client.adapters.client_authentication import (
    ClientSecretBasic,
)
from sincpro_framework.plugins.auth.server.adapters.introspection import IntrospectionProvider
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.test_environment.unit import ScriptedHttp

keys = SigningKeys.hmac({"2026-12": "a token secret of thirty-two bytes!"})
ana = Identity.user("user:ana", tenant="acme")


def arrives(token: str, **headers: str) -> Credentials:
    sent = {name.replace("_", "-"): value for name, value in headers.items()}
    return Credentials(transport="http", headers={"authorization": f"Bearer {token}", **sent})


# 1. a token and nothing else: good until it expires
stateless = TokenIssuer("https://shop.example", audience="shop", keys=keys)
token = stateless.issue(ana).access_token.get_secret_value()
assert JwtProvider.for_token_issuer(stateless).authenticate(arrives(token)).subject == "user:ana"

# 2. the same, and it can be taken back
revocable = TokenIssuer(
    "https://shop.example", audience="shop", keys=keys,
    revocations=InMemoryRevocations(),               # KeyValueRevocations(): every replica
    refresh_tokens=InMemoryRefreshTokens(),          # KeyValueRefreshTokens()
)
signed_in = revocable.issue(ana)
token = signed_in.access_token.get_secret_value()
revocable.revoke_session(signed_in.session, "user:ana")
try:
    JwtProvider.for_token_issuer(revocable).authenticate(arrives(token))
except Unauthenticated as refused:
    assert refused.reason == "session revoked"

# 3. the identity provider is asked, at each call or every so often
INTROSPECT = "https://idp.example/introspect"
idp = ScriptedHttp({f"POST {INTROSPECT}": {"active": True, "sub": "ana", "exp": time.time() + 900}})
asked = IntrospectionProvider(
    ClientSecretBasic("shop", "the client secret"),
    endpoint=INTROSPECT,                             # or issuer=… to discover it
    skip_jwts=False,                                 # JWTs too, not only opaque tokens
    cache_for=timedelta(0),                          # timedelta(minutes=5): every so often
    http=idp,
)
for _ in range(2):
    assert asked.authenticate(arrives(token)).subject == "user:ana"
assert idp.count(INTROSPECT) == 2
```

## Which tenant a call works in

One order, whoever chooses. The first that says something decides:

| | Who chooses | How |
|---|---|---|
| 1 | the code | `with self.tenancy.with_tenant(t):` |
| 2 | the client, in this call | `tenant_id` in its context, or an identifier: `ByHeader("x-tenant-id")`, `BySubdomain(...)` |
| 3 | the person, before | what the backend stored: `active_tenants=` or the issuer's session |
| 4 | the credential | the tenant in the token |

What a caller names, now or before, is judged by its memberships every time: a choice is never a
right. The tenant is settled **before** anything is authorized, so the roles and permissions are
the ones held in that tenant.

| Your case | Use |
|---|---|
| The token says the company and that is all | `Tenancy(memberships=...)`: another one named is refused |
| The client lists its companies and names one per call — a selector, a company per browser tab | the same, with tokens of no tenant; or `identity_tenant=IdentityTenant.DEFAULT` when they carry one |
| The client cannot say it: an MCP connector, a third-party application | the backend stores it: `self.tenancy.switch_session(t)`, or the built-in `SwitchTenant` |
| … and the sessions are yours | `Tenancy(sessions=issuer)`, the `TokenIssuer` with `session_attributes=` |
| … and Keycloak, Entra or Auth0 issue them | `Tenancy(active_tenants=KeyValueActiveTenants())` |
| … on every device of the person | `KeyValueActiveTenants(by=RememberedBy.SUBJECT)` |
| … in a column of your user table | an `ActiveTenants` of your own: `find` and `save` |
| The company is a field of the command | `with self.tenancy.with_tenant(dto.company, validated=True):` |
| Nothing stored, and the token must say it | a new token: `issuer.issue(identity.in_tenant("globex"))`, once you checked the membership |
| You have a tenancy of your own | nothing of this, an adapter injected as a dependency; or `select_tenants(billing, yours)` so the guard judges permissions in the tenant you answer |

```python
from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.plugins.auth import AccessControl, PermissionDenied, security
from sincpro_framework.context import EntrypointKind
from sincpro_framework.plugins.tenancy import (
    ActiveTenants,
    GetTenantContext,
    IdentityTenant,
    SwitchTenant,
    Tenancy,
    TenantNotAllowed,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.active_tenants import InMemoryActiveTenants
from sincpro_framework.plugins.tenancy.adapters.identification import ByHeader
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryMemberships


class QueryWhere(DataTransferObject):
    pass


class CommandPayIn(DataTransferObject):
    company: str


class Answer(DataTransferObject):
    tenant: str | None


def shop(**options) -> BoundedContext:
    """The same service, wired each way the table says."""
    bounded_context = BoundedContext("shop", log_after_execution=False)
    AccessControl(providers=[JwtProvider.for_token_issuer(stateless)]).on(bounded_context)
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"user:ana": ["acme", "globex"]}),
        identifiers=[ByHeader("x-tenant-id")],
        **options,
    )
    tenancy.on(bounded_context)

    @bounded_context.feature(QueryWhere)
    class Where(Feature):
        def execute(self, dto: QueryWhere) -> Answer:
            return Answer(tenant=self.tenancy.active)

    @bounded_context.feature(CommandPayIn)
    class PayIn(Feature):
        def execute(self, dto: CommandPayIn) -> Answer:
            with self.tenancy.with_tenant(dto.company, validated=True):     # no decorator
                return Answer(tenant=self.tenancy.active)

    @bounded_context.feature([GetTenantContext, SwitchTenant])
    @tenancy.without_tenant(reason="a person choosing the company to work in")
    class MyTenants(TenantUseCases):
        pass

    return bounded_context


def call(bounded_context: BoundedContext, dto: DataTransferObject, credentials: Credentials):
    """What every gateway does; a service writes none of it."""
    with security.authenticated_as(bounded_context, credentials), bounded_context.context({}, kind=EntrypointKind.REST):
        return bounded_context(dto)


of_acme = stateless.issue(ana).access_token.get_secret_value()

# the token decides, and another company is refused: never ignored
strict = shop()
assert call(strict, QueryWhere(), arrives(of_acme)).tenant == "acme"
try:
    call(strict, QueryWhere(), arrives(of_acme, x_tenant_id="globex"))
except PermissionDenied as refused:
    assert refused.reason == "acts in tenant 'acme', the call names 'globex'"

# the client decides, among the companies of the person
selector = shop(identity_tenant=IdentityTenant.DEFAULT)
assert call(selector, QueryWhere(), arrives(of_acme)).tenant == "acme"
assert call(selector, QueryWhere(), arrives(of_acme, x_tenant_id="globex")).tenant == "globex"
try:
    call(selector, QueryWhere(), arrives(of_acme, x_tenant_id="initech"))
except TenantNotAllowed:
    pass

# the backend stores the choice, whoever issued the token
switcher = shop(
    identity_tenant=IdentityTenant.DEFAULT,
    active_tenants=InMemoryActiveTenants(),          # KeyValueActiveTenants(): every replica
)
assert call(switcher, SwitchTenant(tenant="globex"), arrives(of_acme)).previous == "acme"
assert call(switcher, QueryWhere(), arrives(of_acme)).tenant == "globex"
assert call(switcher, QueryWhere(), arrives(of_acme, x_tenant_id="acme")).tenant == "acme"


# the same, in a table of the project's
class LastCompany(ActiveTenants):
    def __init__(self) -> None:
        self.users: dict[str, str] = {}

    def find(self, subject: str, session: str | None) -> str | None:
        return self.users.get(subject)

    def save(self, subject: str, session: str | None, tenant: str) -> None:
        self.users[subject] = tenant


# the code decides, inside the use case
assert call(selector, CommandPayIn(company="globex"), arrives(of_acme)).tenant == "globex"
```

### A credential that must not move

`IdentityTenant.FIXED`, the default, is what an organization-scoped token means: it holds in one
tenant, and neither a header nor a choice the person made elsewhere takes it to another. Products
that move people between companies with one sign-in declare `DEFAULT`. A service that has both
kinds of callers says it by who calls:

```python
tenancy = Tenancy(
    memberships=InMemoryMemberships({"user:ana": ["acme", "globex"]}),
    identity_tenant=lambda who: (
        IdentityTenant.FIXED if who.client == "partner-app" else IdentityTenant.DEFAULT
    ),
)
```

### A choice that is no longer valid

Someone taken out of the company they had chosen is refused with `TenantNotAllowed`. They are not
moved to another company in silence: their next write would land there. `GetTenantContext` and
`SwitchTenant`, declared `without_tenant`, still answer, so they choose again.

## Without decorators, without the context

The decorators and the context are the default, not a condition. Inside a use case everything is
a call: `self.auth.check(P.PAY)`, `self.tenancy.allows("globex")`,
`self.tenancy.with_tenant(...)`. And a project that has its own rules injects them:

```python
class Companies:
    """The project's own: asks its database, its ERP, whoever knows."""

    def require(self, subject: str, company: str) -> None:
        if (subject, company) != ("user:ana", "globex"):
            raise PermissionDenied(subject, company)


own = BoundedContext("own-rules", log_after_execution=False)
own.add_dependency("companies", Companies())
AccessControl().on(own)                              # only who is calling


@own.feature(CommandPayIn)
class PayIn(Feature):
    companies: Companies

    def execute(self, dto: CommandPayIn) -> Answer:
        self.companies.require(security.identity.subject, dto.company)
        return Answer(tenant=dto.company)


with security.as_identity(ana):
    assert own(CommandPayIn(company="globex")).tenant == "globex"
```

Only a permission checked **before** the use case runs needs the tenant from outside it. Such a
project answers one port, and its resolvers read the tenant with `acting_tenant(identity)`:

```python
from sincpro_framework.plugins.auth import select_tenants


class ByCompanyHeader:
    def select(self, command, identity, context) -> str | None:
        return security.credentials.headers.get("x-company")      # judged by the project


select_tenants(own, ByCompanyHeader())
```

## What the project decides

Every row is an option of the project, never a rule of the framework. The middle column is what
happens when nothing is said.

| Decision | When nothing is said | The other way |
|---|---|---|
| A use case that declares nothing | anybody may call it | `@auth.requires(...)`, `@auth.authenticated`, or a default for the whole bus |
| A refresh token used again — two clients share it, or it was stolen | the session goes on for whoever has it | `TokenIssuer(when_reused=WhenReused.REFUSE)` refuses that call; `WhenReused.REVOKE_SESSION` ends the session. Per client or tenant: override `when_reused_for` |
| How long a session lives | 14 days without use, 30 in all | `idle_ttl=`, `session_ttl=` (`None`: while it is used), or `lifetime_for` per client or tenant |
| A token bound to a key or a certificate, with nothing here to verify it | let in, as any bearer token | `dpop=DpopProofs(...)` verifies it; `when_unproven=WhenUnproven.REFUSE` refuses it |
| Which service a token was issued for | it must name `audience` | `audience=None` accepts a token issued for any |
| Plain `http` to an identity provider | allowed, with a warning per host | `http=UrllibHttp(allow_insecure=False)` |
| A discovery document that names another issuer | refused | `OidcDiscovery(verify_issuer=False)` — Entra's `common`, or an address inside the network |
| A one-time code used twice while it lasts | refused | `Totp(single_use=False)`, which needs no store |
| The revocation store is down | refused with 503 | `KeyValueRevocations(on_unavailable=WhenUnavailable.ADMIT)` |
| Who administers roles | each in their own tenant, never themselves | `administration=UnrestrictedAdministration()`, or a policy of the project's |

For a browser application, whose tokens a script on the page could read, choose
`WhenReused.REVOKE_SESSION`: a stolen refresh token stops both holders the first time it is used
twice. For connectors, workers or devices that share one credential, leave it as it is: each goes
on without knowing of the others.

## Why these rules

- **The company in a token binds it.** Auth0 issues an access token for one organization and has the
  API validate it ([working with tokens and organizations](https://auth0.com/docs/manage-users/organizations/using-tokens)).
  That is `FIXED`.
- **A person switches without signing in again.** WorkOS keeps one active organization per session
  and changes it when the session is refreshed, with no new sign-in
  ([organization switching](https://workos.com/changelog/organization-switching-apis)); Clerk lets
  each browser tab work in its own
  ([organizations](https://clerk.com/docs/guides/organizations/overview)). Those are the stored
  choice, and the choice named per call that comes before it.
- **What a refresh token used again gets is a decision.** [RFC 9700 §4.14.2](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14.2)
  recommends detecting it for public clients, because the server cannot tell the thief from the
  person. The same signal comes from two clients sharing one credential, or from a client that
  lost the answer. Keycloak ships it as a switch, off when nothing is said
  ([session and token timeouts](https://www.keycloak.org/docs/latest/server_admin/#_timeouts)).
  The token carries its session and a secret of its family, so one rotated long ago is recognized
  without a record per refresh. Knowing a session id proves nothing: it is in every access token.
- **Only the issuer knows whether an opaque or revoked token is still good**
  ([RFC 7662](https://www.rfc-editor.org/rfc/rfc7662.html)), and its §4 says what caching the
  answer trades: fewer requests for a window in which a revoked token still works. `cache_for` is
  that window.

[Tenant choice tests](../../../tests/plugins/tenancy/test_tenant_choice.py) ·
[Token freshness tests](../../../tests/plugins/auth/test_token_freshness.py) ·
[Open sessions tests](../../../tests/plugins/auth/test_open_sessions.py) ·
[Refresh token storage tests](../../../tests/plugins/auth/test_refresh_token_storage.py)
