"""Accounts the service manages itself — never a user table nor a login screen: the project stores
its accounts as entities of its own, and these pieces hash, lock, link and issue.

    from sincpro_framework.plugins.auth.accounts import LoginAttempts, TokenIssuer

| Job | Pieces |
|---|---|
| passwords | `PasswordHasher` of `adapters.password_hasher` (scrypt, argon2id with `[argon2]`, the hashes of another system) |
| guessing | `LoginAttempts` — a username locked after too many failures |
| HTTP Basic | `BasicProvider` over a `CredentialVerifier` — the project's accounts, or `HashedCredentials` |
| a link sent by email | `OneTimeTokens`, `OneTimeTokenRecord` |
| a second factor | `Totp` (RFC 6238), `TotpAlgorithm` |
| tokens of its own | `TokenIssuer`, `IssuedTokens`; what one used again gets, `WhenReused`; how long a session lives, `SessionLifetime` |
| the ports of it | `RefreshTokens` and `SessionAttributes` |

The adapters are in `auth.accounts.adapters`, each in its file: `password_hasher`, `signing_keys`,
`refresh_tokens` and `database_refresh_tokens`, `session_attributes`.

`JwtProvider.for_token_issuer(issuer)` verifies what a `TokenIssuer` issued, by its `trusted_issuer()`.
"""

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
from sincpro_framework.plugins.auth.accounts.entrypoint.http_basic import (
    BasicProvider,
    HashedCredentials,
)
from sincpro_framework.plugins.auth.accounts.entrypoint.login_attempts import LoginAttempts
from sincpro_framework.plugins.auth.accounts.entrypoint.one_time_tokens import (
    OneTimeTokenRecord,
    OneTimeTokens,
)
from sincpro_framework.plugins.auth.accounts.entrypoint.token_issuer import (
    IssuedTokens,
    SessionAttributesResolver,
    TokenIssuer,
)
from sincpro_framework.plugins.auth.accounts.entrypoint.totp import Totp, TotpAlgorithm

__all__ = [
    "AccountLocked",
    "AccountUnlocked",
    "BasicProvider",
    "CredentialVerifier",
    "HashedCredentials",
    "IssuedTokens",
    "LoginAttempts",
    "OneTimeTokenIssued",
    "OneTimeTokenRecord",
    "OneTimeTokenRedeemed",
    "OneTimeTokens",
    "RefreshRecord",
    "RefreshTokenReused",
    "RefreshTokens",
    "SessionAttributes",
    "SessionAttributesResolver",
    "SessionLifetime",
    "SignedIn",
    "SignedOut",
    "SignedOutEverywhere",
    "TenantMemberships",
    "TenantSwitched",
    "TokenIssuer",
    "Totp",
    "TotpAlgorithm",
    "WhenReused",
]
