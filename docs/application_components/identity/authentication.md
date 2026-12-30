# Inbound authentication

Compose the provider that verifies a credential and produces the caller identity. The transport hands the credential to that provider. The application chooses which claims, credentials and issuers are trusted and which operation policy uses the resulting identity.

## From evidence to an actor

A request arrives with a credential. The provider verifies it under the configured trust policy and supplies an identity for application checks. A successfully identified caller can still lack permission to edit a particular invoice. Exercise invalid credentials and denied operations separately so each failure leads to the right owner.

Test missing credentials, invalid credentials, valid identity without permission and valid identity with narrowly scoped permission. Each case should exercise the deployed entrypoint.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### JWTs: the issuers a service trusts

```python
import time

from sincpro_framework.plugins.auth import Credentials
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.plugins.auth import ClaimMapping, TrustedIssuer, Unauthenticated
from sincpro_framework.plugins.auth.common.adapters.shared_secrets import SharedSecrets
from sincpro_framework.test_environment.unit import signed_token

KEYCLOAK = "https://auth.sincpro.com.bo/realms/sincpro"
SECRET = "a shared secret of thirty-two by!"

keycloak = TrustedIssuer(
    KEYCLOAK,
    audience="billing-api",
    keys=SharedSecrets({"2026-09": SECRET}),       # in production: Jwks(...) — below
    mapping=ClaimMapping.keycloak(client="billing-api"),
)
provider = JwtProvider(keycloak)


def token(**claims) -> str:
    """A token as Keycloak would sign it — what a test hands the provider."""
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

### When the identity provider signs a session out — back-channel logout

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

resource = ProtectedResource("https://billing.sincpro.com.bo/mcp", authorization_servers=[KEYCLOAK])
provider = JwtProvider(keycloak, resource=resource, realm="billing")
assert provider.challenge_for(Unauthenticated("token expired")) == (
    'Bearer realm="billing", error="invalid_token", error_description="token expired", '
    'resource_metadata="https://billing.sincpro.com.bo/.well-known/oauth-protected-resource/mcp"'
)
```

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

### Public keys: an identity provider's, by discovery — `[jwt]`

```python
from sincpro_framework.plugins.auth.common.adapters.jose_keys import PrivateKey
from sincpro_framework.test_environment.unit import ScriptedHttp

signing = PrivateKey.generate("ES256", key_id="kc-1")         # Keycloak's, in this example
http = ScriptedHttp({                                          # what Keycloak would answer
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

### Step-up: how strongly, how recently — RFC 9470

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.plugins.auth import AccessControl, Assurance, Identity, security


class CommandApprovePayment(DataTransferObject):
    amount: int


class PaymentAnswer(DataTransferObject):
    approved_by: str


payments_auth = AccessControl[BillingPermission](providers=[provider])
payments = UseFramework("payments-step-up", log_after_execution=False)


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

It answers for JWTs too with `skip_jwts=False`, in place of `JwtProvider`: at each call with
`cache_for=timedelta(0)`, every so often otherwise. `stale_if_error` says how much longer the last
answer counts while the issuer does not respond. [When to use each](choosing.md#how-soon-a-token-stops-working).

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
api = JwtProvider(own, dpop=DpopProofs("https://billing.sincpro.com.bo"))
with_proof = Credentials(
    transport="http", method="GET", uri="/invoices",
    headers={"authorization": f"DPoP {bound}",
             "dpop": client_key.create_proof("GET", "https://billing.sincpro.com.bo/invoices", bound)},
)
assert api.authenticate(with_proof).subject == "user:ana"
try:
    api.authenticate(Credentials(transport="http", headers={"authorization": f"Bearer {bound}"}))
except Unauthenticated as refused:
    assert refused.reason == "this token must be sent as DPoP"
```

An opaque token is bound the same way — the introspection answer carries the `cnf` — and is checked
the same way: `IntrospectionProvider(..., dpop=DpopProofs(...))`.

A service without `dpop` lets a bound token in as any bearer token, so an identity provider can
start binding its tokens before every service verifies them. `when_unproven=WhenUnproven.REFUSE`
refuses it instead. A client certificate that is presented and is not the token's is always
refused.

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

### Issuing to OAuth clients: the authorization server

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
    "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],               # RFC 7591
    "client_name": "Claude",
})
client = registered.client

verifier = "the-client-stores-this-secret-verifier-0123456789"                  # PKCE, RFC 7636
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
pending = oauth.authorize(AuthorizationRequest(                                  # /authorize
    client_id=client.client_id,
    redirect_uri="https://claude.ai/api/mcp/auth_callback",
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
    "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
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

MCP = "https://mcp.sincpro.com.bo/mcp"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
mcp_issuer = TokenIssuer(
    "https://mcp.sincpro.com.bo",
    audience="sincpro-odoo-mcp",
    keys=SigningKeys.hmac({"2026-11": "a token secret of thirty-two bytes!"}),
    refresh_tokens=InMemoryRefreshTokens(),
    revocations=InMemoryRevocations(),
    resources=Resources(MCP),                              # what its tokens may be for
)
mcp = AuthorizationServer(
    "https://mcp.sincpro.com.bo", token_issuer=mcp_issuer, client_registry=InMemoryOAuthClients()
)
claude = mcp.register([CALLBACK], name="Claude").client

asked = mcp.authorize(AuthorizationRequest(
    client_id=claude.client_id, redirect_uri=CALLBACK, code_challenge=challenge,
    resource="https://MCP.sincpro.com.bo:443/mcp/",         # another spelling of the same API
))
code = parse_qs(urlsplit(mcp.complete(asked.id, Identity.user("user:ana", tenant="acme"))).query)
issued = mcp.token({"grant_type": "authorization_code", "code": code["code"][0],
                    "code_verifier": verifier, "redirect_uri": CALLBACK,
                    "client_id": claude.client_id})
bearer = Credentials(transport="http",
                     headers={"authorization": f"Bearer {issued.answer()['access_token']}"})
assert JwtProvider.for_token_issuer(mcp_issuer).authenticate(bearer).subject == "user:ana"

try:
    mcp.authorize(AuthorizationRequest(client_id=claude.client_id, redirect_uri=CALLBACK,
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

DOCUMENT = "https://claude.ai/oauth/mcp-client.json"
documents = ScriptedHttp({DOCUMENT: ScriptedHttp.answer({   # MetadataDocumentClients() alone
    "client_id": DOCUMENT,                                  # fetches with urllib
    "client_name": "Claude",
    "redirect_uris": [CALLBACK],
    "token_endpoint_auth_method": "none",
})})
clients = ClientRegistries(
    KeyValueOAuthClients(InMemoryKeyValue()),               # the ones that registered
    MetadataDocumentClients(http=documents, store=InMemoryKeyValue()),
)
with_cimd = AuthorizationServer(
    "https://mcp.sincpro.com.bo", token_issuer=mcp_issuer, client_registry=clients
)

pending = with_cimd.authorize(AuthorizationRequest(
    client_id=DOCUMENT, redirect_uri=CALLBACK, code_challenge=challenge))
assert pending.client_name == "Claude"                      # no registration step
assert with_cimd.metadata({})["client_id_metadata_document_supported"] is True
```
