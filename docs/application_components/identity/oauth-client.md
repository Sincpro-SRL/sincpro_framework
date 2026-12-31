# Credentials for the calls a service makes

When a service calls the bank, the bank asks who it is. A `TokenSource` answers: it gets the credential, renews
it before it ends, shares it between the replicas and puts it in each request. The code that makes the call
does not know where it came from.

## The problem: the token that ends in the middle of the night

Billing charges through a bank that gives a token for an hour. It is asked for in each call, and the bank
complains of a thousand tokens a day. It is stored in a variable, and each replica has its own; at three in
the morning one ends, and the charges of that hour fail. Somebody writes a loop that renews it, and then the
bank changes the token before its time.

Then a second company arrives, with its own account at the bank. The first bug that is found is an invoice of
one company signed with the token of the other.

## The engineering concept

[OAuth 2.0](https://www.rfc-editor.org/rfc/rfc6749) gives a program a token that ends, in place of a password
that does not. What changes from one case to another is **who the token is of**:

- **Of the service itself**: client credentials (section 4.4 of the same RFC).
- **Of the person who is calling now**, to go on to the next service as them:
  [token exchange](https://www.rfc-editor.org/rfc/rfc8693).
- **Of somebody who said yes once** and is not there any more: a refresh token.
- **Of somebody in front of a machine with no browser**: they
  [accept on their phone](https://www.rfc-editor.org/rfc/rfc8628), with a code that the machine shows.

It is the opposite of [authentication](authentication.md), which is about who calls *this* service. The two
are apart: what a caller gave to enter is not what the bank accepts.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| The token in the configuration | An API key in a secret | Right for what does not end. With one that does, somebody renews it by hand |
| A library of the client, as [Authlib](https://authlib.org) | It gets the token and renews it | It does it for one process. With replicas each one renews on its own, and a server that changes the refresh token takes it for a theft |
| The SDK of each provider | Its own class, with its own way to renew | Easy to begin with. Each one is learned, and tested, apart |
| The mesh of the network | A proxy adds the credential | The code does nothing. It does not know which person or company the call is for |

## How Sincpro does it, and why

- **One port, many sources.** A fixed key, a client of OAuth and a token of the caller are all a
  `TokenSource`. Changing one for another is a line where the context is composed.
- **It is asked for once.** One thread asks and the others wait for its answer. With the
  [store of the context](../../core/context.md#store-sections) shared, one replica asks for all of them.
- **It is renewed before it ends**, not when it fails. If the bank refuses it all the same, it is asked for once
  more and the call is repeated: once.
- **A refresh token is spent by one replica at a time**, under a [lease](../reliability/leases.md). Many servers
  give a new one each time, and take the second use of the old one for a theft: they cancel everything.
- **A company without its credential has none.** It is an error, never the token of another one.
- **A secret is not shown.** It is in no log and no `repr`, and `AesGcmEncryptor` hides it from who reads the
  store.

```mermaid
sequenceDiagram
    participant Case as A use case
    participant Source as TokenSource
    participant Store as Store of the context
    participant Server as Who gives the tokens
    participant Bank
    Case->>Source: headers for this request
    Source->>Store: is there one that still lasts?
    Store-->>Source: no
    Source->>Server: one replica asks, the others wait
    Server-->>Source: a token, for an hour
    Source->>Store: for everybody, until a little before the hour
    Case->>Bank: the request, with it
    Bank-->>Case: 401
    Case->>Source: another one
    Case->>Bank: the same request, once more
```

## Executable example

### What does not end

```python
from sincpro_framework.plugins.auth.client import OutgoingRequest
from sincpro_framework.plugins.auth.client.adapters.static_credentials import (
    ApiKeyHeader,
    BasicCredentials,
    StaticToken,
)

declare = OutgoingRequest(url="https://api.tax-office.example/v2/invoices", method="POST")
tax_office = StaticToken("t-91", header="apikey", scheme="TokenApi")
assert tax_office.headers_for(declare) == {"apikey": "TokenApi t-91"}
assert ApiKeyHeader("k-1").headers_for(declare) == {"x-api-key": "k-1"}
assert BasicCredentials("billing", "pw").headers_for(declare)["authorization"].startswith("Basic ")
```

### The service's own token

```python
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth.client import call_with_credentials
from sincpro_framework.plugins.auth.client.adapters.client_credentials import ClientCredentials
from sincpro_framework.plugins.auth.client.adapters.token_cache import TokenCache
from sincpro_framework.test_environment.unit import FakeTokenEndpoint

server = FakeTokenEndpoint("https://auth.bank.example", clients={"billing": "s3cret"})
bank = ClientCredentials(
    client_id="billing",
    client_secret="s3cret",                    # settings.bank_secret, a Secret
    issuer="https://auth.bank.example",        # it says where its tokens are given
    scope=["payments"],
    http=server,                               # with none given, the internet
    cache=TokenCache(InMemoryKeyValue()),      # with none given, the context's store
)

api = server.resource()                        # the bank, as a test sees it
charge = OutgoingRequest(url="https://api.bank.example/charges", method="POST")
assert [call_with_credentials(bank, charge, api).status for _ in range(4)] == [200, 200, 200, 200]
assert server.grants("client_credentials") == 1                     # four calls, one token
```

### With the client of HTTP that is already there

```python
import httpx

from sincpro_framework.plugins.auth.client import httpx_auth


def bank_answers(request: httpx.Request) -> httpx.Response:
    token = request.headers["authorization"].removeprefix("Bearer ")
    return httpx.Response(200 if server.accepts(token) else 401)


with httpx.Client(transport=httpx.MockTransport(bank_answers), auth=httpx_auth(bank)) as client:
    assert client.get("https://api.bank.example/charges").status_code == 200
```

### One for each company, and never another's

```python
from sincpro_framework.plugins.auth import Identity, MissingCredentials, security
from sincpro_framework.plugins.auth.client.adapters.tenant_token_sources import TenantTokenSources

by_company = TenantTokenSources({              # or a function that looks for it
    "acme": StaticToken("token-of-acme"),
    "beta": StaticToken("token-of-beta"),
})
with security.as_identity(Identity.user("user:ana", tenant="beta")):
    sent = call_with_credentials(by_company, declare, lambda headers: headers)
assert sent == {"authorization": "Bearer token-of-beta"}

try:
    by_company.headers_for(declare.model_copy(update={"tenant": "gamma"}))
    raise AssertionError("gamma has no token: it is given no other")
except MissingCredentials:
    pass
```

### Going on as whoever is calling

```python
from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.plugins.auth import AccessControl, Credentials
from sincpro_framework.plugins.auth.client.adapters.outbound_provider import (
    OutboundCredentialsProvider,
)
from sincpro_framework.plugins.auth.client.adapters.token_exchange import TokenExchange
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider

for_orders = TokenExchange(
    "orders-api",
    client_id="billing",
    client_secret="s3cret",
    issuer="https://auth.bank.example",
    http=server,
    cache=TokenCache(InMemoryKeyValue()),
)
auth = AccessControl(providers=[
    StaticProvider({"ana-token": Identity.user("user:ana", tenant="acme")}),
    OutboundCredentialsProvider({"orders": for_orders}),     # for the calls to the context `orders`
])
billing = BoundedContext("billing-exchanges", log_after_execution=False)


class CommandShip(DataTransferObject):
    order: str


class Carried(DataTransferObject):
    headers: dict[str, str]


@billing.feature(CommandShip)
@auth.authenticated
class Ship(Feature):
    def execute(self, dto: CommandShip) -> Carried:
        return Carried(headers=security.identity_headers("orders"))    # what a remote call sends


auth.on(billing)
with security.authenticated_as(
    billing, Credentials(transport="http", headers={"authorization": "Bearer ana-token"})
):
    carried = billing(CommandShip(order="O-1"), Carried)
assert carried.headers["authorization"].startswith("Bearer at-")       # a token of hers, for orders
```

### Of somebody who said yes once

```python
from sincpro_framework.plugins.auth.client.adapters.device_authorization import DeviceAuthorization
from sincpro_framework.plugins.auth.client.adapters.oauth_grant_store import InMemoryOAuthGrants
from sincpro_framework.plugins.auth.client.adapters.refresh_token_source import RefreshTokenSource

accounts = FakeTokenEndpoint("https://auth.acme.example", clients={"till": ""})
shown = []
said_yes = DeviceAuthorization(
    shown.append,                                        # the screen of the till: a page and a code
    client_id="till",                                    # a public client: it has no secret
    issuer="https://auth.acme.example",
    http=accounts,
    sleep=lambda seconds: accounts.approve(shown[0].user_code),     # Ana accepts on her phone
).authorize()

till = RefreshTokenSource("till-3", InMemoryOAuthGrants(), client_id="till",
                          issuer="https://auth.acme.example", http=accounts, store=InMemoryKeyValue())
till.store_grant(said_yes)                               # and from here it renews itself
assert till.headers_for(charge)["authorization"].startswith("Bearer at-")
```

## Reference

### Who the token is of

| Whose | Source | File, in `auth.client.adapters` |
|---|---|---|
| Nobody's: it does not end | `StaticToken`, `ApiKeyHeader`, `BasicCredentials` | `static_credentials` |
| The service's | `ClientCredentials` | `client_credentials` |
| Each company's | `TenantTokenSources` | `tenant_token_sources` |
| Whoever is calling | `TokenExchange`, and `OutboundCredentialsProvider` for the calls to other contexts | `token_exchange`, `outbound_provider` |
| Somebody who accepted | `RefreshTokenSource`, with `DeviceAuthorization` when there is no browser | `refresh_token_source`, `device_authorization` |
| A signature of each request | `RequestSigner`, `DpopProver` | `request_signer`, `dpop_prover` |
| Another kind of grant | A subclass of `CachedTokenSource` | `cached_token_source` |

### Using one

| Name | |
|---|---|
| `call_with_credentials(source, request, send)` | `send` with its headers. On a 401, once more with new ones; a fixed key has no others, and is not tried again |
| `httpx_auth(source, tenant)`, `requests_auth(source, tenant)` | The same, for a client of those libraries |
| `source.headers_for(request)` | The headers, and nothing is sent |
| `OutgoingRequest(url, method, body, tenant, identity)` | What it is for: some sources sign it |

### How this service says who it is, to get a token

`client_id=` and `client_secret=` are enough, and are sent in a header. With `client=`: `ClientSecretBasic`,
`ClientSecretPost`, `ClientSecretJwt`, `PrivateKeyJwt` (extra `[jwt]`), or `PublicClient` for a program that can
have no secret.

### When it cannot be got

| Raised | Because | What to do |
|---|---|---|
| `EndpointUnavailable` | Who gives the tokens does not answer, or asked to wait | Later. It is not asked again before the time it said |
| `CredentialsRejected` | It does not know this service, or refuses what it asks for | The configuration is wrong |
| `GrantRejected` | The refresh token is worth nothing any more | Somebody has to accept again |
| `Unauthenticated` | The token of who is calling cannot be exchanged | They sign in again |
| `MissingCredentials` | That company has none | It has to be given one |

## What it does not do

- **It does not store the secret of the client.** That is of the [settings](../../core/settings.md).
- **It cancels nothing at the other side.** A refresh token that is deleted here still works there, until who
  gave it is told.
- **It repeats a call once, and only after a 401.** What to do with a timeout is of the
  [HTTP client](../reliability/http-client.md).
- **With the store in the memory of a process, each replica renews on its own.** It is said once in the log.

[Sources](../../../sincpro_framework/plugins/auth/client/adapters/) ·
[Tests](../../../tests/plugins/auth/test_client_token_sources.py) ·
[Who authenticates to whom](../../../tests/plugins/auth/test_client_auth_and_resolving.py) ·
[Who is calling this service](authentication.md) · [HTTP client](../reliability/http-client.md)
