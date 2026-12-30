"""Accounts the service manages itself — never a user table nor a login screen: the project stores
its accounts as entities of its own, and these pieces hash, lock, link and issue.

    from sincpro_framework.plugins.auth.accounts import LoginAttempts, PasswordHasher, TokenIssuer

| Job | Pieces |
|---|---|
| passwords | `PasswordHasher` (scrypt, argon2id with `[argon2]`, legacy migration), `ScryptCost` |
| guessing | `LoginAttempts` — a username locked after too many failures |
| HTTP Basic | `BasicProvider` over a `CredentialVerifier` — the project's accounts, or `HashedCredentials` |
| a link sent by email | `OneTimeTokens`, `OneTimeTokenRecord` |
| a second factor | `Totp` (RFC 6238), `TotpAlgorithm` |
| tokens of its own | `TokenIssuer`, `IssuedTokens`, `SigningKeys`; refresh tokens in `RefreshTokens` (`KeyValueRefreshTokens`, `InMemoryRefreshTokens`; `DatabaseRefreshTokens` in `data_layer.orm`); what one used again gets, `WhenReused`; how long a session lives, `SessionLifetime`; what it holds on the server, `SessionAttributes` (`KeyValueSessionAttributes`, `InMemorySessionAttributes`) |

`auth.server.JwtProvider.for_token_issuer(issuer)` verifies what a `TokenIssuer` issued, by its `trusted_issuer()`.
"""

from sincpro_framework.plugins.auth.accounts.adapters.password_hasher import (
    HashScheme,
    PasswordHasher,
    ScryptCost,
)
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
    KeyValueRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.session_attributes import (
    InMemorySessionAttributes,
    KeyValueSessionAttributes,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.accounts.domain.credential_verifier import (
    CredentialVerifier,
)
from sincpro_framework.plugins.auth.accounts.domain.events import (
    AccountLocked,
    AccountUnlocked,
    OneTimeTokenIssued,
    OneTimeTokenRedeemed,
    RefreshTokenReused,
    SignedIn,
    SignedOut,
    SignedOutEverywhere,
    TenantSwitched,
)
from sincpro_framework.plugins.auth.accounts.domain.refresh_tokens import (
    RefreshRecord,
    RefreshTokens,
    WhenReused,
)
from sincpro_framework.plugins.auth.accounts.domain.sessions import (
    SessionAttributes,
    SessionLifetime,
    TenantMemberships,
)
from sincpro_framework.plugins.auth.accounts.services.http_basic import (
    BasicProvider,
    HashedCredentials,
)
from sincpro_framework.plugins.auth.accounts.services.login_attempts import LoginAttempts
from sincpro_framework.plugins.auth.accounts.services.one_time_tokens import (
    OneTimeTokenRecord,
    OneTimeTokens,
)
from sincpro_framework.plugins.auth.accounts.services.token_issuer import (
    IssuedTokens,
    SessionAttributesResolver,
    TokenIssuer,
)
from sincpro_framework.plugins.auth.accounts.services.totp import Totp, TotpAlgorithm

__all__ = [
    "AccountLocked",
    "AccountUnlocked",
    "BasicProvider",
    "CredentialVerifier",
    "HashScheme",
    "HashedCredentials",
    "InMemoryRefreshTokens",
    "InMemorySessionAttributes",
    "IssuedTokens",
    "KeyValueRefreshTokens",
    "KeyValueSessionAttributes",
    "LoginAttempts",
    "OneTimeTokenIssued",
    "OneTimeTokenRecord",
    "OneTimeTokenRedeemed",
    "OneTimeTokens",
    "PasswordHasher",
    "RefreshRecord",
    "RefreshTokenReused",
    "RefreshTokens",
    "ScryptCost",
    "SessionAttributes",
    "SessionAttributesResolver",
    "SessionLifetime",
    "SignedIn",
    "SignedOut",
    "SignedOutEverywhere",
    "SigningKeys",
    "TenantMemberships",
    "TenantSwitched",
    "TokenIssuer",
    "Totp",
    "TotpAlgorithm",
    "WhenReused",
]
