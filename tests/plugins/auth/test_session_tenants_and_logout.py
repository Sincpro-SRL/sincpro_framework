"""What #348 asked of sessions and tenants, and of an identity provider signing a session out:

- a session moves to another tenant of its subject without signing in again — `refresh(token,
  tenant=...)`, or `tenant` on the token endpoint's form —, refused, the token left unused, for
  a tenant its subject is no member of; the roles of its sign-in stay behind; `TenantSwitched`
  told; a server that moves no session answers `invalid_request`;
- a subject taken out of one tenant is signed out of that tenant's live sessions only;
- every session event says the tenant it worked in;
- a credential refused at the door is told (`CredentialRefused`);
- an OIDC back-channel logout token revokes the session it names, and is refused unless it is
  one: signed by a trusted issuer, addressed to the client it names, naming the logout event and
  a session or subject, no nonce — and never taken for an access token, whatever the mapping.
"""

import base64
import hashlib
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from sincpro_framework.plugins.auth import (
    AccessControl,
    CredentialRefused,
    Credentials,
    Identity,
    TrustedIssuer,
)
from sincpro_framework.plugins.auth.accounts import (
    IssuedTokens,
    RefreshTokenReused,
    SignedOut,
    TenantSwitched,
    TokenIssuer,
    WhenReused,
)
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.common.adapters.shared_secrets import SharedSecrets
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.claim_mapping import ClaimMapping
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.server import AuthorizationRequest, AuthorizationServer
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import (
    BACK_CHANNEL_LOGOUT,
    JwtProvider,
)
from sincpro_framework.plugins.auth.server.adapters.oauth_clients import InMemoryOAuthClients

SECRET = "a token secret of thirty-two bytes!"
ANA = Identity.user("user:ana", tenant="acme")


class Recorder:
    """A publisher that keeps what it was handed."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    def publish(self, event: Any, /) -> None:
        self.events.append(event)

    def of(self, kind: type) -> list[Any]:
        return [one for one in self.events if isinstance(one, kind)]


class Members:
    """The tenants each subject belongs to."""

    def __init__(self, held: dict[str, list[str]]) -> None:
        self.held = held

    def tenants_of(self, subject: str) -> dict[str, None]:
        return dict.fromkeys(self.held.get(subject, []))


def issuer(publisher: Recorder | None = None, **options: Any) -> TokenIssuer:
    return TokenIssuer(
        "https://erp.sincpro.bo",
        audience="erp",
        keys=SigningKeys.hmac({"2026-11": SECRET}),
        refresh_tokens=InMemoryRefreshTokens(),
        revocations=InMemoryRevocations(),
        publisher=publisher,
        **options,
    )


def claims_of(tokens: IssuedTokens) -> dict[str, Any]:
    return dict(jws.parse(tokens.access_token.get_secret_value()).claims)


def refresh_of(tokens: IssuedTokens) -> str:
    assert tokens.refresh_token is not None
    return tokens.refresh_token.get_secret_value()


# --- switching tenant -----------------------------------------------------------------------


def test_a_session_moves_to_another_tenant_of_its_subject_and_stays_there():
    told = Recorder()
    tokens = issuer(told, memberships=Members({"user:ana": ["acme", "globex"]}))
    signed_in = tokens.issue(ANA)

    switched = tokens.refresh(refresh_of(signed_in), tenant="globex")
    later = tokens.refresh(refresh_of(switched))

    assert claims_of(signed_in)["tenant"] == "acme"
    assert claims_of(switched)["tenant"] == claims_of(later)["tenant"] == "globex"
    assert switched.session == later.session == signed_in.session
    [event] = told.of(TenantSwitched)
    assert (event.entity_id, event.previous, event.tenant) == ("user:ana", "acme", "globex")
    assert event.session == signed_in.session


def test_a_tenant_the_subject_is_no_member_of_is_refused_and_the_token_left_unused():
    tokens = issuer(memberships=Members({"user:ana": ["acme"]}))
    signed_in = tokens.issue(ANA)

    with pytest.raises(exceptions.PermissionDenied, match="no member of globex"):
        tokens.refresh(refresh_of(signed_in), tenant="globex")

    assert claims_of(tokens.refresh(refresh_of(signed_in)))["tenant"] == "acme"


def test_the_roles_of_the_sign_in_stay_in_the_tenant_it_signed_in_to():
    tokens = issuer(memberships=Members({"user:ana": ["acme", "globex"]}))
    signed_in = tokens.issue(Identity.user("user:ana", tenant="acme", roles={"admin"}))

    switched = tokens.refresh(refresh_of(signed_in), tenant="globex")
    back = tokens.refresh(refresh_of(switched), tenant="acme")

    assert claims_of(signed_in)["roles"] == ["admin"]
    assert "roles" not in claims_of(switched) and "roles" not in claims_of(back)


def test_naming_the_session_s_own_tenant_switches_nothing_and_switching_needs_memberships():
    told = Recorder()
    tokens = issuer(told)
    signed_in = tokens.issue(ANA)

    assert claims_of(tokens.refresh(refresh_of(signed_in), tenant="acme"))["tenant"] == "acme"
    assert told.of(TenantSwitched) == []
    with pytest.raises(exceptions.ProgrammingError, match="memberships="):
        tokens.refresh(refresh_of(tokens.issue(ANA)), tenant="globex")


def test_the_token_endpoint_switches_with_a_tenant_on_its_form():
    oauth = AuthorizationServer(
        "https://erp.sincpro.bo",
        token_issuer=issuer(memberships=Members({"user:ana": ["acme", "globex"]})),
        client_registry=InMemoryOAuthClients(),
    )
    client = oauth.register(["https://app.sincpro.bo/callback"]).client
    verifier = "a-verifier-of-forty-three-characters-or-more-0123"
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    pending = oauth.authorize(
        AuthorizationRequest(
            client_id=client.client_id,
            redirect_uri="https://app.sincpro.bo/callback",
            code_challenge=challenge,
            state="xyz",
        )
    )
    code = parse_qs(urlsplit(oauth.complete(pending.id, ANA)).query)["code"][0]
    tokens = oauth.exchange_code(
        code, verifier, client.client_id, "https://app.sincpro.bo/callback"
    )
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_of(tokens),
        "client_id": client.client_id,
    }

    switched = oauth.token({**form, "tenant": "globex"})

    assert claims_of(switched)["tenant"] == "globex"
    with pytest.raises(exceptions.OAuthError, match="^invalid_grant"):
        oauth.token({**form, "refresh_token": refresh_of(switched), "tenant": "initech"})
    oauth.token_issuer.memberships = None
    with pytest.raises(exceptions.OAuthError, match="^invalid_request"):
        oauth.token({**form, "refresh_token": refresh_of(switched), "tenant": "acme"})


# --- out of one tenant ----------------------------------------------------------------------


def test_a_subject_taken_out_of_one_tenant_is_signed_out_of_its_sessions_there_only():
    told = Recorder()
    tokens = issuer(told)
    in_acme = tokens.issue(ANA)
    in_globex = tokens.issue(Identity.user("user:ana", tenant="globex"))

    tokens.revoke_subject("user:ana", tenant="globex")

    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        tokens.refresh(refresh_of(in_globex))
    assert claims_of(tokens.refresh(refresh_of(in_acme)))["tenant"] == "acme"
    [event] = told.of(SignedOut)
    assert (event.tenant, event.session) == ("globex", in_globex.session)

    tokens.revoke_subject("user:ana", tenant="globex")
    assert len(told.of(SignedOut)) == 1


def test_every_session_event_says_the_tenant_it_worked_in():
    told = Recorder()
    clock = [1_900_000_000.0]
    tokens = issuer(told, clock=lambda: clock[0], when_reused=WhenReused.REVOKE_SESSION)
    signed_in = tokens.issue(ANA)
    first = tokens.refresh(refresh_of(signed_in))
    clock[0] += 60

    with pytest.raises(exceptions.Unauthenticated, match="reused"):
        tokens.refresh(refresh_of(signed_in))
    tokens.revoke_session(tokens.issue(ANA).session, "user:ana")

    assert first.session == signed_in.session
    assert [one.tenant for one in told.of(RefreshTokenReused)] == ["acme"]
    assert [one.tenant for one in told.of(SignedOut)] == ["acme"]


# --- refused at the door ----------------------------------------------------------------------


def test_a_credential_refused_at_the_door_is_told_naming_the_provider():
    told = Recorder()
    tokens = issuer()
    provider = JwtProvider.for_token_issuer(tokens)
    access = AccessControl(providers=[provider], enabled=True, publisher=told)
    forged = tokens.issue(ANA).access_token.get_secret_value()[:-4] + "AAAA"

    with pytest.raises(exceptions.Unauthenticated):
        access.authenticate(
            Credentials(transport="http", headers={"authorization": f"Bearer {forged}"})
        )

    [event] = told.of(CredentialRefused)
    assert event.entity_id == provider.name and "signature" in event.reason


# --- an identity provider signs a session out ---------------------------------------------------

KEYCLOAK = "https://auth.sincpro.bo/realms/erp"
NOW = time.time()
"""Taken when the tests are collected: a token meant to be valid lasts an hour, so it still is when a
long suite reaches it."""


def mint(claims: dict[str, Any]) -> str:
    signing = jws.HmacKey.from_secret("2026-11", SECRET, "HS256").sign
    return jws.encode({"alg": "HS256", "typ": "JWT", "kid": "2026-11"}, claims, signing)


def logout_claims(**changed: Any) -> dict[str, Any]:
    return {
        "iss": KEYCLOAK,
        "aud": "erp-api",
        "iat": NOW,
        "exp": NOW + 3600,
        "jti": "logout-1",
        "typ": "Logout",
        "sub": "4c1d",
        "sid": "kc-session-7",
        "events": {BACK_CHANNEL_LOGOUT: {}},
        **changed,
    }


def keycloak(told: Recorder | None = None) -> tuple[JwtProvider, InMemoryRevocations]:
    revocations = InMemoryRevocations()
    trusted = TrustedIssuer(
        KEYCLOAK,
        audience="erp-api",
        keys=SharedSecrets({"2026-11": SECRET}),
        mapping=ClaimMapping.keycloak(client="erp-api"),
    )
    return JwtProvider(trusted, revocations=revocations, publisher=told), revocations


def access_token(**changed: Any) -> Credentials:
    claims = {
        "iss": KEYCLOAK,
        "aud": "erp-api",
        "iat": NOW,
        "exp": NOW + 3600,
        "jti": "access-1",
        "typ": "Bearer",
        "sub": "4c1d",
        "sid": "kc-session-7",
        **changed,
    }
    return Credentials(transport="http", headers={"authorization": f"Bearer {mint(claims)}"})


def test_a_logout_token_revokes_the_session_it_names_and_its_access_tokens_with_it():
    told = Recorder()
    jwt, revocations = keycloak(told)
    assert jwt.authenticate(access_token()) is not None

    jwt.logout(mint(logout_claims()))

    assert revocations.state("user:4c1d", session="kc-session-7").session_revoked
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        jwt.authenticate(access_token())
    assert jwt.authenticate(access_token(sid="kc-session-8")) is not None
    [event] = told.of(SignedOut)
    assert (event.entity_id, event.session) == ("user:4c1d", "kc-session-7")


def test_a_logout_token_is_addressed_to_the_client_its_url_is_registered_for():
    jwt, revocations = keycloak()
    for_the_web = mint(logout_claims(aud="erp-web"))

    with pytest.raises(exceptions.Unauthenticated, match="another audience"):
        jwt.logout(for_the_web)
    jwt.logout(for_the_web, audience="erp-web")

    assert revocations.state("user:4c1d", session="kc-session-7").session_revoked


def test_a_logout_token_naming_only_its_subject_signs_out_every_session_of_it():
    jwt, _ = keycloak()

    jwt.logout(mint(logout_claims(sid=None, iat=NOW - 5)))

    with pytest.raises(exceptions.Unauthenticated, match="signed out"):
        jwt.authenticate(access_token(iat=NOW - 10, sid="kc-session-9"))


@pytest.mark.parametrize(
    ("changed", "refusal"),
    [
        ({"events": {}}, "no back-channel logout event"),
        ({"nonce": "n-1"}, "no nonce"),
        ({"sid": None, "sub": None}, "a session or a subject"),
        ({"aud": "another-api"}, "another audience"),
        ({"exp": NOW - 600}, "expired"),
        ({"jti": None}, "jti"),
    ],
)
def test_what_is_not_a_logout_token_is_refused_and_revokes_nothing(changed, refusal):
    jwt, revocations = keycloak()
    claims = {
        key: value for key, value in logout_claims(**changed).items() if value is not None
    }

    with pytest.raises(exceptions.Unauthenticated, match=refusal):
        jwt.logout(mint(claims))

    assert not revocations.state("user:4c1d", session="kc-session-7").session_revoked


def test_a_logout_token_of_an_issuer_not_trusted_or_with_no_revocations_is_refused():
    jwt, _ = keycloak()
    with pytest.raises(exceptions.Unauthenticated, match="not trusted"):
        jwt.logout(mint(logout_claims(iss="https://elsewhere")))
    with pytest.raises(exceptions.Unauthenticated, match="signed JWT"):
        jwt.logout("not-a-token")
    unrevocable = JwtProvider(
        TrustedIssuer(KEYCLOAK, audience="erp-api", keys=SharedSecrets({"2026-11": SECRET}))
    )
    with pytest.raises(exceptions.ProgrammingError, match="revocations="):
        unrevocable.logout(mint(logout_claims()))


@pytest.mark.parametrize("mapping", [ClaimMapping.keycloak(client="erp-api"), ClaimMapping()])
def test_the_logout_token_is_never_taken_for_an_access_token_whatever_the_mapping(mapping):
    jwt = JwtProvider(
        TrustedIssuer(
            KEYCLOAK,
            audience="erp-api",
            keys=SharedSecrets({"2026-11": SECRET}),
            mapping=mapping,
        )
    )
    untyped = {key: value for key, value in logout_claims().items() if key != "typ"}

    with pytest.raises(exceptions.Unauthenticated, match="not an access token"):
        jwt.authenticate(
            Credentials(
                transport="http", headers={"authorization": f"Bearer {mint(untyped)}"}
            )
        )
