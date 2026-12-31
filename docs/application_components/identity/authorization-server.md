# Authorization server

When an application that is not yours wants to act for one of your users, it cannot be given their password.
`AuthorizationServer` gives it a token: the person signs in here, says yes, and the application gets what they
let it do. It is what an assistant asks for when it connects to an MCP server.

## The problem: the assistant that wants to see the orders

A customer connects an assistant to your orders. It needs to act as Ana, for some things and not for others,
and to stop when she says so. An API key of hers does everything she may do, for ever, and it is pasted in a
page you do not control. And there are hundreds of assistants: nobody is going to register each one by hand.

## The engineering concept

[OAuth 2.0](https://www.rfc-editor.org/rfc/rfc6749) has the person in the middle. The application sends them to
the server; there they sign in and accept; the application comes back with a code, and changes it for a token.

- With [PKCE](https://www.rfc-editor.org/rfc/rfc7636), whoever intercepts the code cannot use it: only who began
  can end.
- An application [registers itself](https://www.rfc-editor.org/rfc/rfc7591), or is known by a document at an
  address of its own.
- A token is issued [for one service](https://www.rfc-editor.org/rfc/rfc8707), and is worth nothing at another.
- What the server offers is [published](https://www.rfc-editor.org/rfc/rfc8414), so a client configures itself.

[OAuth 2.1](https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/) joins what experience left: PKCE for
everybody, and the code as the only way.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| An identity provider: [Keycloak](https://www.keycloak.org/documentation), [Auth0](https://auth0.com/docs) | It is the server, with its screens and its clients | Everything is there. Its users and yours are two lists, and a service that already has accounts brings one more system |
| A library: [Authlib](https://authlib.org) | The protocol, over the models of the project | Complete. The project writes the storage and joins the pieces |
| API keys | A text for each integration | Enough between two parties that know each other. There is nobody who accepts, and no end |

## How Sincpro does it, and why

- **It is the protocol, and not a web page.** It verifies each step and answers what follows. The routes and the
  page to sign in are of the project: that page looks like its product.
- **Its tokens are those of the service.** The same `TokenIssuer` of the [accounts](accounts.md), with its
  sessions: whoever signs out ends the assistant too, and the other services verify them as any other.
- **Closed by default.** PKCE is asked of everybody, the address to come back to has to be one that was
  registered, and a code works once, for a minute.
- **It is composed.** A server is the capabilities it inherits. One without registration does not publish it.
- **Another way of writing the same address is the same service.** `https://API.example.com:443/mcp/` and
  `https://api.example.com/mcp` are one audience.

```mermaid
sequenceDiagram
    participant App as The assistant
    participant Ana
    participant Project as Pages of the project
    participant Server as AuthorizationServer
    App->>Project: /register
    Project->>Server: register_from_metadata
    App->>Ana: open this address
    Ana->>Project: /authorize
    Project->>Server: authorize(request): waits, for ten minutes
    Ana->>Project: signs in, and says yes
    Project->>Server: complete(pending, who she is)
    Server-->>Ana: back to the assistant, with a code
    App->>Project: /token, with the code and what it kept
    Project->>Server: token(form)
    Server-->>App: a token of hers, for this service
```

## Executable example

### From the registration to the token

```python
from sincpro_framework.plugins.auth import Credentials
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
```

```python
import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

from sincpro_framework.plugins.auth import Identity
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.accounts import TokenIssuer
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.server import AuthorizationRequest, AuthorizationServer
from sincpro_framework.plugins.auth.server.adapters.oauth_clients import InMemoryOAuthClients

issuer = TokenIssuer(
    "https://auth.example.com",
    audience="portal",
    keys=SigningKeys.hmac({"2026-11": "a token secret of thirty-two bytes!"}),
    refresh_tokens=InMemoryRefreshTokens(),
    revocations=InMemoryRevocations(),
)
oauth = AuthorizationServer(
    "https://auth.example.com", token_issuer=issuer, client_registry=InMemoryOAuthClients()
)

registered = oauth.register_from_metadata({                                      # /register
    "redirect_uris": ["https://assistant.example/callback"],               # RFC 7591
    "client_name": "Assistant",
})
client = registered.client

verifier = "the-client-stores-this-secret-verifier-0123456789"                  # PKCE, RFC 7636
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
pending = oauth.authorize(AuthorizationRequest(                                  # /authorize
    client_id=client.client_id,
    redirect_uri="https://assistant.example/callback",
    code_challenge=challenge,
    state="xyz",
))
# … the project's login and consent page shows pending.client_name, the person signs in …
redirect = oauth.complete(pending.id, Identity.user("user:ana", tenant="acme"))
code = parse_qs(urlsplit(redirect).query)["code"][0]

tokens = oauth.token({                                                           # /token
    "grant_type": "authorization_code",
    "code": code,
    "code_verifier": verifier,
    "redirect_uri": "https://assistant.example/callback",
    "client_id": client.client_id,
})
renewed = oauth.token({                                                          # its client only
    "grant_type": "refresh_token",
    "refresh_token": tokens.answer()["refresh_token"],
    "client_id": client.client_id,
})
oauth.revoke(renewed.answer()["refresh_token"], client.client_id)                # RFC 7009
```

### Resources: the audience the verifier accepts — RFC 8707

```python
from sincpro_framework.plugins.auth import OAuthError, OAuthErrorCode, Resources

MCP = "https://mcp.example.com/mcp"
CALLBACK = "https://assistant.example/callback"
mcp_issuer = TokenIssuer(
    "https://mcp.example.com",
    audience="orders-mcp",
    keys=SigningKeys.hmac({"2026-11": "a token secret of thirty-two bytes!"}),
    refresh_tokens=InMemoryRefreshTokens(),
    revocations=InMemoryRevocations(),
    resources=Resources(MCP),                              # what its tokens may be for
)
mcp = AuthorizationServer(
    "https://mcp.example.com", token_issuer=mcp_issuer, client_registry=InMemoryOAuthClients()
)
assistant = mcp.register([CALLBACK], name="Assistant").client

asked = mcp.authorize(AuthorizationRequest(
    client_id=assistant.client_id, redirect_uri=CALLBACK, code_challenge=challenge,
    resource="https://MCP.example.com:443/mcp/",         # another spelling of the same API
))
code = parse_qs(urlsplit(mcp.complete(asked.id, Identity.user("user:ana", tenant="acme"))).query)
issued = mcp.token({"grant_type": "authorization_code", "code": code["code"][0],
                    "code_verifier": verifier, "redirect_uri": CALLBACK,
                    "client_id": assistant.client_id})
bearer = Credentials(transport="http",
                     headers={"authorization": f"Bearer {issued.answer()['access_token']}"})
assert JwtProvider.for_token_issuer(mcp_issuer).authenticate(bearer).subject == "user:ana"

try:
    mcp.authorize(AuthorizationRequest(client_id=assistant.client_id, redirect_uri=CALLBACK,
                                       code_challenge=challenge, resource="https://evil.example/api"))
except OAuthError as refused:
    assert refused.error is OAuthErrorCode.INVALID_TARGET and refused.redirect_uri is not None
```

### Clients by their metadata document — CIMD

```python
from sincpro_framework.plugins.auth.server.adapters.metadata_documents import (
    ClientRegistries,
    MetadataDocumentClients,
)
from sincpro_framework.plugins.auth.server.adapters.oauth_clients import KeyValueOAuthClients
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.test_environment.unit import ScriptedHttp

DOCUMENT = "https://assistant.example/client.json"
documents = ScriptedHttp({DOCUMENT: ScriptedHttp.answer({   # MetadataDocumentClients() alone
    "client_id": DOCUMENT,                                  # fetches with urllib
    "client_name": "Assistant",
    "redirect_uris": [CALLBACK],
    "token_endpoint_auth_method": "none",
})})
clients = ClientRegistries(
    KeyValueOAuthClients(InMemoryKeyValue()),               # the ones that registered
    MetadataDocumentClients(http=documents, store=InMemoryKeyValue()),
)
with_cimd = AuthorizationServer(
    "https://mcp.example.com", token_issuer=mcp_issuer, client_registry=clients
)

pending = with_cimd.authorize(AuthorizationRequest(
    client_id=DOCUMENT, redirect_uri=CALLBACK, code_challenge=challenge))
assert pending.client_name == "Assistant"                      # no registration step
assert with_cimd.metadata({})["client_id_metadata_document_supported"] is True
```

## Reference

### What each address calls

| Address | Call | Answers |
|---|---|---|
| `/register` | `register_from_metadata(body, initial_access_token)` | The client, with its secret when it has one |
| `/authorize` | `authorize(AuthorizationRequest.from_query(query))` | What waits for the person: its `.id`, the `.client_name`, and the `.request`, with its scopes |
| The page of the project | `complete(id, identity, assurance)`, `deny(id)` | Where the browser goes |
| `/token` | `token(form, authorization_header)` | `IssuedTokens`; `.answer()` is the body |
| `/revoke` | `revoke(token, client_id, client_secret)` | Nothing |
| `/.well-known/oauth-authorization-server` | `metadata({"authorization": address, …})` | What it offers |

What is refused is an `OAuthError`. `.answer()` is the body, and with a `redirect_uri` the browser goes there
with the error.

### Options

| Option | With none given |
|---|---|
| `token_issuer` | It is asked for: a [`TokenIssuer`](accounts.md) with `refresh_tokens` and `revocations` |
| `client_registry` | The [store of the context](../../core/context.md#store-sections). `ClientRegistries(…)` joins several, and `MetadataDocumentClients()` knows a client by its document |
| `pkce_policy`, `challenge_methods` | Of everybody, with S256 |
| `authorization_ttl`, `code_ttl` | Ten minutes to sign in, and one to use the code |
| `registration_token` | Anybody registers. With one, who has it |

### What a project may change, in a subclass

| Method | Decides |
|---|---|
| `accepts_identity(request, identity)` | Whether this person may accept this |
| `audience_for(request, client)` | For which service the token is |
| `issue_tokens(code, client)` | What it carries, and for how long |
| `is_registrable_redirect_uri(uri)` | Which addresses may be registered |

A server with fewer capabilities inherits fewer: `AuthorizationCodeGrant`, `RefreshTokenGrant`, `TokenRevocation`,
`ClientRegistration`, `AuthorizationServerMetadata`.

## What it does not do

- **It has no routes and no page.** A route of the project calls each method.
- **It is not an identity provider.** It says that Ana let an application act for her. It is no OpenID Connect
  server, and gives no `id_token` to sign in at other products.
- **It does not decide what an application may ask for.** `ScopeLimit`, of the [roles](grants.md), says what each
  scope is.
- **A service with replicas needs a shared store.** An authorization begins on one and ends on another.

[Authorization server](../../../sincpro_framework/plugins/auth/server/entrypoint/authorization_server.py) ·
[Tests](../../../tests/plugins/auth/test_authorization_server.py) ·
[Resources, documents and scopes](../../../tests/plugins/auth/test_authorization_server_extended.py) ·
[The MCP gateway](../../entrypoints/mcp.md) · [Accounts](accounts.md)
