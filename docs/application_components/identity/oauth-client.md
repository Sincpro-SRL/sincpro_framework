# OAuth and outbound credentials

An OAuth client obtains credentials for calls the service makes outward. The adapter chooses the configured token source, attaches credentials and handles refresh according to its grant. Select the source and scopes for the identity and provider involved.

## Identify the direction of trust

When Billing calls a partner API, the partner decides which credentials it accepts. The outbound client must acquire a credential suitable for that call. The identity that initiated the Billing operation answers a different question. Make delegation explicit when the partner must act on behalf of that person.

Store credentials behind the appropriate secret or token store. Partition tokens by the grant's identity and tenant where required. Keep refresh, revocation and a failed provider distinguishable from a business rejection.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Static credentials

```python
from sincpro_framework.plugins.auth.client import OutgoingRequest
from sincpro_framework.plugins.auth.client.adapters.static_credentials import (
    ApiKeyHeader,
    BasicCredentials,
    StaticToken,
)

request = OutgoingRequest(url="https://pilotosiatservicios.impuestos.gob.bo/v2/x", method="POST")
siat = StaticToken("the-siat-token", header="apikey", scheme="TokenApi")
assert siat.headers_for(request) == {"apikey": "TokenApi the-siat-token"}
assert ApiKeyHeader("k-1", header="odoo-api-key").headers_for(request) == {"odoo-api-key": "k-1"}
assert BasicCredentials("billing", "pw").headers_for(request)["authorization"].startswith("Basic ")
```

### Client credentials: a token for this service, shared

```python
from sincpro_framework.plugins.auth.client import call_with_credentials
from sincpro_framework.plugins.auth.client.adapters.client_credentials import (
    ClientCredentials,
)
from sincpro_framework.plugins.auth.client.adapters.token_cache import TokenCache
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.test_environment.unit import FakeTokenEndpoint

server = FakeTokenEndpoint("https://auth.bank.bo", clients={"billing": "s3cret"})
bank = ClientCredentials(
    client_id="billing",
    client_secret="s3cret",                    # settings.bank_secret, a Secret
    issuer="https://auth.bank.bo",             # the token endpoint, discovered
    scope=["payments"],
    http=server,                               # UrllibHttp() when not given
    cache=TokenCache(InMemoryKeyValue()),      # the running context's store when not given
)

api = server.resource()                        # the bank's API, as a test sees it
answered = call_with_credentials(bank, OutgoingRequest(url="https://api.bank.bo/qr"), api)
assert answered.status == 200
assert [call_with_credentials(bank, request, api).status for _ in range(3)] == [200, 200, 200]
assert server.grants("client_credentials") == 1                     # fetched once
```

### Any HTTP client

```python
import httpx

transport = httpx.MockTransport(
    lambda r: httpx.Response(200 if server.accepts(r.headers["authorization"].split()[1]) else 401)
)
from sincpro_framework.plugins.auth.client import httpx_auth

with httpx.Client(transport=transport, auth=httpx_auth(bank)) as client:
    assert client.get("https://api.bank.bo/qr").status_code == 200
```

### A credential per tenant — never another's

```python
from sincpro_framework.plugins.auth import Identity, MissingCredentials, security
from sincpro_framework.plugins.auth.client.adapters.tenant_token_sources import (
    TenantTokenSources,
)

siat_by_tenant = TenantTokenSources({
    "bo-001": StaticToken("token-of-001", header="apikey", scheme="TokenApi"),
    "bo-002": StaticToken("token-of-002", header="apikey", scheme="TokenApi"),
})
with security.as_identity(Identity.user("user:ana", tenant="bo-002")):
    sent = call_with_credentials(siat_by_tenant, request, lambda headers: headers)
assert sent == {"apikey": "TokenApi token-of-002"}

try:
    siat_by_tenant.headers_for(request.model_copy(update={"tenant": "bo-999"}))
except MissingCredentials:
    pass                                       # 403 — never a default token
```

### Acting for the caller: token exchange — RFC 8693

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.plugins.auth import AccessControl, Credentials
from sincpro_framework.plugins.auth.client.adapters.client_authentication import (
    ClientSecretBasic,
)
from sincpro_framework.plugins.auth.client.adapters.outbound_provider import (
    OutboundCredentialsProvider,
)
from sincpro_framework.plugins.auth.client.adapters.token_exchange import TokenExchange
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider

orders_token = TokenExchange(
    "orders-api",
    ClientSecretBasic("billing", "s3cret"),
    issuer="https://auth.bank.bo",
    http=server,
    cache=TokenCache(InMemoryKeyValue()),
)
exchange_auth = AccessControl(providers=[
    StaticProvider({"ana-token": Identity.user("user:ana", tenant="bo-001")}),
    OutboundCredentialsProvider({"orders": orders_token}),   # calls to the "orders" context
])
billing = UseFramework("billing-exchanges", log_after_execution=False)


class CommandShip(DataTransferObject):
    order: str


class Carried(DataTransferObject):
    headers: dict[str, str]


@billing.feature(CommandShip)
@exchange_auth.authenticated
class Ship(Feature):
    def execute(self, dto: CommandShip) -> Carried:
        return Carried(headers=security.identity_headers("orders"))   # what remote_execution sends


exchange_auth.on(billing)
with security.authenticated_as(billing, Credentials(transport="http",
                                                    headers={"authorization": "Bearer ana-token"})):
    carried = billing(CommandShip(order="O-1"), Carried)
assert carried.headers["authorization"].startswith("Bearer at-")
```

### Consent: refresh tokens and device authorization

```python
from sincpro_framework.plugins.auth.client.adapters.device_authorization import (
    DeviceAuthorization,
)
from sincpro_framework.plugins.auth.client.adapters.oauth_grant_store import (
    InMemoryOAuthGrants,
)
from sincpro_framework.plugins.auth.client.adapters.refresh_token_source import (
    RefreshTokenSource,
)

device_server = FakeTokenEndpoint("https://auth.sincpro.dev", clients={"sincpro-cli": ""})
shown = []
issued = DeviceAuthorization(
    shown.append,                                        # print(prompt.verification_uri, …)
    client_id="sincpro-cli",                             # a PublicClient: no secret
    issuer="https://auth.sincpro.dev",
    http=device_server,
    sleep=lambda seconds: device_server.approve(shown[0].user_code),   # the person approves
).authorize()

cli = RefreshTokenSource("sincpro-cli", InMemoryOAuthGrants(), client_id="sincpro-cli",
                         issuer="https://auth.sincpro.dev", http=device_server,
                         store=InMemoryKeyValue())
cli.store_grant(issued)
assert cli.headers_for(request)["authorization"].startswith("Bearer at-")
```
