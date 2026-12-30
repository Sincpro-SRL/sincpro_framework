"""What arrives, verified — the providers an `AccessControl` asks who is calling.

    from sincpro_framework.plugins.auth import ClaimMapping
    from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider

    auth = AccessControl[P](providers=[
        JwtProvider.from_issuer(KEYCLOAK, audience="billing", mapping=ClaimMapping.keycloak()),
        ApiKeyProvider(keys),                     # integrations
        ServiceTokenProvider("billing", secrets), # this platform's own services
    ])

Here: the authorization server (`AuthorizationServer`), what this service is for a client to discover
(`ProtectedResource`, RFC 9728), and the ports a project implements (`ApiKeyStore`, `ClientRegistry`,
`PolicyEngine`). Each provider is an adapter, imported from its file in `auth.server.adapters`:

| Arrives | Provider | File |
|---|---|---|
| a bearer JWT of Keycloak, Entra, Google — several issuers | `JwtProvider` over a `TrustedIssuer`, a `ClaimMapping` and the keys of the issuer (`Jwks`) | `jwt_provider`, `jwks` |
| an opaque token (RFC 7662) | `IntrospectionProvider` | `introspection` |
| a token bound to a key (RFC 9449) or a certificate (RFC 8705) | `DpopProofs`, `CertificateProvider`; one nothing verifies here, `WhenUnproven` | `dpop_proofs`, `certificates` |
| an API key | `ApiKeyProvider` over an `ApiKeyStore` | `api_keys`, `database_api_keys` |
| a call from another service of this platform | `ServiceTokenProvider` | `service_tokens` |
| a webhook signed with HMAC | `SignatureProvider` | `webhook_signatures` |
| a static token (a test, a script) | `StaticProvider` | `static_tokens` |
| a decision taken elsewhere (AuthZEN, OPA, OpenFGA) | `PolicyEngineProvider` over a `PolicyEngine` | `policy_engine_provider`, `policy_engines` |

`ResolvingProvider(provider, *resolvers)` (`resolving_provider`) gives a provider of the project's the
resolvers the shipped ones take (`resolvers=`): roles to permissions (`auth.grants`), a tenant's own.
HTTP Basic against accounts of the service's own is `auth.accounts.BasicProvider`.

Context: `jwks`, `dpop_proofs` and `certificates` need the `[jwt]` extra.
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
