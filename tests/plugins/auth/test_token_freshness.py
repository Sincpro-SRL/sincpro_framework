"""How soon a token somebody revoked stops working — from never to at once: verified by its
signature alone, against a list of revocations, or asked of the identity provider at each call or
every so often; and what happens while the provider does not answer."""

from datetime import UTC, datetime, timedelta

import pytest

from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.plugins.auth import Credentials, Identity
from sincpro_framework.plugins.auth.client.adapters.client_authentication import (
    ClientSecretBasic,
)
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.server.adapters.introspection import IntrospectionProvider
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.test_environment.unit import ScriptedHttp
from tests.plugins.auth.test_token_issuer import ANA, Clock, bearer, issuer

MINUTES = 60
INTROSPECT = "https://idp.example/introspect"


class IdentityProvider:
    """An identity provider that can be asked about the JWTs it issued."""

    def __init__(self) -> None:
        self.clock = Clock()
        self.http = ScriptedHttp()
        self.tokens = issuer(refresh_tokens=None, revocations=None, clock=self.clock)
        self.says(active=True)
        self.credentials = bearer(self.tokens.issue(ANA))

    def says(self, active: bool) -> None:
        self.http.route(
            f"POST {INTROSPECT}",
            {
                "active": active,
                "sub": ANA.subject.removeprefix("user:"),
                "exp": self.clock.now + 900,
            },
        )

    def goes_down(self) -> None:
        self.http.route(f"POST {INTROSPECT}", ScriptedHttp.answer({}, status=503))

    def asked(self) -> int:
        return self.http.count(INTROSPECT)

    def provider(self, **options) -> IntrospectionProvider:
        return IntrospectionProvider(
            ClientSecretBasic("billing", "secret"),
            endpoint=INTROSPECT,
            http=self.http,
            skip_jwts=False,
            clock=self.clock,
            cache=Cache(now=lambda: datetime.fromtimestamp(self.clock.now, UTC)),
            **options,
        )


def who(provider, credentials: Credentials) -> Identity:
    identity = provider.authenticate(credentials)
    assert identity is not None
    return identity


def test_a_token_verified_by_its_signature_alone_works_until_it_expires() -> None:
    """Nothing stored, nobody asked: what ends it is `access_ttl`."""
    clock = Clock()
    sessions = issuer(clock, refresh_tokens=None, revocations=None)
    provider = JwtProvider.for_token_issuer(sessions)
    credentials = bearer(sessions.issue(ANA))
    assert who(provider, credentials)
    clock.now += sessions.access_ttl.total_seconds() + 2 * MINUTES
    with pytest.raises(exceptions.Unauthenticated, match="expired"):
        provider.authenticate(credentials)


def test_the_provider_is_asked_at_each_call() -> None:
    idp = IdentityProvider()
    provider = idp.provider(cache_for=timedelta(0))
    for _ in range(3):
        assert who(provider, idp.credentials).subject == ANA.subject
    assert idp.asked() == 3
    idp.says(active=False)
    with pytest.raises(exceptions.Unauthenticated, match="not active"):
        provider.authenticate(idp.credentials)


def test_the_provider_is_asked_every_so_often() -> None:
    idp = IdentityProvider()
    provider = idp.provider(cache_for=timedelta(minutes=5))
    for _ in range(3):
        who(provider, idp.credentials)
    assert idp.asked() == 1
    idp.says(active=False)
    assert who(provider, idp.credentials)  # still within the five minutes
    idp.clock.now += 5 * MINUTES + 1
    with pytest.raises(exceptions.Unauthenticated, match="not active"):
        provider.authenticate(idp.credentials)


def test_a_provider_that_does_not_answer_lets_nobody_in_unless_told() -> None:
    idp = IdentityProvider()
    strict = idp.provider(cache_for=timedelta(minutes=5))
    tolerant = idp.provider(
        cache_for=timedelta(minutes=5), stale_if_error=timedelta(minutes=5)
    )
    who(strict, idp.credentials)
    who(tolerant, idp.credentials)
    idp.goes_down()
    idp.clock.now += 6 * MINUTES
    with pytest.raises(exceptions.EndpointUnavailable):
        strict.authenticate(idp.credentials)
    assert who(tolerant, idp.credentials).subject == ANA.subject
    idp.clock.now += 6 * MINUTES  # past the five more it was given
    with pytest.raises(exceptions.EndpointUnavailable):
        tolerant.authenticate(idp.credentials)


def test_a_stale_answer_never_outlives_the_token() -> None:
    idp = IdentityProvider()
    provider = idp.provider(stale_if_error=timedelta(days=1))
    who(provider, idp.credentials)
    idp.goes_down()
    idp.clock.now += 16 * MINUTES
    with pytest.raises(exceptions.Unauthenticated, match="expired"):
        provider.authenticate(idp.credentials)


def test_a_revocation_list_ends_the_token_of_a_provider_nobody_asks() -> None:
    """Signature alone plus `revocations`: what is written there is refused at once — by this
    service, or by the provider telling it (back-channel logout)."""
    revocations = InMemoryRevocations()
    sessions = issuer(refresh_tokens=None, revocations=revocations)
    tokens = sessions.issue(ANA)
    credentials = bearer(tokens)
    provider = JwtProvider.for_token_issuer(sessions)
    assert who(provider, credentials)
    sessions.revoke_session(tokens.session)
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        provider.authenticate(credentials)
