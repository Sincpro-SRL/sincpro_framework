"""What arrives, verified — the providers an `AccessControl` asks who is calling.

    from sincpro_framework.plugins.auth import ClaimMapping

    auth = AccessControl[P](providers=[
        JwtProvider.from_issuer(KEYCLOAK, audience="billing", mapping=ClaimMapping.keycloak()),
        ApiKeyProvider(keys),                     # integrations
        ServiceTokenProvider("billing", secrets), # this platform's own services
    ])

| Arrives | Provider |
|---|---|
| a bearer JWT of Keycloak, Entra, Google — several issuers | `JwtProvider` over a `TrustedIssuer`, `ClaimMapping` and keys by `Jwks` (here) or `PublicKeys` / `SharedSecrets` (`sincpro_framework.plugins.auth`) |
| an opaque token (RFC 7662) | `IntrospectionProvider` |
| a token bound to a key (RFC 9449) or a certificate (RFC 8705) | `DpopProofs`, `CertificateProvider`; one nothing verifies here, `WhenUnproven` |
| an API key | `ApiKeyProvider`, `ApiKey`, `ApiKeyStore`, `InMemoryApiKeys` |
| a call from another service of this platform | `ServiceTokenProvider` |
| a webhook signed with HMAC | `SignatureProvider` |
| a static token (a test, a script) | `StaticProvider` |
| a decision taken elsewhere (AuthZEN, OPA, OpenFGA) | `PolicyEngineProvider`, `PolicyEngine` and its engines |

`ResolvingProvider(provider, *resolvers)` gives a provider of the project's the resolvers the shipped ones
take (`resolvers=`): roles to permissions (`auth.grants`), a tenant's own. `ProtectedResource`
says what this service is, for a client to discover (RFC 9728). HTTP Basic against accounts of the
service's own is `auth.accounts.BasicProvider`.

Context: `Jwks`, `DpopProofs` and `CertificateProvider` need the `[jwt]` extra and
are imported when first asked for.
"""

from sincpro_framework.plugins.auth.server.domain.authorization_server.authorization import (
    AuthorizationCode,
    AuthorizationRequest,
    CodeChallengeMethod,
    PendingAuthorization,
    PkcePolicy,
)
from sincpro_framework.plugins.auth.server.domain.authorization_server.clients import (
    ClientAuthMethod,
    ClientRegistry,
    GrantType,
    OAuthClient,
)
from sincpro_framework.plugins.auth.server.domain.authorization_server.endpoints import (
    AuthorizationServerEndpoint,
)
from sincpro_framework.plugins.auth.server.domain.resource_server.api_keys import (
    ApiKey,
    ApiKeyStore,
)
from sincpro_framework.plugins.auth.server.domain.resource_server.policy import PolicyEngine
from sincpro_framework.plugins.auth.server.domain.resource_server.protected_resource import (
    ProtectedResource,
)
from sincpro_framework.plugins.auth.server.domain.resource_server.token_binding import (
    WhenUnproven,
)
from sincpro_framework.plugins.auth.server.entrypoint.authorization_server import (
    AuthorizationServer,
)

__all__ = [
    "ApiKey",
    "ApiKeyStore",
    "AuthorizationCode",
    "AuthorizationRequest",
    "AuthorizationServer",
    "AuthorizationServerEndpoint",
    "ClientAuthMethod",
    "ClientRegistry",
    "CodeChallengeMethod",
    "GrantType",
    "OAuthClient",
    "PendingAuthorization",
    "PkcePolicy",
    "PolicyEngine",
    "ProtectedResource",
    "WhenUnproven",
]
