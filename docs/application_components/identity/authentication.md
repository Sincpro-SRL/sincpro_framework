# Authentication

A call brings something that says who it is: a token of an identity provider, an API key, a signature, the
certificate of a machine. A **provider** verifies it and answers an `Identity`. Several of them live together,
and a use case never knows which one answered.

## The problem: four ways to say who you are

A billing service is called by people who signed in at the company's identity provider, by the script of a
customer with a key, by the payment gateway with a signed notice, and by the sales service. Each one arrives
in another header. When every route looks at its own, one of them forgets to check who the token was issued
for, and a token of another application opens this one. When a key is taken back, nobody is sure that all the
places heard.

## The engineering concept

- A signed token ([JWT](https://www.rfc-editor.org/rfc/rfc7519)) is verified with the public key of who issued
  it, and nobody is asked. It has to say who issued it, **for whom**, and until when. A token that is good but
  was issued for another service is not good here.
- An opaque one says nothing, and
  [who issued it is asked](https://www.rfc-editor.org/rfc/rfc7662).
- Whoever has a bearer token is its owner, the one who stole it too. A token may be tied to
  [a key](https://www.rfc-editor.org/rfc/rfc9449) or to
  [a certificate](https://www.rfc-editor.org/rfc/rfc8705) that a thief does not have.
- Where to get a token is [said by the service](https://www.rfc-editor.org/rfc/rfc9728) when it refuses, so a
  client that never saw it finds its way.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| The gateway of the network verifies | A proxy checks the token and passes a header | The service does nothing. Whoever reaches it by another way writes that header |
| A library of JWT in each service | `decode(token, key, audience=…)` | A few lines. The keys that change, the second issuer and the token taken back come later, in each service |
| The SDK of an identity provider | It verifies that provider's tokens | Right with one provider. An API key and a webhook are written apart |

## How Sincpro does it, and why

- **One contract, many providers.** `authenticate(credentials)` answers who it is, or *not mine*. A gateway hands
  over what arrived, and asks nothing about how it is verified.
- **A token has to be for this service.** With `audience` it is refused when it was issued for another one.
- **The keys are found, and found again.** From the address of the issuer come its keys. One that is not known
  makes them be asked for again, so an issuer changes its keys and nobody restarts.
- **What it can do may be known here.** `resolvers` turn the roles of a token into permissions of this service,
  with the [roles](grants.md) of each company.
- **It can be taken back.** With `revocations`, a session that ends stops at once, on every replica.
- **When the one who knows does not answer, what is known serves, and then nobody enters.** The last keys of an
  issuer are good for a day. With nothing that serves it is a 503, never *wrong token*: the client would sign in
  again for nothing.

```mermaid
flowchart LR
    Arrives["What arrived:<br/>headers, body, certificate"] --> First{"JwtProvider:<br/>is it a token of<br/>an issuer I trust?"}
    First -- "not mine" --> Second{"ApiKeyProvider:<br/>is there a key?"}
    Second -- "not mine" --> Third{"SignatureProvider:<br/>is it signed?"}
    Third -- "not mine" --> Nobody["Nobody: anonymous"]
    First -- "mine, and it fails" --> Refused["401, and where<br/>to get one"]
    First -- "mine" --> Identity["Identity"]
    Second -- "mine" --> Identity
    Third -- "mine" --> Identity
    Identity --> Resolvers["resolvers:<br/>its roles and permissions here"]
```

## Executable example

### JWTs: the issuers a service trusts

```python
import time

from sincpro_framework.plugins.auth import Credentials
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.plugins.auth import ClaimMapping, TrustedIssuer, Unauthenticated
from sincpro_framework.plugins.auth.common.adapters.shared_secrets import SharedSecrets
from sincpro_framework.test_environment.unit import signed_token

KEYCLOAK = "https://auth.example.com/realms/acme"
SECRET = "a shared secret of thirty-two by!"

keycloak = TrustedIssuer(
    KEYCLOAK,
    audience="billing-api",
    keys=SharedSecrets({"2026-09": SECRET}),       # in production: Jwks(...) — below
    mapping=ClaimMapping.keycloak(client="billing-api"),
)
provider = JwtProvider(keycloak)


def token(**claims) -> str:
    """A token as it would sign it — what a test hands the provider."""
    now = time.time()
    payload = {"iss": KEYCLOAK, "aud": "billing-api", "sub": "4c1d", "exp": now + 300,
               "azp": "billing-web", "sid": "s-1", "jti": "j-1", "scope": "openid",
               "realm_access": {"roles": ["app:billing"]},
               "resource_access": {"billing-api": {"roles": ["accountant"]}}, **claims}
    return signed_token(payload, secret=SECRET, kid="2026-09")


def bearer(value: str) -> Credentials:
    return Credentials(transport="http", headers={"authorization": f"Bearer {value}"})


ana = provider.authenticate(bearer(token()))
assert ana is not None and ana.subject == "user:4c1d"
assert ana.roles == {"app:billing", "accountant"} and ana.scopes == {"openid"}
assert (ana.client, ana.session, ana.token_id) == ("billing-web", "s-1", "j-1")

try:
    provider.authenticate(bearer(token(aud="another-api")))
except Unauthenticated as refused:
    assert refused.reason == "token is for another audience"

assert provider.authenticate(bearer(token(iss="https://elsewhere"))) is None   # not its kind
```

### Several issuers, revocations, resolvers

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework.plugins.auth import Permission
from sincpro_framework.plugins.auth.common.adapters.revocations import InMemoryRevocations
from sincpro_framework.plugins.auth.grants import RolePermissions


class BillingPermission(Permission):
    ISSUE_INVOICE = "billing.invoice.issue"


revocations = InMemoryRevocations()               # KeyValueRevocations() in production
own = TrustedIssuer("billing", audience="billing", keys=SharedSecrets({"own": SECRET}))
provider = JwtProvider(
    [keycloak, own],
    resolvers=[RolePermissions({"accountant": {BillingPermission.ISSUE_INVOICE}})],
    revocations=revocations,
)

ana = provider.authenticate(bearer(token()))
assert ana is not None and ana.permissions == {BillingPermission.ISSUE_INVOICE}

revocations.revoke_session("s-1", until=datetime.now(UTC) + timedelta(hours=1))   # a logout
try:
    provider.authenticate(bearer(token()))
except Unauthenticated as refused:
    assert refused.reason == "session revoked"
```

### Public keys: an identity provider's, by discovery — `[jwt]`

```python
from sincpro_framework.plugins.auth.common.adapters.jose_keys import PrivateKey
from sincpro_framework.test_environment.unit import ScriptedHttp

signing = PrivateKey.generate("ES256", key_id="kc-1")         # Keycloak's, in this example
http = ScriptedHttp({                                          # what it would answer
    f"{KEYCLOAK}/.well-known/openid-configuration": {
        "issuer": KEYCLOAK, "jwks_uri": f"{KEYCLOAK}/protocol/openid-connect/certs"},
    f"{KEYCLOAK}/protocol/openid-connect/certs": {"keys": [signing.jwk()]},
})
keycloak_provider = JwtProvider.from_issuer(
    KEYCLOAK, audience="billing-api", mapping=ClaimMapping.keycloak(client="billing-api"), http=http
)
assert http.sent == []                                         # nothing fetched yet

signed = signed_token(
    {"iss": KEYCLOAK, "aud": "billing-api", "sub": "4c1d", "exp": time.time() + 300},
    key=signing,
)
assert keycloak_provider.authenticate(bearer(signed)).subject == "user:4c1d"
```

### When the identity provider signs a session out — back-channel logout

The provider calls this service when somebody signs out
([OpenID Connect Back-Channel Logout](https://openid.net/specs/openid-connect-backchannel-1_0.html)).

```python
def backchannel_logout(logout_token: str) -> int:    # POST /backchannel-logout, the form's field
    try:
        provider.logout(logout_token, audience="billing-web")   # the client the URL is for
    except Unauthenticated:
        return 400
    return 200                                       # with Cache-Control: no-store


assert backchannel_logout("not a logout token") == 400
```

### Where to get a token

```python
from sincpro_framework.plugins.auth.server import ProtectedResource

resource = ProtectedResource("https://billing.example.com/mcp", authorization_servers=[KEYCLOAK])
provider = JwtProvider(keycloak, resource=resource, realm="billing")
assert provider.challenge_for(Unauthenticated("token expired")) == (
    'Bearer realm="billing", error="invalid_token", error_description="token expired", '
    'resource_metadata="https://billing.example.com/.well-known/oauth-protected-resource/mcp"'
)
```

A service that answers for others reads what the next one refused, and says the same to its caller:

```python
from sincpro_framework.plugins.auth import Unauthenticated

nobody = Unauthenticated("authenticate to run IssueInvoice", anonymous=True)
assert nobody.refusal_body() == {
    "kind": "unauthenticated", "reason": "authenticate to run IssueInvoice", "anonymous": True,
}
assert "error=" not in provider.challenge_for(Unauthenticated.from_error_body(nobody.refusal_body()))
expired = Unauthenticated.from_error_body({"kind": "unauthenticated", "reason": "UNAUTHENTICATED",
                        "detail": "token expired"})                 # a REST problem body
assert 'error="invalid_token", error_description="token expired"' in provider.challenge_for(expired)
assert Unauthenticated.from_error_body({"kind": "permission_denied", "detail": "lacks billing.invoice.issue"}) is None
```

### Step-up: how strongly, how recently — RFC 9470

```python
from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.plugins.auth import AccessControl, Assurance, Identity, security


class CommandApprovePayment(DataTransferObject):
    amount: int


class PaymentAnswer(DataTransferObject):
    approved_by: str


payments_auth = AccessControl[BillingPermission](providers=[provider])
payments = BoundedContext("payments-step-up", log_after_execution=False)


@payments.feature(CommandApprovePayment)
@payments_auth.requires(
    BillingPermission.ISSUE_INVOICE,
    payments_auth.assurance(methods={"mfa"}, max_age=timedelta(minutes=5)),
)
class ApprovePayment(Feature):
    def execute(self, dto: CommandApprovePayment) -> PaymentAnswer:
        return PaymentAnswer(approved_by=security.identity.subject)


payments_auth.on(payments)

with_password_only = Identity.user("user:4c1d", permissions={BillingPermission.ISSUE_INVOICE}).model_copy(
    update={"assurance": Assurance(methods=frozenset({"pwd"})), "authenticated_at": datetime.now(UTC)}
)
with security.as_identity(with_password_only):
    try:
        payments(CommandApprovePayment(amount=900))
    except Unauthenticated as refused:
        assert (refused.step_up, refused.max_age) == ("mfa", 300)
        assert 'error="insufficient_user_authentication"' in provider.challenge_for(refused)
```

### Opaque tokens: introspection — RFC 7662

```python
from sincpro_framework.plugins.auth.client.adapters.client_authentication import (
    ClientSecretBasic,
)
from sincpro_framework.plugins.auth.server.adapters.introspection import IntrospectionProvider

introspect = f"{KEYCLOAK}/protocol/openid-connect/token/introspect"
http = ScriptedHttp({f"POST {introspect}": {"active": True, "sub": "4c1d", "aud": "billing-api",
                                             "exp": time.time() + 300, "scope": "openid"}})
opaque = IntrospectionProvider(
    client=ClientSecretBasic("billing-api", "the client secret"),
    endpoint=introspect,                         # or issuer=… to discover it
    audience="billing-api",
    http=http,
)
assert opaque.authenticate(bearer("an-opaque-token")).subject == "user:4c1d"
assert opaque.authenticate(bearer("an-opaque-token")).subject == "user:4c1d"
assert http.count(introspect) == 1               # the second answer came from the cache
```

With `skip_jwts=False` it answers for JWTs too, in place of `JwtProvider`: in each call with
`cache_for=timedelta(0)`, every so often otherwise. `stale_if_error` says how much longer the last answer counts
while the issuer does not answer. [When to use each](choosing.md#how-soon-a-token-stops-working).

### Webhooks: a signature over the body

```python
from sincpro_framework.plugins.auth import HexDigest, TimestampedSignature
from sincpro_framework.plugins.auth.client import OutgoingRequest
from sincpro_framework.plugins.auth.client.adapters.request_signer import RequestSigner
from sincpro_framework.plugins.auth.server.adapters.webhook_signatures import (
    SignatureProvider,
)
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

gateway = SignatureProvider(
    {"2026-09": "the gateway secret"},                     # several: the sender rotates
    TimestampedSignature("x-gateway-signature"),           # t=…,v1=… — or HexDigest() (GitHub)
    subject="service:payment-gateway",
    permissions={BillingPermission.ISSUE_INVOICE},
    replay=InMemoryKeyValue(),                             # the context's store in production
)
body = b'{"invoice": "F-7", "paid": 10}'
signature = RequestSigner("the gateway secret", TimestampedSignature("x-gateway-signature"))
signed = signature.headers_for(OutgoingRequest(url="https://billing/notify", body=body))
sender = gateway.authenticate(Credentials(transport="http", headers=signed, body=body))
assert sender.subject == "service:payment-gateway"
```

### Tokens bound to a key or a certificate — `[jwt]`

```python
from sincpro_framework.plugins.auth.client.adapters.dpop_prover import DpopProver
from sincpro_framework.plugins.auth.server.adapters.dpop_proofs import DpopProofs

client_key = DpopProver()                                      # the client's — ClientCredentials(dpop=…)
bound = signed_token(
    {"iss": "billing", "aud": "billing", "sub": "ana", "exp": time.time() + 300,
     "cnf": {"jkt": client_key.thumbprint}},
    secret=SECRET,
    kid="own",
)
api = JwtProvider(own, dpop=DpopProofs("https://billing.example.com"))
with_proof = Credentials(
    transport="http", method="GET", uri="/invoices",
    headers={"authorization": f"DPoP {bound}",
             "dpop": client_key.create_proof("GET", "https://billing.example.com/invoices", bound)},
)
assert api.authenticate(with_proof).subject == "user:ana"
try:
    api.authenticate(Credentials(transport="http", headers={"authorization": f"Bearer {bound}"}))
except Unauthenticated as refused:
    assert refused.reason == "this token must be sent as DPoP"
```

A service with no `dpop` lets such a token in as any other, so that an identity provider can begin to tie its
tokens before every service verifies it. `WhenUnproven.REFUSE` refuses it. A certificate that is presented and
is not the one of the token is always refused.

```python
from sincpro_framework.plugins.auth.server import WhenUnproven

without_proof = Credentials(transport="http", headers={"authorization": f"Bearer {bound}"})
assert JwtProvider(own).authenticate(without_proof).subject == "user:ana"
try:
    JwtProvider(own, when_unproven=WhenUnproven.REFUSE).authenticate(without_proof)
except Unauthenticated as refused:
    assert refused.reason == "a DPoP-bound token, and no proofs are verified"
```

### Decisions taken outside: policy engines

```python
from sincpro_framework.plugins.auth.server.adapters.policy_engine_provider import (
    PolicyEngineProvider,
)
from sincpro_framework.plugins.auth.server.adapters.policy_engines import (
    AuthZenEngine,
    OpaEngine,
    OpenFgaEngine,
)

pdp = ScriptedHttp({"POST https://pdp.internal/access/v1/evaluation": {"decision": True}})
decided = PolicyEngineProvider(provider, AuthZenEngine("https://pdp.internal", http=pdp))
assert decided.has_permission(ana, BillingPermission.ISSUE_INVOICE)
assert decided.name == provider.name
```

## Reference

### Which provider

| Arrives | Provider | File, in `auth.server.adapters` |
|---|---|---|
| A JWT of an identity provider, or of this service | `JwtProvider(issuers)`, `.from_issuer(address, audience)`, `.for_token_issuer(issuer)` | `jwt_provider` |
| An opaque token | `IntrospectionProvider(client, issuer)` | `introspection` |
| An API key | `ApiKeyProvider(store)`, over `DatabaseApiKeys`, `InMemoryApiKeys` for a test, or an `ApiKeyStore` of the project | `api_keys`, `database_api_keys` |
| A call of another service of the platform | `ServiceTokenProvider(name, keys)` | `service_tokens` |
| A signed notice | `SignatureProvider(secrets, scheme, subject)` | `webhook_signatures` |
| The certificate of a machine | `CertificateProvider(trust_domain, subjects)` | `certificates`, extra `[jwt]` |
| A name and a password | `BasicProvider`, of the [accounts](accounts.md) | — |
| A fixed token, for a test or a script | `StaticProvider({token: identity})` | `static_tokens` |
| Anything else | An [`AuthProvider`](README.md#a-provider-the-one-contract) of the project | — |

### `TrustedIssuer`

| Option | |
|---|---|
| `issuer`, `audience`, `keys` | Who issued it, for whom, and what verifies it: `Jwks(…)` or `SharedSecrets(…)`. `audience=None` takes a token issued for any service |
| `mapping` | Which claim is what: `ClaimMapping.keycloak()`, `.entra()`, `.google()`, or one by one |
| `leeway` | How far two clocks may be: a minute |
| `authorized_parties` | Which applications may bring one |

### `JwtProvider`

| Option | |
|---|---|
| `resolvers` | What a token's roles are here: [`Grants`](grants.md), `RolePermissions`, one of the project |
| `revocations` | What was taken back. `KeyValueRevocations()` is on the [context's store](../../core/context.md#store-sections) |
| `resource`, `realm` | What a 401 says: where to get a token |
| `dpop`, `when_unproven` | Tokens tied to a key |

### What an `Identity` has

`subject`, `kind` (a person, a service, the system), `tenant`, `roles`, `permissions`, `scopes`, `client`,
`session`, `token_id`, `claims`, `actor` (who acts for them), `assurance` and `authenticated_at` (how and when they
signed in), `expires_at`.

### What is raised

| Error | When |
|---|---|
| `Unauthenticated`, with its `reason` | It is of this provider, and it is not good: ended, for another audience, revoked, not signed by who it says |
| `EndpointUnavailable` | The issuer does not answer, and nothing that is known is enough |

## What it does not do

- **It does not say what they may do.** That is asked at the [use case](README.md).
- **It has no screen to sign in.** Of the identity provider, or of a project with [accounts](accounts.md).
- **A token that is verified by its signature alone lasts until its time**, whoever signs out. With
  `revocations`, or asking who issued it, it does not.
- **It gives no tokens to other applications.** That is the [authorization server](authorization-server.md).

[Providers](../../../sincpro_framework/plugins/auth/server/adapters/) ·
[Tests of the JWT](../../../tests/plugins/auth/test_jwt_provider.py) ·
[Over the wires](../../../tests/plugins/auth/test_jwt_over_the_wires.py) ·
[Introspection](../../../tests/plugins/auth/test_introspection.py) ·
[Tokens tied to a key](../../../tests/plugins/auth/test_proof_of_possession.py) ·
[How to choose](choosing.md)
