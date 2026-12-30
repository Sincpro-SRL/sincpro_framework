"""Opaque tokens asked of the server that issued them (RFC 7662): cached by digest and never past
their own expiry, an inactive one refused and remembered briefly, a JWT left to `JwtProvider`,
the endpoint refusing this service's client a 503 — never a 401 to the caller — and the client
authenticating with a private key (RFC 7523)."""

import time
from datetime import UTC, datetime, timedelta

import pytest

from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth import (
    AuthProvider,
    ClaimMapping,
    Credentials,
    EndpointUnavailable,
    HttpRequest,
)
from sincpro_framework.plugins.auth.client.adapters.client_authentication import (
    ClientSecretBasic,
)
from sincpro_framework.plugins.auth.client.adapters.dpop_prover import DpopProver
from sincpro_framework.plugins.auth.client.adapters.private_key_jwt import PrivateKeyJwt
from sincpro_framework.plugins.auth.common.adapters.jose_keys import PrivateKey, PublicKey
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.server import WhenUnproven
from sincpro_framework.plugins.auth.server.adapters.dpop_proofs import DpopProofs
from sincpro_framework.plugins.auth.server.adapters.introspection import IntrospectionProvider
from sincpro_framework.test_environment.unit import (
    AuthProviderContract,
    ManualClock,
    ScriptedHttp,
)

ISSUER = "https://auth.acme.bo/realms/acme"
ENDPOINT = f"{ISSUER}/protocol/openid-connect/token/introspect"


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


def active(request: HttpRequest) -> dict:
    return {
        "active": True,
        "iss": ISSUER,
        "aud": "billing-api",
        "sub": "4c1d",
        "exp": time.time() + 300,
        "scope": "billing:read",
        "client_id": "reports-app",
    }


def introspection(http: ScriptedHttp, **options) -> IntrospectionProvider:
    return IntrospectionProvider(
        client=ClientSecretBasic("billing-api", "s3cret"),
        endpoint=ENDPOINT,
        issuer=ISSUER,
        audience="billing-api",
        http=http,
        **options,
    )


def bearer(token: str) -> Credentials:
    return Credentials(transport="http", headers={"authorization": f"Bearer {token}"})


def test_an_active_token_is_the_subject_the_server_names_asked_once() -> None:
    http = ScriptedHttp({f"POST {ENDPOINT}": lambda r: ScriptedHttp.answer(active(r))})
    provider = introspection(http)
    identity = provider.authenticate(bearer("opaque-1"))
    again = provider.authenticate(bearer("opaque-1"))
    assert identity == again and identity is not None
    assert (identity.subject, identity.scopes, identity.client) == (
        "user:4c1d",
        {"billing:read"},
        "reports-app",
    )
    assert http.count(ENDPOINT) == 1
    assert b"token=opaque-1" in (http.sent[0].body or b"")
    assert http.sent[0].headers["authorization"].startswith("Basic ")


def test_the_cache_holds_the_tokens_digest_never_the_token() -> None:
    store = InMemoryKeyValue()
    http = ScriptedHttp({f"POST {ENDPOINT}": lambda r: ScriptedHttp.answer(active(r))})
    introspection(http, cache=Cache(store)).authenticate(bearer("opaque-secret-value"))
    held = " ".join(store._values) + " ".join(
        str(value) for value, _ in store._values.values()
    )
    assert held and "opaque-secret-value" not in held


def test_an_inactive_token_is_refused_and_asked_again_after_a_while() -> None:
    clock = Clock()
    http = ScriptedHttp({f"POST {ENDPOINT}": {"active": False}})
    provider = introspection(http, clock=clock, inactive_cache_ttl=timedelta(seconds=10))
    for _ in range(3):
        with pytest.raises(exceptions.Unauthenticated, match="not active"):
            provider.authenticate(bearer("revoked"))
    assert http.count(ENDPOINT) == 1
    clock.now += 11
    with pytest.raises(exceptions.Unauthenticated):
        provider.authenticate(bearer("revoked"))
    assert http.count(ENDPOINT) == 2


def test_a_cached_answer_never_outlives_the_token() -> None:
    clock = ManualClock(datetime.now(UTC))
    http = ScriptedHttp(
        {
            f"POST {ENDPOINT}": {
                "active": True,
                "sub": "4c1d",
                "aud": "billing-api",
                "exp": time.time() + 30,
            }
        }
    )
    later = [time.time()]
    provider = introspection(http, cache=Cache(now=clock.now), clock=lambda: later[0])
    assert provider.authenticate(bearer("short")) is not None
    later[0] += 31
    with pytest.raises(exceptions.Unauthenticated, match="expired"):
        provider.authenticate(bearer("short"))


def test_another_audience_is_refused_and_a_jwt_left_to_its_provider() -> None:
    http = ScriptedHttp(
        {f"POST {ENDPOINT}": {"active": True, "sub": "x", "aud": "other-api"}}
    )
    provider = introspection(http)
    with pytest.raises(exceptions.Unauthenticated, match="another audience"):
        provider.authenticate(bearer("opaque-2"))
    assert provider.authenticate(bearer("eyJh.eyJz.c2ln")) is None


def test_an_opaque_token_bound_to_a_key_needs_its_proof() -> None:
    prover = DpopProver()
    bound = {"cnf": {"jkt": prover.thumbprint}}
    http = ScriptedHttp(
        {f"POST {ENDPOINT}": lambda r: ScriptedHttp.answer({**active(r), **bound})}
    )
    assert introspection(http).authenticate(bearer("opaque-1")) is not None
    with pytest.raises(exceptions.Unauthenticated, match="no proofs are verified"):
        introspection(http, when_unproven=WhenUnproven.REFUSE).authenticate(
            bearer("opaque-1")
        )

    api = "https://billing.acme.bo"
    provider = introspection(http, dpop=DpopProofs(api))
    with pytest.raises(exceptions.Unauthenticated, match="must be sent as DPoP"):
        provider.authenticate(bearer("opaque-1"))
    proof = prover.create_proof("GET", f"{api}/invoices", "opaque-1")
    identity = provider.authenticate(
        Credentials(
            transport="http",
            headers={"authorization": "DPoP opaque-1", "dpop": proof},
            method="GET",
            uri="/invoices",
        )
    )
    assert identity is not None and identity.subject == "user:4c1d"


def test_an_opaque_token_bound_to_a_certificate_needs_that_certificate() -> None:
    pinned = {"cnf": {"x5t#S256": jws.certificate_thumbprint(b"the client's certificate")}}
    http = ScriptedHttp(
        {f"POST {ENDPOINT}": lambda r: ScriptedHttp.answer({**active(r), **pinned})}
    )
    asked = bearer("opaque-1")
    over_its_own = asked.model_copy(update={"peer_certificate": b"the client's certificate"})
    over_another = asked.model_copy(update={"peer_certificate": b"somebody else's"})
    for when_unproven in WhenUnproven:
        provider = introspection(http, when_unproven=when_unproven)
        assert provider.authenticate(over_its_own) is not None
        with pytest.raises(exceptions.Unauthenticated, match="another client certificate"):
            provider.authenticate(over_another)
    assert introspection(http).authenticate(asked) is not None  # over no certificate
    with pytest.raises(exceptions.Unauthenticated, match="the connection brought none"):
        introspection(http, when_unproven=WhenUnproven.REFUSE).authenticate(asked)


def test_the_endpoint_refusing_this_service_is_unavailable_never_the_callers_fault() -> None:
    http = ScriptedHttp(
        {f"POST {ENDPOINT}": ScriptedHttp.answer({"error": "invalid_client"}, status=401)}
    )
    with pytest.raises(EndpointUnavailable, match="refused this service's client"):
        introspection(http).authenticate(bearer("opaque-3"))
    down = ScriptedHttp(
        {f"POST {ENDPOINT}": EndpointUnavailable(ENDPOINT, "could not be reached")}
    )
    with pytest.raises(EndpointUnavailable):
        introspection(down).authenticate(bearer("opaque-3"))


def test_the_endpoint_is_discovered_on_the_first_token() -> None:
    http = ScriptedHttp(
        {
            f"{ISSUER}/.well-known/openid-configuration": {
                "issuer": ISSUER,
                "introspection_endpoint": ENDPOINT,
            },
            f"POST {ENDPOINT}": lambda r: ScriptedHttp.answer(active(r)),
        }
    )
    provider = IntrospectionProvider(
        client=ClientSecretBasic("billing-api", "s"),
        issuer=ISSUER,
        http=http,
        mapping=ClaimMapping.keycloak(),
    )
    assert http.sent == []
    assert provider.authenticate(bearer("opaque-4")) is not None


def test_a_private_key_assertion_is_signed_for_the_endpoint() -> None:
    key = PrivateKey.generate("RS256", key_id="client-1")
    fields, headers = PrivateKeyJwt("billing-api", key).apply([("token", "t")], ENDPOINT)
    named = dict(fields)
    assertion = jws.parse(named["client_assertion"])
    public = PublicKey.from_jwk(key.jwk(), "RS256")
    assert public.verify(assertion.signing_input, assertion.signature)
    assert (assertion.header["kid"], assertion.claims["aud"], assertion.claims["iss"]) == (
        "client-1",
        ENDPOINT,
        "billing-api",
    )
    assert headers == {} and "PRIVATE" not in repr(PrivateKeyJwt("billing-api", key))


class TestIntrospectionContract(AuthProviderContract):
    def make_provider(self) -> AuthProvider:
        http = ScriptedHttp(
            {
                f"POST {ENDPOINT}": lambda r: ScriptedHttp.answer(
                    active(r) if b"token=good" in (r.body or b"") else {"active": False}
                )
            }
        )
        return introspection(http)

    def accepted(self) -> Credentials:
        return bearer("good")

    def foreign(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": "k"})

    def rejected(self) -> Credentials:
        return bearer("bad")

    def make_provider_whose_backend_is_down(self) -> AuthProvider | None:
        return introspection(
            ScriptedHttp({f"POST {ENDPOINT}": EndpointUnavailable(ENDPOINT, "down")})
        )
