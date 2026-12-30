"""`JwtProvider`: a bearer JWT verified against the issuers this service trusts — Keycloak, Entra,
Google, its own token issuer — and turned into an `Identity`.

    keycloak = TrustedIssuer(
        "https://auth.sincpro.com.bo/realms/sincpro",
        audience="billing-api",
        keys=Jwks("https://auth.sincpro.com.bo/realms/sincpro/protocol/openid-connect/certs"),
        mapping=ClaimMapping.keycloak(client="billing-api"),
    )
    own = TrustedIssuer("billing", audience="billing", keys=SharedSecrets({"2026-09": secret}))
    jwt = JwtProvider([keycloak, own], resolvers=[GrantResolver(catalog, grants)],
                      revocations=KeyValueRevocations())
    JwtProvider.from_issuer(url, audience="billing-api", mapping=...)    by OIDC discovery

Context: the token's `iss` — read before it is verified, only to route — picks the issuer; an
issuer this provider does not trust is not its kind (`None`), so another provider may claim the
token. Everything else is checked against that issuer and never taken from the token: the
algorithms, the key, the audience. A known issuer's token that fails is `Unauthenticated`; keys
that cannot be fetched are `EndpointUnavailable` (503) — the caller's token did not fail.
"""

import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, TypedDict, Unpack

from sincpro_framework.plugins.auth.accounts import SignedOut
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.events import SUBJECT, EventPublisher
from sincpro_framework.plugins.auth.common.domain.http import HttpClient
from sincpro_framework.plugins.auth.common.domain.identity import Credentials, Identity
from sincpro_framework.plugins.auth.common.domain.provider import AuthProvider
from sincpro_framework.plugins.auth.common.domain.resolver import IdentityResolver, resolved
from sincpro_framework.plugins.auth.common.domain.revocations import (
    Revocations,
    related_subjects,
)
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.common.infrastructure.challenge_text import (
    challenge_quoted,
)
from sincpro_framework.plugins.auth.common.infrastructure.claim_mapping import ClaimMapping
from sincpro_framework.plugins.auth.common.infrastructure.event_publishing import (
    publish_event,
)
from sincpro_framework.plugins.auth.common.infrastructure.permission_versions import (
    cached_permission_versions,
)
from sincpro_framework.plugins.auth.common.infrastructure.trusted_issuer import TrustedIssuer
from sincpro_framework.plugins.auth.server.adapters.resource_server.bearer_tokens.token_binding import (
    presented_token,
    verify_binding,
)
from sincpro_framework.plugins.auth.server.domain.resource_server.protected_resource import (
    ProtectedResource,
)
from sincpro_framework.plugins.auth.server.domain.resource_server.token_binding import (
    WhenUnproven,
)

if TYPE_CHECKING:
    from sincpro_framework.plugins.auth.accounts import TokenIssuer
    from sincpro_framework.plugins.auth.common.adapters.server_metadata import OidcDiscovery
    from sincpro_framework.plugins.auth.server.adapters.resource_server.bearer_tokens.dpop_proofs import (
        DpopProofs,
    )


BACK_CHANNEL_LOGOUT = "http://schemas.openid.net/event/backchannel-logout"
"""The event a logout token's `events` names (OpenID Connect Back-Channel Logout 1.0)."""


class JwtProviderOptions(TypedDict, total=False):
    """What `JwtProvider(...)` takes besides its issuers — each as it is documented there."""

    resolvers: Sequence[IdentityResolver]
    revocations: Revocations | None
    resource: ProtectedResource | None
    realm: str
    name: str
    clock: Callable[[], float]
    dpop: "DpopProofs | None"
    when_unproven: WhenUnproven
    publisher: EventPublisher | None
    session_resolvers: Sequence[IdentityResolver]


class JwtProvider(AuthProvider):
    """Bearer JWTs of the issuers given, verified and mapped; the identities resolved further.

    Context: the headers read are `alg` and `kid`. `crit` names an extension that must be
    understood — none is — so a token carrying it is refused; `jku`, `x5u`, `jwk` and `x5c` would
    let the token say which key verifies it, and are ignored.
    """

    def __init__(
        self,
        issuers: TrustedIssuer | Sequence[TrustedIssuer],
        resolvers: Sequence[IdentityResolver] = (),
        revocations: Revocations | None = None,
        resource: ProtectedResource | None = None,
        realm: str = "sincpro",
        name: str = "jwt",
        clock: Callable[[], float] = time.time,
        dpop: "DpopProofs | None" = None,
        when_unproven: WhenUnproven = WhenUnproven.ADMIT,
        publisher: EventPublisher | None = None,
        session_resolvers: Sequence[IdentityResolver] = (),
    ) -> None:
        """`issuers` trusted, by their `iss`; `resolvers` run on every identity, and again when
        its call chooses another tenant; `session_resolvers` run before them, once — what the
        session holds on the server; `revocations`
        asked about every token; `resource` named in a 401 (RFC 9728); `clock` in seconds;
        `dpop` verifies the proofs of tokens bound to a key, and `when_unproven` is what one bound
        to a key or a certificate gets when nothing verifies it — let in, by default;
        `publisher` told a session an issuer signed out (`logout`). Two issuers of one name are a
        `ProgrammingError`."""
        listed = [issuers] if isinstance(issuers, TrustedIssuer) else list(issuers)
        self.issuers: dict[str, TrustedIssuer] = {one.issuer: one for one in listed}
        if len(self.issuers) != len(listed):
            raise exceptions.ProgrammingError("JwtProvider names one issuer twice")
        self.resolvers: tuple[IdentityResolver, ...] = tuple(resolvers)
        self.revocations = revocations
        self.resource = resource
        self.realm = realm
        self.name = name
        self.clock = clock
        self.dpop = dpop
        self.when_unproven = when_unproven
        self.publisher = publisher
        self.session_resolvers: tuple[IdentityResolver, ...] = tuple(session_resolvers)

    @classmethod
    def for_token_issuer(
        cls,
        issuer: "TokenIssuer",
        resolvers: Sequence[IdentityResolver] | None = None,
        name: str = "sessions",
    ) -> "JwtProvider":
        """The provider that accepts what `issuer` signed — by its `trusted_issuer()`: its
        audience and every resource it serves (RFC 8707), checking its revocations, and the
        permission version when it embeds permissions. `resolvers` are the issuer's own when not
        given: what a store grants is resolved on every call, as it was at sign-in. What the
        session keeps on the server (`session_attributes`) is given back first, so every
        resolver reads it.

            auth = AccessControl(providers=[JwtProvider.for_token_issuer(sessions)])
        """
        return cls(
            issuer.trusted_issuer(),
            resolvers=issuer.resolvers if resolvers is None else resolvers,
            session_resolvers=issuer.verification_resolvers(),
            revocations=issuer.revocations,
            name=name,
            clock=issuer.clock,
        )

    @classmethod
    def from_issuer(
        cls,
        issuer: str,
        audience: str | Iterable[str] | None,
        mapping: ClaimMapping | None = None,
        algorithms: Iterable[str] = ("RS256", "PS256", "ES256", "EdDSA"),
        http: HttpClient | None = None,
        discovery: "OidcDiscovery | None" = None,
        leeway: timedelta = timedelta(seconds=60),
        required: Iterable[str] = ("exp", "sub"),
        authorized_parties: Iterable[str] | None = None,
        **options: Unpack[JwtProviderOptions],
    ) -> "JwtProvider":
        """A provider for one issuer whose keys are found by OIDC discovery — the `[jwt]` extra;
        `options`, everything `JwtProvider` takes.

            JwtProvider.from_issuer("https://auth.sincpro.com.bo/realms/sincpro",
                                    audience="billing-api",
                                    mapping=ClaimMapping.keycloak(client="billing-api"))

        Context: nothing is fetched here — the discovery document and the keys are read on the
        first token, so a service starts while its identity provider is down.
        """
        from sincpro_framework.plugins.auth.server.adapters.resource_server.bearer_tokens.jwks import (
            Jwks,
        )

        keys = Jwks.from_discovery(
            issuer, algorithms=algorithms, http=http, discovery=discovery
        )
        trusted = TrustedIssuer(
            issuer,
            audience,
            keys,
            mapping or ClaimMapping(),
            leeway,
            frozenset(required),
            None if authorized_parties is None else frozenset(authorized_parties),
        )
        return cls(trusted, **options)

    def security_scheme(self) -> dict[str, Any] | None:
        """HTTP bearer, a JWT."""
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}

    def challenge_for(self, refusal: exceptions.Unauthenticated | None) -> str | None:
        """`Bearer realm=…`, with `error="invalid_token"` and its reason for a token that
        failed — `insufficient_user_authentication` with `acr_values` and `max_age` for a
        step-up (RFC 9470), no error at all for a caller that presented none (RFC 6750 §3.1) —
        and the resource metadata URL when there is one (RFC 9728).

            Bearer realm="sincpro", error="invalid_token", error_description="token expired"
            Bearer realm="sincpro"                                    nothing was presented
        """
        parts = [f'Bearer realm="{challenge_quoted(self.realm)}"']
        if refusal is not None and refusal.step_up is not None:
            parts.append('error="insufficient_user_authentication"')
            parts.append(f'error_description="{challenge_quoted(refusal.reason)}"')
            parts.append(f'acr_values="{challenge_quoted(refusal.step_up)}"')
            if refusal.max_age is not None:
                parts.append(f"max_age={refusal.max_age}")
        elif refusal is not None and refusal.reason and not refusal.anonymous:
            parts.append('error="invalid_token"')
            parts.append(f'error_description="{challenge_quoted(refusal.reason)}"')
        if self.resource is not None:
            parts.append(f'resource_metadata="{self.resource.metadata_url}"')
        if self.dpop is not None:
            parts.append(self.dpop.challenge())
        return ", ".join(parts)

    def challenge(self) -> str | None:
        """The challenge of a call that presented nothing: `Bearer realm=…`, with no error."""
        return self.challenge_for(None)

    def _issuer_of(self, parsed: jws.Jws) -> TrustedIssuer | None:
        """The issuer the unverified `iss` names, if this provider trusts it."""
        named = parsed.claims.get("iss")
        return self.issuers.get(named) if isinstance(named, str) else None

    def _verify_signature(
        self, parsed: jws.Jws, issuer: TrustedIssuer, rules: jws.ClaimRules
    ) -> None:
        """The token's header, signature and registered claims checked against `issuer`.

        1. A critical header it does not understand, or an algorithm the issuer does not use:
           refused before any key is looked up.
        2. The key the issuer's source answers for the `kid` and the algorithm; its signature.
        Final: the registered claims, by `rules` — an access token's or a logout token's.
        """
        if "crit" in parsed.header:
            raise exceptions.Unauthenticated("token names a critical header not understood")
        if parsed.algorithm not in (issuer.algorithms or frozenset()):
            raise exceptions.Unauthenticated(
                f"token signed with {parsed.algorithm or 'nothing'}, not accepted"
            )
        key = issuer.keys.key_for(parsed.key_id, parsed.algorithm)
        if key.algorithm != parsed.algorithm or not key.verify(
            parsed.signing_input, parsed.signature
        ):
            raise exceptions.Unauthenticated("token signature does not match")
        rules.check(parsed.claims, now=self.clock())

    def _verify_access_token(self, parsed: jws.Jws, issuer: TrustedIssuer) -> None:
        """What only an access token must say: a logout token — its `events` name the
        back-channel logout, or its header is `logout+jwt` — is refused whatever the mapping, a
        `typ` the mapping refuses (an ID or refresh token) too, and so is an authorized party
        outside the allowed clients.
        """
        events = parsed.claims.get("events")
        if (isinstance(events, dict) and BACK_CHANNEL_LOGOUT in events) or str(
            parsed.header.get("typ", "")
        ).lower() == "logout+jwt":
            raise exceptions.Unauthenticated("a logout token is not an access token")
        kind = parsed.claims.get("typ")
        if isinstance(kind, str) and kind in issuer.mapping.refused_types:
            raise exceptions.Unauthenticated(f"a {kind} token is not an access token")
        party = parsed.claims.get("azp")
        if issuer.authorized_parties is not None and party not in issuer.authorized_parties:
            raise exceptions.Unauthenticated("token issued to a client not accepted")

    def _ensure_not_revoked(self, identity: Identity, parsed: jws.Jws) -> None:
        """`Unauthenticated` when the token, its session or every session of its subject was
        revoked — one read of `revocations`, which also reads the tenant's permission version for
        the resolvers — or when it carries permissions (`pv`) of a version the subject's, its
        tenant's or every tenant's has moved past: they changed, the token must be refreshed.
        """
        if self.revocations is None:
            return
        state = self.revocations.state(
            identity.subject, identity.token_id, identity.session, related_subjects(identity)
        )
        carried = parsed.claims.get("pv")
        refusal = state.revocation_reason(
            jws.claim_datetime(parsed.claims, "iat"),
            carried if isinstance(carried, int) else None,
        )
        if refusal is not None:
            raise exceptions.Unauthenticated(refusal)

    def authenticate(self, credentials: Credentials) -> Identity | None:
        """Who the bearer JWT says is calling.

            Authorization: Bearer <Keycloak token for billing-api>
                ->  Identity("user:4c1…", roles={...}, scopes={...}, provider="jwt")
            no bearer, an opaque token, an issuer not trusted   ->  None
            a trusted issuer's token, expired                   ->  raises Unauthenticated

        1. No bearer, or one that is not a compact JWS: `None` — an opaque token is
           introspection's.
        2. An `iss` this provider does not trust: `None`.
        3. Verified against that issuer — its signature and claims, an access token's.
        4. Mapped to an identity; refused when revoked.
        Final: the identity through every resolver — which ask no permission version the
        revocation check already read.
        """
        token = presented_token(credentials, self.dpop, self.when_unproven)
        if token is None or not jws.looks_like_jws(token):
            return None
        parsed = jws.parse(token)
        issuer = self._issuer_of(parsed)
        if issuer is None:
            return None
        self._verify_signature(parsed, issuer, issuer.rules())
        self._verify_access_token(parsed, issuer)
        verify_binding(credentials, token, parsed.claims, self.dpop, self.when_unproven)
        identity = issuer.mapping.identity(parsed.claims, provider=self.name)
        with cached_permission_versions():
            self._ensure_not_revoked(identity, parsed)
            for resolver in self.session_resolvers:
                identity = resolver.resolve(identity)
            return resolved(identity, self.resolvers)

    def logout(
        self,
        logout_token: str,
        audience: str | Iterable[str] | None = None,
        holds_for: timedelta = timedelta(hours=1),
    ) -> None:
        """An OIDC back-channel logout (OpenID Connect Back-Channel Logout 1.0): a trusted
        issuer — Keycloak, Entra — says a session of its ended, posting `logout_token` to this
        service's back-channel logout URL. The session it names (`sid`) — naming none, every
        session of its subject — is refused from now on, for `holds_for`: as long as an access
        token of it could still be accepted. `SignedOut` is told to the publisher. `audience` is
        the client the issuer addresses its logout tokens to — the one the URL is registered
        for, often not the API's audience; the issuer's audience when none is named.

            @app.post("/backchannel-logout")              # the URL registered with the issuer
            def backchannel_logout(logout_token: str = Form()):
                jwt.logout(logout_token, audience="billing-web")   # 200; Unauthenticated -> 400

        1. A compact JWS of an issuer this provider trusts, its signature and registered
           claims checked — `iat`, `exp` and `jti` required, addressed to `audience`.
        2. A logout token: `events` names the back-channel logout, it names a session or a
           subject, and carries no `nonce` — `Unauthenticated` otherwise.
        Final: its session revoked — or its subject's every session — and `SignedOut` told.
        """
        if self.revocations is None:
            raise exceptions.ProgrammingError(
                "a back-channel logout revokes sessions: JwtProvider(..., revocations=...)"
            )
        if not jws.looks_like_jws(logout_token):
            raise exceptions.Unauthenticated("a logout token is a signed JWT")
        parsed = jws.parse(logout_token)
        issuer = self._issuer_of(parsed)
        if issuer is None:
            raise exceptions.Unauthenticated("a logout token of an issuer not trusted")
        rules = replace(
            issuer.rules(), required=frozenset({"iat", "exp", "jti"}), what="logout token"
        )
        if audience is not None:
            named = [audience] if isinstance(audience, str) else list(audience)
            rules = replace(rules, audiences=frozenset(named), accepts_audience=None)
        self._verify_signature(parsed, issuer, rules)
        claims = parsed.claims
        events = claims.get("events")
        if not isinstance(events, dict) or BACK_CHANNEL_LOGOUT not in events:
            raise exceptions.Unauthenticated(
                "not a logout token: no back-channel logout event"
            )
        if "nonce" in claims:
            raise exceptions.Unauthenticated("a logout token carries no nonce")
        session = claims.get("sid")
        named = claims.get("sub")
        if not isinstance(session, str) and not isinstance(named, str):
            raise exceptions.Unauthenticated("a logout token names a session or a subject")
        subject = (
            issuer.mapping.identity(claims, provider=self.name).subject
            if isinstance(named, str)
            else ""
        )
        until = datetime.fromtimestamp(self.clock(), UTC) + holds_for
        if isinstance(session, str):
            self.revocations.revoke_session(session, until)
        else:
            self.revocations.revoke_subject(subject, until)
        publish_event(
            self.publisher,
            SignedOut(
                entity_type=SUBJECT,
                entity_id=subject,
                session=session if isinstance(session, str) else "",
            ),
        )
