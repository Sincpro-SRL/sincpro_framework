"""What goes out — the credentials this service presents when it calls another, renewed before
they lapse and shared by every replica.

    from sincpro_framework.plugins.auth.client import OutgoingRequest, call_with_credentials
    from sincpro_framework.plugins.auth.client.adapters.client_credentials import ClientCredentials

    bank = ClientCredentials(client_id="billing", client_secret=secret, issuer="https://auth.bank.bo")
    call_with_credentials(bank, OutgoingRequest(url="https://api.bank.bo/qr"), send)

Every source is a `TokenSource`, and an adapter: it is imported from its file in
`auth.client.adapters`.

| Presents | Source | File |
|---|---|---|
| a fixed token, an API key, HTTP Basic | `StaticToken`, `ApiKeyHeader`, `BasicCredentials` | `static_credentials` |
| its own client credentials (RFC 6749 §4.4, RFC 8707) | `ClientCredentials`, cached in a `TokenCache` | `client_credentials`, `token_cache` |
| a credential of each tenant, never another's | `TenantTokenSources` | `tenant_token_sources` |
| the caller's token, exchanged for the next service (RFC 8693) | `TokenExchange`, `OutboundCredentialsProvider` | `token_exchange`, `outbound_provider` |
| a user's grant stored and refreshed | `RefreshTokenSource` over an `OAuthGrantStore` | `refresh_token_source`, `oauth_grant_store` |
| a device's authorization (RFC 8628) | `DeviceAuthorization` | `device_authorization` |
| a signed request, a DPoP proof | `RequestSigner`, `DpopProver` | `request_signer`, `dpop_prover` |
| a project's own grant, cached | a subclass of `CachedTokenSource` | `cached_token_source` |

How this service authenticates to a token endpoint —
`ClientSecretBasic`, `ClientSecretPost`, `ClientSecretJwt`, `PrivateKeyJwt`, `PublicClient` — is
the root's `ClientAuthentication` port (`client_authentication`, `private_key_jwt`); an
`IntrospectionProvider` takes them too, the server asking the authorization server as its client. `call_with_credentials`
retries once on a 401 with a fresh credential; `requests_auth` and `httpx_auth` are the same for
those libraries.

Context: `private_key_jwt`, `dpop_prover` and `aes_gcm_encryptor` need the `[jwt]` extra.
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
