"""A bearer JWT verified against the issuers a service trusts: routed by its issuer, checked
against that issuer's keys, algorithms and audience — never the token's say — mapped the way
Keycloak, Entra and Google write their claims, refused when revoked, resolved further, and
refused the same way on the wires."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.plugins.auth import (
    AccessControl,
    AuthProvider,
    ClaimMapping,
    Credentials,
    IdentityKind,
    IdentityMiddleware,
    Permission,
    TrustedIssuer,
    security,
)
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.common.adapters.shared_secrets import SharedSecrets
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.grants import RolePermissions
from sincpro_framework.plugins.auth.server import ProtectedResource
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.test_environment.unit import AuthProviderContract

KEYCLOAK = "https://auth.acme.bo/realms/acme"
SECRET = "a shared secret of thirty-two by!"
OTHER_SECRET = "another shared secret, 32 bytes!"
NOW = time.time()
"""Taken when the tests are collected: a token meant to be valid lasts an hour, and one not yet
valid is a day ahead, so they still are when a long suite reaches them."""


def mint(
    claims: dict[str, Any],
    secret: str = SECRET,
    kid: str | None = "2026-09",
    alg: str = "HS256",
    header: dict[str, Any] | None = None,
) -> str:
    head = {"alg": alg, "typ": "JWT", **({"kid": kid} if kid else {}), **(header or {})}
    signing = jws.HmacKey.from_secret(
        kid, secret, alg if alg in jws.HMAC_DIGESTS else "HS256"
    ).sign
    return jws.encode(head, claims, signing)


def claims(**changed: Any) -> dict[str, Any]:
    return {
        "iss": KEYCLOAK,
        "aud": ["billing-api", "account"],
        "sub": "4c1d",
        "exp": NOW + 3600,
        "iat": NOW,
        "auth_time": NOW - 60,
        "jti": "jti-1",
        "sid": "sid-1",
        "azp": "billing-web",
        "typ": "Bearer",
        "acr": "1",
        "amr": ["pwd", "otp"],
        "scope": "openid billing:read",
        "realm_access": {"roles": ["app:billing", "offline_access"]},
        "resource_access": {"billing-api": {"roles": ["accountant"]}},
        **changed,
    }


def issuer(**options: Any) -> TrustedIssuer:
    return TrustedIssuer(
        KEYCLOAK,
        audience="billing-api",
        keys=SharedSecrets({"2026-09": SECRET}),
        mapping=ClaimMapping.keycloak(client="billing-api"),
        **options,
    )


def bearer(token: str) -> Credentials:
    return Credentials(transport="http", headers={"authorization": f"Bearer {token}"})


def test_a_keycloak_token_is_read_as_the_person_it_names() -> None:
    identity = JwtProvider(issuer()).authenticate(bearer(mint(claims())))
    assert identity is not None
    assert (identity.subject, identity.kind, identity.provider) == (
        "user:4c1d",
        IdentityKind.USER,
        "jwt",
    )
    assert identity.roles == {"app:billing", "offline_access", "accountant"}
    assert identity.scopes == {"openid", "billing:read"}
    assert (identity.client, identity.session, identity.token_id) == (
        "billing-web",
        "sid-1",
        "jti-1",
    )
    assert identity.assurance.level == "1" and identity.assurance.methods == {"pwd", "otp"}
    assert identity.expires_at == datetime.fromtimestamp(NOW + 3600, UTC)
    assert identity.claims["realm_access"] == {"roles": ["app:billing", "offline_access"]}


def test_a_keycloak_service_account_is_a_service() -> None:
    token = mint(claims(sub="svc-7", preferred_username="service-account-reports"))
    identity = JwtProvider(issuer()).authenticate(bearer(token))
    assert identity is not None and identity.kind == IdentityKind.SERVICE
    assert identity.subject == "service:svc-7"


def test_entra_names_the_person_by_object_id_and_the_tenant_by_its_id() -> None:
    entra = TrustedIssuer(
        "https://login.microsoftonline.com/t-1/v2.0",
        audience="api://billing",
        keys=SharedSecrets({"k": SECRET}),
        mapping=ClaimMapping.entra(),
    )
    token = mint(
        {
            "iss": "https://login.microsoftonline.com/t-1/v2.0",
            "aud": "api://billing",
            "sub": "pairwise",
            "oid": "obj-9",
            "tid": "t-1",
            "exp": NOW + 3600,
            "scp": "Invoices.Read",
            "roles": ["Billing.Admin"],
            "idtyp": "app",
        },
        kid="k",
    )
    identity = JwtProvider(entra).authenticate(bearer(token))
    assert identity is not None
    assert (identity.subject, identity.tenant, identity.kind) == (
        "service:obj-9",
        "t-1",
        IdentityKind.SERVICE,
    )
    assert identity.roles == {"Billing.Admin"} and identity.scopes == {"Invoices.Read"}


@pytest.mark.parametrize(
    ("token", "reason"),
    [
        pytest.param(
            mint(claims())[:-3] + "AAA", "signature does not match", id="signature altered"
        ),
        pytest.param(
            mint(claims(), alg="none", kid="2026-09").rsplit(".", 1)[0] + ".",
            "none",
            id="unsigned",
        ),
        pytest.param(mint(claims(), alg="HS512"), "HS512", id="algorithm not of the key"),
        pytest.param(mint(claims(), kid="rotated-out"), "unknown key", id="unknown key"),
        pytest.param(
            mint(claims(), secret=OTHER_SECRET),
            "signature does not match",
            id="signed by another",
        ),
        pytest.param(
            mint(claims(aud="another-api")), "another audience", id="another audience"
        ),
        pytest.param(mint(claims(exp=NOW - 61)), "expired", id="expired"),
        pytest.param(mint(claims(nbf=NOW + 86400)), "not valid yet", id="not valid yet"),
        pytest.param(
            mint(claims(iat=NOW + 86400)), "issued in the future", id="issued in the future"
        ),
        pytest.param(mint(claims(typ="ID")), "not an access token", id="identity token"),
        pytest.param(mint(claims(typ="Refresh")), "not an access token", id="refresh token"),
        pytest.param(
            mint(claims(), header={"crit": ["exp"]}), "critical header", id="critical header"
        ),
        pytest.param(mint(claims(sub=None)), "lacks sub", id="nobody named"),
    ],
)
def test_a_trusted_issuers_token_that_fails_is_refused_saying_why(
    token: str, reason: str
) -> None:
    with pytest.raises(exceptions.Unauthenticated, match=reason):
        JwtProvider(issuer()).authenticate(bearer(token))


def test_a_key_named_in_the_token_is_never_used() -> None:
    token = mint(
        claims(),
        secret=OTHER_SECRET,
        header={"jwk": {"kty": "oct", "k": "x"}, "jku": "https://evil"},
    )
    with pytest.raises(exceptions.Unauthenticated, match="signature does not match"):
        JwtProvider(issuer()).authenticate(bearer(token))


def test_what_is_not_its_kind_is_left_to_the_next_provider() -> None:
    provider = JwtProvider(issuer())
    assert provider.authenticate(Credentials(transport="http")) is None
    assert provider.authenticate(bearer("rt_an-opaque-token")) is None
    assert provider.authenticate(bearer(mint(claims(iss="https://elsewhere")))) is None


def test_each_issuer_is_checked_against_its_own_keys() -> None:
    own = TrustedIssuer(
        "billing", audience="billing", keys=SharedSecrets({"own": OTHER_SECRET})
    )
    provider = JwtProvider([issuer(), own])
    mine = mint(
        {"iss": "billing", "aud": "billing", "sub": "7", "exp": NOW + 3600},
        secret=OTHER_SECRET,
        kid="own",
    )
    assert provider.authenticate(bearer(mine)) is not None
    assert provider.authenticate(bearer(mint(claims()))) is not None
    forged = mint(
        {"iss": "billing", "aud": "billing", "sub": "7", "exp": NOW + 3600}, kid="2026-09"
    )
    with pytest.raises(exceptions.Unauthenticated):
        provider.authenticate(bearer(forged))


def test_an_issuer_that_cannot_be_trusted_is_a_programming_error() -> None:
    with pytest.raises(exceptions.ProgrammingError, match="no audience"):
        TrustedIssuer(KEYCLOAK, audience=[], keys=SharedSecrets({"k": SECRET}))
    with pytest.raises(exceptions.ProgrammingError):
        TrustedIssuer(
            KEYCLOAK,
            audience="a",
            keys=SharedSecrets({"k": SECRET}),
            algorithms=frozenset({"RS256"}),
        )
    with pytest.raises(exceptions.ProgrammingError):
        TrustedIssuer(
            KEYCLOAK,
            audience="a",
            keys=SharedSecrets({"k": SECRET}),
            algorithms=frozenset({"none"}),
        )
    with pytest.raises(exceptions.ProgrammingError, match="twice"):
        JwtProvider([issuer(), issuer()])


@pytest.mark.parametrize("audience", ["another-api", ["a", "b"], None])
def test_a_service_that_names_no_audience_accepts_a_token_issued_for_any(audience) -> None:
    anywhere = JwtProvider(
        TrustedIssuer(KEYCLOAK, audience=None, keys=SharedSecrets({"2026-09": SECRET}))
    )
    asked = bearer(mint(claims(aud=audience)))
    assert anywhere.authenticate(asked) is not None
    with pytest.raises(exceptions.Unauthenticated, match="another audience"):
        JwtProvider(issuer()).authenticate(asked)


def test_only_the_clients_allowed_are_accepted() -> None:
    provider = JwtProvider(issuer(authorized_parties=frozenset({"billing-web"})))
    assert provider.authenticate(bearer(mint(claims()))) is not None
    with pytest.raises(exceptions.Unauthenticated, match="client not accepted"):
        provider.authenticate(bearer(mint(claims(azp="someone-else"))))


def test_a_revoked_session_or_a_subject_signed_out_is_refused() -> None:
    revocations = InMemoryRevocations()
    provider = JwtProvider(issuer(), revocations=revocations)
    revocations.revoke_session("sid-1", datetime.now(UTC) + timedelta(hours=1))
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        provider.authenticate(bearer(mint(claims())))
    assert provider.authenticate(bearer(mint(claims(sid="sid-2")))) is not None
    revocations.revoke_subject("user:4c1d", datetime.now(UTC) + timedelta(hours=1))
    with pytest.raises(exceptions.Unauthenticated, match="signed out"):
        provider.authenticate(bearer(mint(claims(sid="sid-2", iat=NOW - 5))))


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"


def test_the_identity_goes_through_its_resolvers() -> None:
    provider = JwtProvider(
        issuer(), resolvers=[RolePermissions({"accountant": {BillingPermission.ISSUE}})]
    )
    identity = provider.authenticate(bearer(mint(claims())))
    assert identity is not None and identity.permissions == {BillingPermission.ISSUE}


def test_a_refusal_says_where_to_get_a_token() -> None:
    resource = ProtectedResource(
        "https://billing.acme.bo/mcp", authorization_servers=[KEYCLOAK]
    )
    provider = JwtProvider(issuer(), resource=resource, realm="billing")
    said = provider.challenge_for(exceptions.Unauthenticated('token "expired"'))
    assert said == (
        'Bearer realm="billing", error="invalid_token", error_description="token \'expired\'", '
        'resource_metadata="https://billing.acme.bo/.well-known/oauth-protected-resource/mcp"'
    )
    assert provider.challenge() == (
        'Bearer realm="billing", '
        'resource_metadata="https://billing.acme.bo/.well-known/oauth-protected-resource/mcp"'
    )
    assert resource.metadata() == {
        "resource": "https://billing.acme.bo/mcp",
        "authorization_servers": [KEYCLOAK],
        "bearer_methods_supported": ["header"],
    }


class TestJwtProviderContract(AuthProviderContract):
    def make_provider(self) -> AuthProvider:
        return JwtProvider(
            issuer(), resolvers=[RolePermissions({"accountant": {BillingPermission.ISSUE}})]
        )

    def accepted(self) -> Credentials:
        return bearer(mint(claims()))

    def foreign(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": "sk_1"})

    def rejected(self) -> Credentials:
        return bearer(mint(claims(exp=NOW - 120)))

    def granted_permission(self) -> str | None:
        return BillingPermission.ISSUE


class CommandIssue(DataTransferObject):
    total: int = 1


class Issued(DataTransferObject):
    by: str


def test_a_project_app_answers_an_expired_token_401_saying_why() -> None:
    auth = AccessControl[BillingPermission](
        providers=[
            JwtProvider(
                issuer(),
                resolvers=[RolePermissions({"accountant": {BillingPermission.ISSUE}})],
            )
        ]
    )
    billing = BoundedContext("jwt-billing", log_after_execution=False)

    @billing.feature(CommandIssue)
    @auth.requires(BillingPermission.ISSUE)
    class Issue(Feature):
        def execute(self, dto: CommandIssue) -> Issued:
            return Issued(by=security.identity.subject)

    auth.on(billing)

    async def issue(request: Request) -> JSONResponse:
        answer = await asyncio.to_thread(billing, CommandIssue(), Issued)
        assert answer is not None
        return JSONResponse({"by": answer.by})

    app = Starlette(routes=[Route("/invoices", issue, methods=["POST"])])
    app.add_middleware(IdentityMiddleware, access=auth)
    client = TestClient(app)
    ok = client.post("/invoices", headers={"authorization": f"Bearer {mint(claims())}"})
    assert ok.json() == {"by": "user:4c1d"}
    expired = client.post(
        "/invoices", headers={"authorization": f"Bearer {mint(claims(exp=NOW - 120))}"}
    )
    assert expired.status_code == 401
    assert 'error="invalid_token"' in expired.headers["www-authenticate"]
    assert expired.json()["error"]["reason"] == "token expired"


def test_a_token_naming_no_subject_is_refused_never_a_shared_one() -> None:
    entra = JwtProvider(
        TrustedIssuer(
            KEYCLOAK,
            audience="billing-api",
            keys=SharedSecrets({"2026-09": SECRET}),
            mapping=ClaimMapping.entra(),
        )
    )
    with pytest.raises(exceptions.Unauthenticated, match=r"names no subject \(oid\)"):
        entra.authenticate(bearer(mint(claims())))  # a `sub`, but no `oid`
    with pytest.raises(exceptions.Unauthenticated, match="names no subject"):
        JwtProvider(issuer()).authenticate(bearer(mint(claims(sub=""))))


def test_a_challenge_is_printable_ascii_whatever_the_reason_says() -> None:
    """RFC 6750 §3: `error_description` is `%x20-21 / %x23-5B / %x5D-7E` — accents dropped,
    a quote turned, a control character left out."""
    provider = JwtProvider(issuer(), realm="Facturación")
    said = provider.challenge_for(
        exceptions.Unauthenticated('sesión "vencida"\r\nX-Injected: ñandú ✓')
    )
    assert said == (
        'Bearer realm="Facturacion", error="invalid_token", '
        "error_description=\"sesion 'vencida'X-Injected: nandu \""
    )
    assert said is not None and said.isascii() and said.isprintable()


def test_every_challenge_reaches_the_header_in_ascii_whoever_wrote_it() -> None:
    from sincpro_framework.plugins.auth.access_control.services.authentication import (
        build_challenges,
    )

    class Spanish(JwtProvider):
        def challenge_for(self, refusal: Any) -> str | None:
            return 'Basic realm="Facturación"'

    assert build_challenges([Spanish(issuer())], None) == ['Basic realm="Facturacion"']
