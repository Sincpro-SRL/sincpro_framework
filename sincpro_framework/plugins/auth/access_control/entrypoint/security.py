"""`security`: who the execution acts as, and the one door every wire goes through to hand auth
what a caller presented — so REST, JSON-RPC, gRPC, MCP, a queue, an ASGI app of the
project's and a call to another service all authenticate the same way.

    security.identity                                       # who acts, never None
    with security.as_identity(Identity.user("user:42")):    # what a test opens to be someone
        billing(command)
    with security.as_system("cron: close cash registers"):  # admitted by every requirement
        billing(command)

    credentials = Credentials.from_asgi(scope)              # or Credentials.from_headers(...)
    with security.authenticated_as(billing, credentials):       # the bus's AccessControl, if any
        billing(command)

Context: standard library only — a transport's own library (grpc, fastmcp, starlette) stays in
its entrypoint, so a project that installs none of them imports this all the same. A bus nobody
guards is left alone: no `AccessControl`, no authentication, the identity as it was found.
"""

from collections.abc import Generator, Iterable
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import TYPE_CHECKING

from sincpro_framework.plugins.auth.access_control.entrypoint.access_control import (
    AccessControl,
)
from sincpro_framework.plugins.auth.access_control.services.authentication import (
    find_identity_headers,
)
from sincpro_framework.plugins.auth.common.domain.exceptions import Unauthenticated
from sincpro_framework.plugins.auth.common.domain.identity import Credentials, Identity
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    as_arrived,
    as_authenticated,
    as_identity,
    as_system,
    current_credentials,
    current_identity,
    current_presented_token,
)

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


class SecurityContext:
    """Who the execution in progress acts as, and how a wire makes it act as its caller — one
    object, `security`, so nothing outside auth reaches into how the identity is held."""

    @property
    def identity(self) -> Identity:
        """Who the execution in progress acts as — `Identity.anonymous()` outside any
        `as_identity`, never `None`."""
        return current_identity()

    def as_identity(self, identity: Identity) -> AbstractContextManager[Identity]:
        """Act as `identity` inside the block — what an entrypoint opens once it authenticated
        the caller, and what a test opens to be someone. A use case called inside is decided
        anew; both the identity and the decision are restored on leaving.

            with security.as_identity(Identity.user("user:42", tenant="bo")) as identity:
                security.identity.subject   ->  "user:42"
            security.identity.subject       ->  "anonymous"    # as it was before the block
        """
        return as_identity(identity)

    def as_system(self, reason: str) -> AbstractContextManager[Identity]:
        """Act as the system — a cron, a migration, a consumer — which every requirement
        admits. `reason` is required and logged, the one trace an elevation leaves."""
        return as_system(reason)

    def as_authenticated(
        self, identity: Identity, credentials: Credentials | None
    ) -> AbstractContextManager[Identity]:
        """Act as `identity`, which a transport already authenticated from `credentials` —
        FastMCP's token verifier —, inside the block: what arrived and the bearer are held for
        the call, as `authenticated_as` holds them.

            with security.as_authenticated(verified, Credentials.from_asgi(scope)):
                security.credentials.headers["host"]   ->  "acme.app.sincpro.com"
        """
        return as_authenticated(identity, credentials)

    @contextmanager
    def authenticated_as(
        self, bounded_context: "BoundedContext", credentials: Credentials | None
    ) -> Generator[Identity, None, None]:
        """Act, inside the block, as whoever `credentials` say is calling `bounded_context` — by
        the `AccessControl` guarding it. No credentials, or a bus nobody guards: the identity in
        play stays — and with no credentials, what arrived as an outer layer (the
        `IdentityMiddleware` of the project's app) holds it. `Unauthenticated` when the
        credentials are a provider's and fail.

            with security.authenticated_as(billing, Credentials.from_asgi(scope)) as identity:
                identity           ->  Identity("user:42", provider="keycloak")
                billing(command)   # runs as user:42
            with security.authenticated_as(unguarded_bus, credentials) as identity:
                identity           ->  security.identity, unchanged

        Context: the identity is yielded, so the transport can log or answer with it. The
        providers read what auth stores — revocations, refresh tokens, grants — on the store
        `bounded_context` stores its context in, where its use cases wrote it: a sign-out inside
        a bounded context with a store of its own is what its next request reads; a bus with
        none reads the process's.
        """
        access = AccessControl.of(bounded_context)
        if credentials is None or access is None:
            arrived = nullcontext() if credentials is None else as_arrived(credentials)
            with arrived, nullcontext(current_identity()) as unchanged:
                yield unchanged
            return
        caller = access.authenticate(credentials, bounded_context)
        with as_authenticated(caller, credentials) as identity:
            yield identity

    def challenges(
        self,
        bounded_contexts: Iterable["BoundedContext"],
        refusal: Unauthenticated | None = None,
    ) -> list[str]:
        """Every `WWW-Authenticate` value the buses' providers answer a 401 with, once each.

            security.challenges([billing, sales])   # both guarded by AccessControl([jwt])
                ->  ['Bearer realm="sincpro"']
            security.challenges([unguarded_bus])    ->  []

        Context: in the order the buses and their providers are given; a repeat is dropped.
        """
        found: list[str] = []
        for bounded_context in bounded_contexts:
            access = AccessControl.of(bounded_context)
            for challenge in access.challenges(refusal) if access else ():
                if challenge not in found:
                    found.append(challenge)
        return found

    @property
    def credentials(self) -> Credentials | None:
        """What arrived with the call in progress — headers, host, query — whether a provider
        verified it or nothing guards the bus; `None` outside a call a wire opened."""
        return current_credentials()

    @property
    def presented(self) -> str | None:
        """The bearer token the caller presented, while its call runs — what a token exchange
        acts for; never logged, never on the identity."""
        return current_presented_token()

    def identity_headers(self, bounded_context: str) -> dict[str, str]:
        """The headers a call to the service hosting `bounded_context` carries, so it knows who
        the call acts for — what the identity's provider issues (`credentials_for`); empty when
        nothing is guarded, nobody is calling, or no provider issues any.

        Context: only what a provider issues travels — never the identity's claims, which may
        hold what must not leave the process (a tenant's own credential).

            # acting as user:42, vouched for by a ServiceTokenProvider
            security.identity_headers("sales")
                ->  {"x-sp-service-token": "eyJhbGciOiJIUzI1NiIs…"}
            # nobody calling, or no AccessControl issuing anything  ->  {}

        The `AccessControl` guarding the use case in progress is asked first — it vouched for
        the identity —, then those guarding `bounded_context`, then the rest; one that does not
        know the identity's provider steps aside; the first to issue wins.
        """
        return find_identity_headers(bounded_context)


security: SecurityContext = SecurityContext()
"""The one `SecurityContext` of the process — what every wire and every test uses."""
