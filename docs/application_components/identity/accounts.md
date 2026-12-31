# Accounts of the service

When an application has users of its own, with a password, a link by mail or a code of the phone, somebody has
to hash, lock, sign and renew. These pieces do that and nothing else. The user stays an entity of the project,
in a table of the project and with its own screens.

## The problem: two thousand members

An association has two thousand members who pay their dues on its page. They are nobody's employees, and an
identity provider for them is one more system to pay for and to run. So the application stores their passwords,
and it works, until one of these happens:

- A copy of the table gets out. A password hashed with something fast is read in one night.
- Somebody tries the thousand most common passwords against each member.
- The page answers *there is no such member*, and now they know who is one.
- A member changes the password because somebody else has it. The other one goes on inside, with the token they
  already had.

## The engineering concept

- A password is stored as a **slow hash** with a salt of its own. The
  [guide of OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) says which
  ones, and how slow.
- A sign-in that fails [says one thing](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html),
  whatever failed, and guessing has a limit.
- The client has two tokens. The one of each call ends in minutes, and the
  [refresh token](https://www.rfc-editor.org/rfc/rfc6749) gets another. It is
  [changed in each use](https://www.rfc-editor.org/rfc/rfc9700), so one that arrives twice says that two have it.
- A second factor is a [code that changes every 30 seconds](https://www.rfc-editor.org/rfc/rfc6238), worked out
  from a secret that only the phone and the service have.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| An identity provider: [Keycloak](https://www.keycloak.org/documentation), [Auth0](https://auth0.com/docs) | It has the users, the screens and the tokens | The right one for employees, and for one sign-in over many applications. It is one more system. With it, a service only [reads its tokens](authentication.md) |
| The user of the framework, as [Django's](https://docs.djangoproject.com/en/stable/topics/auth/passwords/) | A table, forms and the hash, ready | It works on the first day. The user is the framework's, and it is extended |
| By hand, with a library of hashes | What the project needs | The hash is the easy part. The time a wrong name takes, the lock and the second use of a token are what is forgotten |

## How Sincpro does it, and why

- **The user is the project's.** There is no table of users, no screen and no form here. A sign-in is a use
  case that uses these pieces.
- **A name that nobody has takes as long as a wrong password**, and is answered the same.
- **One attempt at a time for each name, and five in all.** A thousand at once are not a thousand guesses: each
  one waits for its turn, and the lock counts them.
- **The token of each call lasts ten minutes, and the session behind it, weeks.** Ending the session ends all
  its tokens at once, on every replica.
- **What a session works on is said by the service, not by its token.** A person who changes company goes on
  with the token they have.
- **The keys change with nobody signing in again.** The new one signs and both are accepted.

```mermaid
sequenceDiagram
    participant Person
    participant Case as SignIn, a use case of the project
    participant Issuer as TokenIssuer
    Person->>Case: name and password
    Case->>Case: is it locked? is the hash right?
    Case->>Issuer: issue(identity)
    Issuer-->>Person: a token for 10 minutes, and one to renew it
    Person->>Issuer: refresh(token), when it ends
    Issuer-->>Person: two new ones, of the same session
    Person->>Issuer: revoke(token): signs out
    Note over Issuer: every token of the session ends now
```

## Executable example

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

from sincpro_framework import DataTransferObject, Feature, BoundedContext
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
members = BoundedContext("members-login", log_after_execution=False)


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

The one before arrives again when two clients share a credential, when a client lost the answer, or when
somebody stole it: the service sees the same thing. `when_reused` says what it gets.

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

### What a session holds, and the tenant it works in

A person who works in several companies signs in once and chooses as they go. The client is not always of the
service: an MCP connector renews its token by itself and never says which company. So the service moves the
session, and the token the client already has follows it.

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

### Changing the signing keys

```python
from sincpro_framework.plugins.auth.common.adapters.jose_keys import PrivateKey

shared_secret = SigningKeys.hmac({"2026-09": "a token secret of thirty-two bytes!"})
published = SigningKeys.private({"2026-12": PrivateKey.generate("ES256").pem()})
keys = published.accepting(shared_secret)        # signs with the new one, accepts both
```

The issuer is given `keys`, and `accepting` is taken out when the last token of the old one ended. Who verifies
with something of the project's does the same with `KeySources(Jwks(…), SharedSecrets(…))`.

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

## Reference

### The pieces

| Name | What it does |
|---|---|
| `PasswordHasher(scheme, scrypt, legacy)`, in `adapters.password_hasher` | `.hash`, `.verify` and `.needs_rehash`. argon2id with the extra `[argon2]`, scrypt without it. `legacy` reads the hashes of another system, and `needs_rehash` says that they are to be written again at the next sign-in |
| `LoginAttempts(store, max_failures=5, failure_ttl, lock_ttl)` | `with attempts.attempt(name)`: its turn, or `RateLimited` with the time that is left. Fifteen minutes both |
| `OneTimeTokens(store)` | `.issue(purpose, subject, ttl)`, `.redeem(purpose, token)`: a link that works once |
| `Totp(issuer, store)` | `.new_secret()`, `.provisioning_uri(secret, name)` for the code the phone reads, `.verify(secret, code, subject)`: once each |
| `BasicProvider(verifier, attempts)` | A name and a password in each call, for programs. `HashedCredentials` is a few of them, in the configuration |
| `TokenIssuer(issuer, audience, keys, …)` | The tokens of the service, and the sessions behind them |

A `store` that is not given is the one of the [context](../../core/context.md#store-sections).

### `TokenIssuer`

| Operation | |
|---|---|
| `issue(identity, client, assurance)` | A new session: `IssuedTokens`, and `.answer()` is what a client expects |
| `refresh(token, client, tenant)` | A new pair, of the same session |
| `revoke(token)`, `revoke_session(session)`, `revoke_subject(subject)` | One session, by its token or its id; every one of a person |
| `sessions_of(subject)` | Where a person is signed in |
| `switch_tenant(session, subject, tenant)`, `update_session(session, subject, values)` | What a session works on, and what it holds |
| `trusted_issuer()`, `jwks()` | What verifies its tokens: `JwtProvider.for_token_issuer(issuer)` |

| Option | With none given |
|---|---|
| `access_ttl` | 10 minutes |
| `idle_ttl`, `session_ttl` | 14 days with no use, and 30 in all. `lifetime_for(…)`, in a subclass, says it for each client or person |
| `refresh_tokens` | There are none, and the client signs in again. `KeyValueRefreshTokens()` or `DatabaseRefreshTokens(…)` |
| `revocations` | A token lasts until its time, and `revoke…` says that it needs them |
| `session_attributes`, `memberships` | A session holds nothing, and changes no company |
| `reuse_grace` | 10 seconds: the client that lost the answer asks again |
| `publisher` | Nothing is told. With one: `SignedIn`, `SignedOut`, `SignedOutEverywhere`, `RefreshTokenReused`, `TenantSwitched` |

### What a refresh token used again gets

| `when_reused` | The call that brings it | The session |
|---|---|---|
| `WhenReused.ACCEPT`, when nothing is said | A new pair | Goes on for everybody who has it |
| `WhenReused.REFUSE` | 401, once `reuse_grace` passed | Goes on for whoever has the newest token |
| `WhenReused.REVOKE_SESSION` | 401, once `reuse_grace` passed | Ends for everybody. It needs `revocations` |

Two sign-ins are two sessions, and none of these lets one reach the other.

### Moving a session to another company

| How | Who asks | From when |
|---|---|---|
| `switch_tenant(session, subject, tenant)` | The service, in a use case | The next call, with any token of the session |
| `refresh(token, tenant=…)`, or `tenant` in the form of the token endpoint | A client that knows the companies | The same |
| `self.tenancy.switch_session(tenant)`, and the ready-made `SwitchTenant` | A use case of a bus with [tenancy](tenancy.md#switching-tenant) | The same, judged by its catalog too |

- It has to be a company of that person: `PermissionDenied` when it is not, `Unauthenticated` for a session that
  ended or is somebody else's.
- The roles that the sign-in gave are of its own company. In the other one, they are what the
  [roles](grants.md) say.
- `update_session` writes the values it names and leaves the rest. A refresh at the same moment loses none.

The record of the service wins over the token because the other way is to refuse its tokens, so that the client
renews into the other company. The conversation in progress then gets a 401, and each client recovers its own
way. With one record there is one answer for every token and every replica, and it costs a read in each call.
Who checks the signature alone reads the company of the token until it is renewed, ten minutes at most.

## What it does not do

- **It stores no user.** Who they are, whether they are active and what they are called is of the project.
- **It sends no mail and no message.** `OneTimeTokens` gives the token, and a use case sends it.
- **It is no server for the applications of others.** That is the
  [authorization server](authorization-server.md), which uses these same sessions.
- **It decides no permission.** It says who somebody is. What they may do is of [grants](grants.md).
- **The memory of a process is not for a service with replicas.** `InMemoryRefreshTokens` and
  `InMemoryRevocations` are for a test.

[Token issuer](../../../sincpro_framework/plugins/auth/accounts/entrypoint/token_issuer.py) ·
[Tests](../../../tests/plugins/auth/test_token_issuer.py) ·
[Passwords, links and codes](../../../tests/plugins/auth/test_accounts.py) ·
[Sessions and companies](../../../tests/plugins/auth/test_session_tenants_and_logout.py) ·
[Sessions with no token](sessions.md)
