# Accounts owned by the service

Choose this surface when the application keeps its own account records and issues or manages its own credentials. The host composes the required stores and providers and exposes the lifecycle operations it owns.

## Who owns the account lifecycle?

Account provisioning, credential verification and permission checks answer different questions. A host that keeps accounts locally takes responsibility for their lifecycle. In a deployment that delegates sign-in, the external identity still needs a mapping to the local actor and its permissions. Choose the ownership model before composing providers.

Account enablement, credential expiry, refresh, session termination and revocation are separate state transitions. Verify persistence and revocation behavior across replicas before depending on a local example for a deployment.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Passwords

```python
from sincpro_framework.plugins.auth.accounts.adapters.password_hasher import (
    HashScheme,
    PasswordHasher,
    ScryptCost,
)

hasher = PasswordHasher(scheme=HashScheme.SCRYPT, scrypt=ScryptCost(ln=12))   # ln=15 in production
stored = hasher.hash("correct horse battery")
assert stored.startswith("$scrypt$ln=12,r=8,p=1$")
assert hasher.verify(stored, "correct horse battery")
assert not hasher.verify(None, "correct horse battery")    # a username nobody holds: as slow, False
assert PasswordHasher(scheme=HashScheme.SCRYPT).needs_rehash(stored)      # the cost rose: rehash on login
```

### Locking guessed accounts

```python
from datetime import timedelta

from sincpro_framework.plugins.auth import Unauthenticated
from sincpro_framework.plugins.auth.accounts import LoginAttempts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.infrastructure.rate_limiter import RateLimited

attempts = LoginAttempts(InMemoryKeyValue(), max_failures=3, lock_ttl=timedelta(minutes=15))
for _ in range(3):
    try:
        with attempts.attempt("ana@example.com"):            # its turn: one attempt at a time
            raise Unauthenticated("wrong username or password")
    except Unauthenticated:
        pass
try:
    with attempts.attempt("ana@example.com"):
        pass                                                # never runs: the account is locked
except RateLimited as locked:
    assert locked.retry_after <= timedelta(minutes=15)      # 429 with Retry-After, on every wire
assert attempts.locked_for("ana@example.com") is not None    # what a screen shows
assert attempts.unlock("ana@example.com")                    # an admin lifts it: AccountUnlocked
assert attempts.locked_for("ana@example.com") is None        # and the count starts over
assert not attempts.unlock("ana@example.com")                # nothing locked, nothing published
```

### A login use case

```python
from dataclasses import dataclass

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.plugins.auth import AccessControl, Identity, Permission, Unauthenticated


@dataclass
class Account:                      # the project's own entity, in its own table
    username: str
    password_hash: str
    active: bool = True


class MembersPermission(Permission):
    PAY_DUES = "members.dues.pay"


accounts = {"ana": Account("ana", hasher.hash("a long passphrase"))}
members_auth = AccessControl[MembersPermission]()
members = UseFramework("members-login", log_after_execution=False)


class CommandSignIn(DataTransferObject):
    username: str
    password: str


class SignedIn(DataTransferObject):
    subject: str


@members.feature(CommandSignIn)
class SignIn(Feature):                                              # declares nothing: open
    def execute(self, dto: CommandSignIn) -> SignedIn:
        with attempts.attempt(dto.username):                        # locked: refused, no hash
            account = accounts.get(dto.username)
            good = hasher.verify(account.password_hash if account else None, dto.password)
            if not good or account is None or not account.active:
                raise Unauthenticated("wrong username or password")  # one answer, whatever failed
        if hasher.needs_rehash(account.password_hash):
            account.password_hash = hasher.hash(dto.password)
        return SignedIn(subject=f"user:{account.username}")


members_auth.on(members)
assert members(CommandSignIn(username="ana", password="a long passphrase"), SignedIn).subject == "user:ana"
```

### Issuing tokens

```python
from sincpro_framework.plugins.auth import AccessControl, Assurance, Credentials
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.accounts import TokenIssuer
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider

sessions = TokenIssuer(
    "https://example.com",
    audience="portal",
    keys=SigningKeys.hmac({"2026-09": "a token secret of thirty-two bytes!"}),   # a Secret
    refresh_tokens=InMemoryRefreshTokens(),   # KeyValueRefreshTokens() / DatabaseRefreshTokens
    revocations=InMemoryRevocations(),        # KeyValueRevocations()
)
tokens = sessions.issue(Identity.user("user:ana", tenant="acme"),
                        assurance=Assurance(methods=frozenset({"pwd"})))
answer = tokens.answer()                      # what the sign-in use case returns
assert set(answer) == {"access_token", "token_type", "expires_in", "refresh_token"}

session_auth = AccessControl[MembersPermission](providers=[JwtProvider.for_token_issuer(sessions)])
caller = Credentials(transport="http", headers={"authorization": f"Bearer {answer['access_token']}"})
assert session_auth.authenticate(caller).subject == "user:ana"

renewed = sessions.refresh(answer["refresh_token"])          # a new pair, of the same session
sessions.revoke(renewed.access_token.get_secret_value())      # a logout: at once
try:
    session_auth.authenticate(Credentials(transport="http", headers={
        "authorization": f"Bearer {renewed.access_token.get_secret_value()}"}))
except Unauthenticated as refused:
    assert refused.reason == "session revoked"
```

### A refresh token used again

Each refresh answers a new refresh token. The one before arrives again when two clients share a
credential, when a client lost the answer, or when somebody stole it: the server sees the same
thing. `when_reused` says what it gets.

```python
from sincpro_framework.plugins.auth.accounts import WhenReused

signed_in = sessions.issue(Identity.user("user:ana", tenant="acme"))
shared = signed_in.refresh_token.get_secret_value()
first_client, second_client = sessions.refresh(shared), sessions.refresh(shared)
assert first_client.session == second_client.session         # both go on, on one session


class ByClient(TokenIssuer):                                 # one rule per client or tenant
    def when_reused_for(self, identity, client):
        return WhenReused.REVOKE_SESSION if client == "portal-web" else self.when_reused


strict = ByClient(
    "https://example.com",
    audience="portal",
    keys=SigningKeys.hmac({"2026-09": "a token secret of thirty-two bytes!"}),
    refresh_tokens=InMemoryRefreshTokens(),
    revocations=InMemoryRevocations(),                       # where a session is ended
    reuse_grace=timedelta(0),                                # 10 seconds when not given
)
browser = strict.issue(Identity.user("user:ana"), client="portal-web")
stolen = browser.refresh_token.get_secret_value()
strict.refresh(stolen, client="portal-web")
try:
    strict.refresh(stolen, client="portal-web")
except Unauthenticated as refused:
    assert refused.reason == "refresh token reused: the session was revoked"
```

| `when_reused` | The call that brings it | The session |
|---|---|---|
| `WhenReused.ACCEPT`, when nothing is said | a new pair | goes on for everybody who has it |
| `WhenReused.REFUSE` | 401, once `reuse_grace` passed | goes on for whoever has the newest token |
| `WhenReused.REVOKE_SESSION` | 401, once `reuse_grace` passed | ends for everybody; needs `revocations=` |

- Two sign-ins are two sessions. None of these options lets one reach the other.
- A token refused is told to `publisher=` as `RefreshTokenReused`, with `session_revoked`.
- To end sessions on purpose there is `revoke`, `revoke_session` and `revoke_subject`.

### Changing the signing keys

```python
from sincpro_framework.plugins.auth.common.adapters.jose_keys import PrivateKey

shared_secret = SigningKeys.hmac({"2026-09": "a token secret of thirty-two bytes!"})
published = SigningKeys.private({"2026-12": PrivateKey.generate("ES256").pem()})
keys = published.accepting(shared_secret)        # signs with the new one, accepts both
```

Give `keys` to the issuer and nobody signs in again. Drop `accepting` once the last token of the
old key expired. A verifier of the project's own does the same with
`KeySources(Jwks(...), SharedSecrets(...))`.

### What a session holds, and the tenant it works in

A person who works in several companies signs in once and chooses the company as they go. The
client is not always the service's own: an MCP connector or a third-party app refreshes its token
by itself and never says which company. So the server moves the session, and the token the client
already has follows it.

```python
from sincpro_framework.plugins.auth.accounts.adapters.session_attributes import (
    InMemorySessionAttributes,
)


class Companies:                                             # or `tenancy.memberships`
    def tenants_of(self, subject: str) -> dict[str, None]:
        return {"acme": None, "globex": None}


platform = TokenIssuer(
    "https://platform.example",
    audience="platform",
    keys=SigningKeys.hmac({"2026-12": "a token secret of thirty-two bytes!"}),
    refresh_tokens=InMemoryRefreshTokens(),
    revocations=InMemoryRevocations(),
    session_attributes=InMemorySessionAttributes(),          # KeyValueSessionAttributes()
    memberships=Companies(),
)
verified = JwtProvider.for_token_issuer(platform)
ana = Identity.user("user:ana", tenant="acme").model_copy(update={"claims": {"plan": "free"}})
opened = platform.issue(ana)
same_token = Credentials(transport="http", headers={
    "authorization": f"Bearer {opened.access_token.get_secret_value()}"})
assert verified.authenticate(same_token).tenant == "acme"

platform.switch_tenant(opened.session, "user:ana", "globex")       # security.identity.session
assert verified.authenticate(same_token).tenant == "globex"        # the next call, same token

platform.update_session(opened.session, "user:ana", {"plan": "pro"})
assert verified.authenticate(same_token).claims["plan"] == "pro"

refreshed = platform.refresh(opened.refresh_token.get_secret_value())     # names no tenant
assert platform.sessions_of("user:ana")[0].tenant == "globex"
```

| To move a session | Who asks | When it holds |
|---|---|---|
| `switch_tenant(session, subject, tenant)` | the server, from a use case | the next call, with any token of the session |
| `refresh(token, tenant=...)`, `tenant` on the token endpoint's form | a client that knows the companies | the same |
| `self.tenancy.switch_session(tenant)`, the built-in `SwitchTenant` | a use case on a bus with [tenancy](tenancy.md#switching-tenant) | the same, judged by the catalog too |

- The tenant must be one the subject is a member of: `PermissionDenied` otherwise. A session that
  ended, or is someone else's, is `Unauthenticated`. Neither changes anything.
- Roles and permissions the sign-in gave hold in its own tenant only. In the new one they are what
  the resolvers answer. Guard the use case with `auth.assurance` when a company asks for a second
  factor.
- `claims` of the identity signed in are what the session holds on the server; no token carries
  them. A resolver of the project's own runs after they are read, in the active tenant: that is
  where one credential per company is picked.
- `update_session` writes the attributes named and leaves the others. A refresh at the same time
  extends the session and writes none of them, so neither change is lost.
- `TenantSwitched` is told with both tenants.

**Why the server's record wins over the token.** The other way is to refuse the session's access
tokens so the client refreshes into the new tenant. The conversation in progress then gets a 401,
and how it recovers is up to each client; a second conversation on the same session goes on in the
old tenant until its own token is refused. With one record there is one answer, for every token
and every replica, at the cost of the read that brings the attributes back. A service that checks
the signature alone, without this store, reads the tenant the token names until it is refreshed —
`access_ttl`, ten minutes by default.

### Links that work once, and a second factor

```python
from sincpro_framework.plugins.auth.accounts import OneTimeTokens, Totp

links = OneTimeTokens(InMemoryKeyValue())                  # the context's store in production
reset = links.issue("password-reset", "user:ana", ttl=timedelta(minutes=30))
# … emailed as https://example.com/reset?token=<reset> …
assert links.redeem("password-reset", reset).subject == "user:ana"

totp = Totp(issuer="Acme", store=InMemoryKeyValue())     # the context's store in production
secret = totp.new_secret()                                 # stored encrypted with the account
uri = totp.provisioning_uri(secret, "ana")            # the QR code the app scans
assert totp.verify(secret, totp.current_code(secret), "user:ana")
assert not totp.verify(secret, totp.current_code(secret), "user:ana")   # once only
```

### HTTP Basic: service accounts

```python
import base64

from sincpro_framework.plugins.auth import Credentials
from sincpro_framework.plugins.auth.accounts import BasicProvider, HashedCredentials

service_accounts = HashedCredentials(
    {"reports": (hasher.hash("reports secret"), Identity.service("reports"))}, hasher
)
basic = BasicProvider(service_accounts, attempts=LoginAttempts(InMemoryKeyValue()))
pair = base64.b64encode(b"reports:reports secret").decode()
assert basic.authenticate(
    Credentials(transport="http", headers={"authorization": f"Basic {pair}"})
).subject == "service:reports"
```

### On the project's database

```python
from sqlalchemy import MetaData

from sincpro_framework.plugins.auth.common.adapters.revocations import KeyValueRevocations
from sincpro_framework.data_layer.orm import Database, DatabaseKeyValue, template_table
from sincpro_framework.plugins.auth.accounts.adapters.database_refresh_tokens import (
    DatabaseRefreshTokens,
    refresh_token_table,
)

auth_metadata = MetaData()
key_values = template_table.key_value_table("auth_key_value", auth_metadata)
refresh_table = refresh_token_table("refresh_token", auth_metadata)
database = Database("sqlite://")
auth_metadata.create_all(database.engine)          # a real project runs its migrations

on_database = TokenIssuer(
    "https://example.com",
    audience="portal",
    keys=SigningKeys.hmac({"2026-09": "a token secret of thirty-two bytes!"}),
    refresh_tokens=DatabaseRefreshTokens(database, refresh_table),
    revocations=KeyValueRevocations(DatabaseKeyValue(database, key_values)),
)
assert on_database.issue(Identity.user("user:ana")).refresh_token is not None
assert DatabaseKeyValue(database, key_values).sweep_expired() == 0   # what a cron runs
```
