"""What goes out — the credentials this service presents when it calls another, renewed before
they lapse and shared by every replica.

    from sincpro_framework.plugins.auth.client import OutgoingRequest, call_with_credentials

    bank = ClientCredentials(client_id="billing", client_secret=secret, issuer="https://auth.bank.bo")
    call_with_credentials(bank, OutgoingRequest(url="https://api.bank.bo/qr"), send)

| Presents | Source |
|---|---|
| a fixed token, an API key, HTTP Basic | `StaticToken`, `ApiKeyHeader`, `BasicCredentials` |
| its own client credentials (RFC 6749 §4.4, RFC 8707) | `ClientCredentials`, cached in a `TokenCache` |
| a credential of each tenant, never another's | `TenantTokenSources` |
| the caller's token, exchanged for the next service (RFC 8693) | `TokenExchange`, `OutboundCredentialsProvider` |
| a user's grant stored and refreshed | `RefreshTokenSource`, `OAuthGrantStore` (`InMemoryOAuthGrants`, `KeyValueOAuthGrants`) |
| a device's authorization (RFC 8628) | `DeviceAuthorization`, `DeviceAuthorizationPrompt` |
| a signed request, a DPoP proof | `RequestSigner`, `DpopProver` |
| a project's own grant, cached | a subclass of `CachedTokenSource` |

Every source is a `TokenSource`. How this service authenticates to a token endpoint —
`ClientSecretBasic`, `ClientSecretPost`, `ClientSecretJwt`, `PrivateKeyJwt`, `PublicClient` — is
the root's `ClientAuthentication` port; an `auth.server.IntrospectionProvider` takes them too, the
server asking the authorization server as its client. `call_with_credentials`
retries once on a 401 with a fresh credential; `requests_auth` and `httpx_auth` are the same for
those libraries.

Context: `PrivateKeyJwt`, `DpopProver` and `AesGcmEncryptor` need the `[jwt]` extra and are imported
when first asked for.
"""

from sincpro_framework.plugins.auth.client.domain.outbound import (
    Encryptor,
    OAuthGrant,
    OAuthGrantStore,
    OutgoingRequest,
    TokenSource,
)
from sincpro_framework.plugins.auth.client.domain.token_response import (
    TokenResponse,
    TokenType,
    TokenTypeIdentifier,
)
from sincpro_framework.plugins.auth.client.entrypoint.authenticated_call import (
    call_with_credentials,
    httpx_auth,
    requests_auth,
)

__all__ = [
    "OAuthGrant",
    "OAuthGrantStore",
    "OutgoingRequest",
    "Encryptor",
    "TokenResponse",
    "TokenSource",
    "TokenType",
    "TokenTypeIdentifier",
    "call_with_credentials",
    "httpx_auth",
    "requests_auth",
]
