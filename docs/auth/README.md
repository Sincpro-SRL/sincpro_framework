# Auth — who is calling, and what they may do

A use case or a hook declares the permission it requires; a provider says who is calling and
whether they hold it; the guard applies the declaration however the use case is reached — an
entrypoint, a cron, another bus, an ApplicationService. A refusal is one of two errors every
entrypoint already tells the caller: `Unauthenticated` (who are you?) or `PermissionDenied` (you
may not).

## One door per job

The plugin is one folder per job, each its own door and its own page. The import says which side
a name is on: `auth.server.JwtProvider` verifies a token that arrives, `auth.client.ClientCredentials`
presents one that goes out.

| Door | Folder | Job | Page | Extra |
|---|---|---|---|---|
| `sincpro_framework.auth` | `auth/access_control/`, `auth/common/` | **the contract** — what a use case declares and asks (`access_control`), who calls, the ports a project implements, every error, and what the doors share (`common`) | this page | — |
| `sincpro_framework.auth.server` | `auth/server/` | verify what arrives — and, as an OAuth authorization server, issue to clients (code + PKCE, refresh, revocation, registration, metadata): `JwtProvider` (Keycloak, Entra, Google, several issuers, JWKS by discovery), introspection (RFC 7662), API keys, service tokens, webhook signatures, DPoP proofs (RFC 9449), mTLS and SPIFFE, policy engines (AuthZEN, OPA, OpenFGA) | [Verifying what arrives](server.md) | asymmetric keys, DPoP, mTLS: `[jwt]` |
| `sincpro_framework.auth.client` | `auth/client/` | present what goes out: static credentials, client credentials shared by every replica, a credential per tenant, token exchange (RFC 8693), refresh tokens held and rotated, device code (RFC 8628), request signing, `call_with_credentials`, `requests`/`httpx` hooks | [Presenting what goes out](client.md) | `private_key_jwt`, DPoP: `[jwt]` |
| `sincpro_framework.auth.grants` | `auth/grants/` | roles declared in code the Odoo 20 way — categories, privileges, exclusive levels, disjoint roles, entitlements — assignments per tenant, resolved per call | [Grants](grants.md) | — |
| `sincpro_framework.auth.accounts` | `auth/accounts/` | accounts the service manages itself: password hashing, lockout, HTTP Basic, one-time links, TOTP, the token issuer with refresh rotation and logout | [Accounts](accounts.md) | argon2: `[argon2]` |

Inside, auth is one sub-context per job — `common` (the shared kernel), `access_control` (the
guard on the bus), `server`, `client`, `grants`, `accounts` — each in the framework's layers:
`domain` (its abstractions and ports), `services` (its operations), `adapters` (what is external:
a library, an authorization server, a store), `infrastructure` (the low-level mechanism) and
`entrypoint` (its facades), only the layers it has. The root of auth is only its public door.
`common` builds on nothing; `access_control`, `server`, `client` and `grants` on `common` alone;
`accounts` on `common` and `server` (its issuer verifies what it issued with a `JwtProvider`).
`tests/auth/test_doors.py` and `tests/runtime/test_layer_direction.py` hold it.

**In the root** — the rest of this page:

| Piece | What it is |
|---|---|
| `Permission` | the `StrEnum` base a bounded context extends with its permissions |
| `Credentials` → `Identity` | what the caller presented, and who they turned out to be |
| `AuthProvider`, `IdentityResolver` | **the contract**: authenticate, and answer about permissions; resolve what an identity holds |
| `AccessControl` | the declarations (`requires`, `authenticated`), what `requires` takes besides a permission (`role`, `rule`, `any_of`, `by_field`, `assurance`), the checks asked on every call (`every_call`) and by hand (`check`, `allows`, `has_role`, `scope_of`), the records and fields a caller may touch (`record_rule`, `field_rule`); `AccessControl.of(bus)` is the one guarding a bus |
| `security` | who the execution acts as (`identity`, `as_identity`, `as_system`), and what every entrypoint hands auth (`authenticated_as`, `as_authenticated` for an identity the transport verified, `challenges`, `identity_headers`, `credentials`) |
| `IdentityMiddleware` | an ASGI app of the project's — FastAPI, Starlette — acting as its requests |
| `AuthError` and its kinds | the caller's: `Unauthenticated` (401), `PermissionDenied` (403, `NoCredentialsFor` among them) — caught from one place. The doors' other failures retain the framework base of their layer, which every wire already answers: `ClientError` (`InvalidGrant`, `ConcurrentChange` 409, `PasswordRejected`), `ExternalServiceError` (`CredentialsRejected`, `GrantRejected`), `ServiceUnavailableError` (`EndpointUnavailable`, 503) |
| shared by the doors | `Revocations` (`InMemoryRevocations`, `KeyValueRevocations`), `HttpClient` / `UrllibHttp`, `OidcDiscovery`, `ClientAuthentication`, `PublicKey` / `PrivateKey` (`[jwt]`), `HexDigest` / `TimestampedSignature` |

Nothing is forced: a use case or hook that declares nothing is not checked, and a bus with no
`AccessControl` runs as before. Every wire — REST, FastAPI, JSON-RPC, gRPC, MCP, a queue (a
Lambda fed by SQS included), an ASGI app of the project's and a context hosted for another
service — authenticates by itself when the bus is guarded — see [Entrypoints](#entrypoints-authenticate-by-themselves).

**Where auth stores its state.** Revocations, refresh tokens, login attempts, one-time links
and role assignments live where the context is stored — the bus's own store when it has one
(`bus.store_context_in`), else the process's (`store_context_in`) — unless a piece is handed a
store of its own. Every door — the framework's entrypoints and `IdentityMiddleware` alike —
authenticates a call with the store of the bus it calls (the first bus the `AccessControl`
guards, for the middleware), so what a sign-out writes inside a use case is what the next request
reads. One store for the process is one login for every bounded context; a bounded context with
a store of its own has a login of its own, and signing out there leaves the others signed in.
The permission versions `Revocations` counts must never be evicted: on Redis, run
`maxmemory-policy noeviction` or a `volatile-*` policy — a counter lost goes back to 0, and a
token carrying a newer version is refused and logged as an eviction.

Every block on this page runs, in order, in `tests/docs/test_persistence_guide.py`.

## Permissions of a bounded context

```python
from collections.abc import Mapping
from typing import Any

from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
from sincpro_framework.auth import (
    AccessControl,
    AuthProvider,
    Credentials,
    Identity,
    Permission,
    WhenDenied,
    security,
)
from sincpro_framework.auth import PermissionDenied, Unauthenticated


class BillingPermission(Permission):
    ISSUE_INVOICE = "billing.invoice.issue"
    READ_CREDIT = "billing.credit.read"
    APPROVE_PAYMENT = "billing.payment.approve"
```

The member is for code — "find usages" on `BillingPermission.ISSUE_INVOICE` shows every handler
that requires it, and renaming the member is a refactor. The value is for the wire — tokens, the
IdP, `describe()` carry it — so changing it is a breaking change.
`AccessControl[BillingPermission]` accepts only billing's members in `requires`, `allows` and
`check`: another context's permission is a type error.

## A provider: the one contract

A provider turns `Credentials` into an `Identity`, and answers whether an identity may do
something. One method is required; the rest have defaults and are overridden when the protocol
needs them.

A backend the provider asks that does not answer — a registry, a key store, an identity server
down — is never the caller's credentials failing: the provider raises `ServiceUnavailableError`,
and the caller is told to retry — 503 with `Retry-After` — never 401 nor 500.

```python
class TenantKeys(AuthProvider):
    """A project's own: an API key header, the permissions asked of an API."""

    name = "tenant-keys"

    def __init__(self, keys: Mapping[str, str], grants: set[tuple[str, str]]) -> None:
        self.keys = keys
        self.grants = grants

    def authenticate(self, credentials: Credentials) -> Identity | None:
        key = credentials.headers.get("x-api-key")
        if key is None:
            return None                                  # not mine: the next provider is tried
        if key not in self.keys:
            raise Unauthenticated("unknown key")         # mine, and it fails
        return Identity.user(self.keys[key], tenant="bo")

    def has_permission(
        self,
        identity: Identity,
        permission: str,
        resource: Any = None,
        context: Mapping[str, Any] | None = None,
    ) -> bool:
        if resource is not None and getattr(resource, "amount", 0) > 10_000:
            raise PermissionDenied(identity.subject, permission, "above the approval limit")
        return (identity.subject, permission) in self.grants


keys = TenantKeys(
    {"k-accountant": "user:1", "k-clerk": "user:2"},
    {
        ("user:1", BillingPermission.ISSUE_INVOICE),
        ("user:1", BillingPermission.APPROVE_PAYMENT),
    },
)
auth = AccessControl[BillingPermission](providers=[keys])
```

| Method | Required | Default | Override it for |
|---|---|---|---|
| `authenticate(credentials)` | yes | — | turning a token, key, cookie or certificate into an `Identity`; `None` = not my kind, `Unauthenticated` = mine and it fails |
| `has_permission(identity, permission, resource, context)` | no | `permission in identity.permissions` | asking an API, a policy engine (Cedar, OPA), a relationship store (OpenFGA); `False`, or `PermissionDenied(reason)` to say why |
| `permitted(identity, permission, resources, context)` | no | `has_permission` per resource | answering a batch in one call |
| `scope(identity, aggregate)` | no | `None` — every record | the records an identity may read, as `Criteria` — applied to every read of a guarded call, beside the [record rules](#the-data-a-caller-may-touch-record-rules-and-field-rules) |
| `challenge()` | no | `None` | the `WWW-Authenticate` of a 401 — where to get a credential |
| `credentials_for(identity)` | no | `None` | what to send another service on the identity's behalf |

A JWT issuer (Keycloak, Entra, Google) needs only `authenticate` — verify the token, put its
permissions or roles in the `Identity` — and the default answers the rest. `RolePermissions`
turns roles into permissions, a role granting what the roles it implies grant. A provider of
yours proves itself with `sincpro_framework.runtime.testing.AuthProviderContract`.

`Credentials` carries every field a protocol needs, normalized by the entrypoint: `headers`
(lower-case; gRPC metadata and a message's headers too), `cookies`, `method` and `uri` (DPoP,
HTTP signatures), `body` (an HMAC over it, read only when the provider says `needs_body`) and
`peer_certificate` (mTLS). Its `repr` never shows a value.

## Declaring what a use case requires

```python
billing = UseFramework("billing", log_after_execution=False)


class CommandIssueInvoice(DataTransferObject):
    total: int


class CommandCreditReport(DataTransferObject):
    customer: str


class CommandPrice(DataTransferObject):
    total: int


class CommandCheckout(DataTransferObject):
    customer: str
    total: int


class Answer(DataTransferObject):
    by: str = ""
    credit: str = ""


class Payment(DataTransferObject):
    amount: int


@billing.feature(CommandIssueInvoice)
@auth.requires(BillingPermission.ISSUE_INVOICE)
class IssueInvoice(Feature):
    auth: AccessControl[BillingPermission]

    def execute(self, dto: CommandIssueInvoice) -> Answer:
        return Answer(by=self.auth.identity.subject)


@billing.feature(CommandCreditReport)
@auth.requires(BillingPermission.READ_CREDIT, when_denied=WhenDenied.SKIP)
class CreditReport(Feature):
    def execute(self, dto: CommandCreditReport) -> Answer:
        return Answer(credit="AAA")


@billing.feature(CommandPrice)
class Price(Feature):
    def execute(self, dto: CommandPrice) -> Answer:
        return Answer()


@billing.app_service(CommandCheckout)
@auth.requires(BillingPermission.ISSUE_INVOICE)
class Checkout(ApplicationService):
    auth: AccessControl[BillingPermission]

    def execute(self, dto: CommandCheckout) -> Answer:
        self.feature_bus.execute(CommandPrice(total=dto.total))
        credit = self.feature_bus.execute(CommandCreditReport(customer=dto.customer), Answer)
        invoice = self.feature_bus.execute(CommandIssueInvoice(total=dto.total), Answer)
        assert invoice is not None
        if self.auth.allows(BillingPermission.APPROVE_PAYMENT):
            self.auth.check(BillingPermission.APPROVE_PAYMENT, Payment(amount=dto.total))
        return Answer(by=invoice.by, credit=credit.credit if credit else "skipped")


auth.on(billing)
```

- `auth.on(billing)` places the guard — the outermost interceptor of the bus, so a cached or
  retried answer is never given without asking — and injects `auth` in the handlers, typed like
  any dependency. The decorators only mark classes, in any order around `@billing.feature`.
- `@auth.requires(A, B)` and stacked `requires` are *and*; `auth.any_of(A, B)` is *or*;
  `@auth.authenticated` is anybody authenticated. A use case that declares nothing is open —
  anybody, anonymous included; `@entrypoints.internal` takes one off every entrypoint.
- `self.auth.allows(...)` asks before an optional step; `self.auth.check(permission, resource)`
  decides on the loaded resource, which no interceptor can see — the provider gets it.
- `auth.by_field("direction", {Direction.INBOUND: P.RECEIVE, Direction.OUTBOUND: P.PAY})` in
  `requires` is a requirement the Command's own field chooses — a value it names nothing for is
  refused; asked with no Command (a catalog), it is one among them.
- A provider words the refusal of a whole `any_of` with `refusing_any(identity, permissions,
  reasons)`; without it, each reason is joined with "and".

## Roles, rules, and a check on every call

`requires` takes more than a permission: `auth.role(...)` is Odoo's `groups=` — met by one of the
roles named, read off the closure a `GrantResolver` gives, so a manager holds the clerk role its
level implies — and `auth.rule(name, check)` is whatever the project decides, asked with the call
(`AccessCall`: the identity, the use case, the Command, the resource and the execution's
context). `@auth.every_call` is an interceptor of the project's own: asked on every use case of
every bus guarded, open or declared, before it runs. In a handler `self.auth` answers the same
terms: `allows(...)` and `check(...)` take any requirement, `has_role(...)` a role.

```python
from sincpro_framework.auth import AccessCall, Identity, PermissionDenied, security


class LedgerPermission(Permission):
    READ = "ledger.entry.read"


class QueryEntry(DataTransferObject):
    number: str
    owner: str


class CommandClose(DataTransferObject):
    period: str


class Done(DataTransferObject):
    by: str


ledger = UseFramework("ledger", log_after_execution=False)
ledger_auth = AccessControl[LedgerPermission]()
suspended_tenants = {"pe"}
own_entry = ledger_auth.rule("its own entry", lambda call: call.dto.owner == call.identity.subject)


@ledger_auth.every_call
def tenant_active(call: AccessCall) -> bool:
    return call.context.get("tenant_id") not in suspended_tenants


@ledger.feature(QueryEntry)
@ledger_auth.requires(LedgerPermission.READ, own_entry)
class ReadEntry(Feature):
    def execute(self, dto: QueryEntry) -> Done:
        return Done(by=security.identity.subject)


@ledger.feature(CommandClose)
@ledger_auth.requires(ledger_auth.role("ledger.manager", "ledger.admin"))
class Close(Feature):
    def execute(self, dto: CommandClose) -> Done:
        return Done(by=self.auth.identity.subject if self.auth.has_role("ledger.admin") else "a manager")


ledger_auth.on(ledger)
ana = Identity.user("user:ana", roles={"ledger.manager"}, permissions={LedgerPermission.READ})
with ledger.context({"tenant_id": "bo"}), security.as_identity(ana):
    assert ledger(QueryEntry(number="E-1", owner="user:ana"), Done).by == "user:ana"
    assert ledger(CommandClose(period="2026-11"), Done).by == "a manager"
    try:
        ledger(QueryEntry(number="E-2", owner="user:bea"), Done)
    except PermissionDenied as refused:
        assert refused.reason == "its own entry does not hold"
with ledger.context({"tenant_id": "pe"}), security.as_identity(ana):
    try:
        ledger(QueryEntry(number="E-1", owner="user:ana"), Done)
    except PermissionDenied as refused:
        assert refused.reason == "tenant_active does not hold"
assert ledger_auth.describe().every_call == ["tenant_active"]
```

| | |
|---|---|
| `auth.role(*roles)` | met by one of them — the identity's roles, their closure once a `GrantResolver` resolved them; a role whose grants the token's scopes or the tenant's entitlements cut is not held ([grants](grants.md#resolved-per-call)) |
| `auth.any_of(...)` | one among any requirements, asked in order: the first that holds grants it, none after it is asked — `auth.any_of(auth.role("admin"), auth.rule("its owner", is_owner))` |
| `auth.rule(name, check)` | `check(AccessCall) -> bool`; refused, `PermissionDenied` names the rule; the check may raise an `AuthError` of its own — a step-up, `Unauthenticated`. Asked with no Command — `may_run` for a catalog, `allows`, a hook — a check that fails reading one is refused: write `call.dto is None or …` for a rule a catalog may list. A rule named `open` is made, with a warning: the descriptions would read it as no requirement |
| `any_of` with a step-up | when no member holds and one is a step-up (`Unauthenticated`), that one answers: authenticating again may meet it |
| `@auth.every_call` / `auth.every_call(check, name=…)` | asked on every use case, open or declared — a suspended tenant, maintenance, an IP allow-list read from the context; the system passes; `describe()` lists them. Asked by `may_run` with no Command, as a rule is: a check that fails reading one hides every use case from a catalog — read the context, or write `call.dto is None or …` |
| `self.auth.allows(r)` / `check(r)` / `has_role(...)` / `identity` | the same requirements, asked by a handler before an optional step |

## Asking without running

A catalog lists only what its caller may call — with the same declaration that guards the run,
the same decision the guard takes:

```python
from enum import StrEnum


class Direction(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class FinancePermission(Permission):
    RECEIVE = "finance.payment.receive"
    PAY = "finance.payment.pay"


class CommandRegisterPayment(DataTransferObject):
    direction: Direction


finance_auth = AccessControl[FinancePermission]()
finance = UseFramework("finance-asking", log_after_execution=False)


@finance.feature(CommandRegisterPayment)
@finance_auth.requires(
    finance_auth.by_field(
        "direction",
        {Direction.INBOUND: FinancePermission.RECEIVE, Direction.OUTBOUND: FinancePermission.PAY},
    )
)
class RegisterPayment(Feature):
    def execute(self, dto: CommandRegisterPayment) -> None:
        return None


finance_auth.on(finance)
cashier = Identity.user("ana", permissions=[FinancePermission.RECEIVE])

assert finance_auth.may_run(finance, CommandRegisterPayment, cashier)        # one among them
outbound = CommandRegisterPayment(direction=Direction.OUTBOUND)
assert not finance_auth.may_run(finance, CommandRegisterPayment, cashier, dto=outbound)
assert finance_auth.requirements_of(CommandRegisterPayment, bus=finance) is not None
```

`refusal_of(bus, Command, identity)` answers why not — the refusal the guard would raise — and
`None` when it may; the identity in play is asked when none is given. Asked about a bus another
`AccessControl` guards, that one answers; a bus nobody guards runs anything (`None`).

Asking is as cheap as the provider makes it: `may_run` asks `has_permission` once per permission.
A provider whose permissions come from a backend — a tenant's agents, a plan — reads them **once,
when it authenticates**, into `Identity.permissions` (what ASP.NET calls a claims transformation);
`has_permission` then answers from the identity, and a catalog of fifty use cases asks nothing
more. A copy of the decision in the catalog — its own "is this agent in the set" — is what this is
for: it would drift from the guard the day a declaration changes.

## The data a caller may touch: record rules and field rules

A use case's declaration says whether a caller may run it; a record rule says which records of an
aggregate it reads and writes, a field rule which of their fields — Odoo's `ir.rule` and
`fields.X(groups=...)`. Both are declared once per aggregate and applied by the guard to every
call of every bus it guards, for the identity in play: every read of every store the call
touches, the framework's own (`Get`, `GetMany`, `Search`, `LiteralSearch`, `PreviewEntity`,
`DomainEvents`, `Export`, `Edit`, `Delete`, `Import`, a tool of an MCP) and the project's alike, in
memory and on SQL.

```python
from dataclasses import dataclass
from decimal import Decimal

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Entity,
    EntityReads,
    Get,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
)


class SalesPermission(Permission):
    SELL = "sales.order.sell"
    SUPERVISE = "sales.order.supervise"
    READ_MARGIN = "sales.margin.read"


@dataclass
class Order(Entity):
    number: str = ""
    seller_id: str = ""
    margin: Decimal = Decimal("0")


class ResponseOrder(ResponseRecord):
    order: Order


class ResponseOrders(ResponsePaginatedQuery):
    orders: list[Order]


class QueryGetOrder(Get[Order, ResponseOrder]):
    pass


class QueryListOrders(Search[Order, ResponseOrders]):
    pass


sales = UseFramework("sales-data", log_after_execution=False)
sales.add_dependency(
    "repository",
    MemoryRepository().add(
        Order(number="O-1", seller_id="user:ana", margin=Decimal("10")),
        Order(number="O-2", seller_id="user:bea", margin=Decimal("20")),
    ),
)


@sales.feature([QueryGetOrder, QueryListOrders])
class Orders(EntityReads[Order]):
    pass


sales_auth = AccessControl[SalesPermission]()
sales_auth.record_rule(
    Order,
    lambda me: Condition(field="seller_id", value=me.subject),
    granted_by=SalesPermission.SELL,
    name="own orders",
)
sales_auth.record_rule(Order, granted_by=SalesPermission.SUPERVISE, name="every order")
sales_auth.field_rule(Order, read=lambda o: {o.margin: SalesPermission.READ_MARGIN})
sales_auth.on(sales)

seller = Identity.user("user:ana", permissions={SalesPermission.SELL})
supervisor = Identity.user(
    "user:boss", permissions={SalesPermission.SUPERVISE, SalesPermission.READ_MARGIN}
)

with security.as_identity(seller):
    listed = sales(QueryListOrders(), ResponseOrders)
    assert [one.number for one in listed.orders] == ["O-1"]
    assert "margin" not in listed.model_dump(mode="json")["orders"][0]
with security.as_identity(supervisor):
    listed = sales(QueryListOrders(), ResponseOrders)
    assert sorted(one.number for one in listed.orders) == ["O-1", "O-2"]
    assert "margin" in listed.model_dump(mode="json")["orders"][0]

assert sales_auth.describe().record_rules["Order"] == [
    "own orders — granted by sales.order.sell",
    "every order — granted by sales.order.supervise",
]
assert sales_auth.verify() == []
```

| Declared | What a caller is held to |
|---|---|
| `record_rule(Agg, condition, granted_by=P, name=…)` | a rule that grants: a caller meeting `P` — a permission, a role, any requirement `allows` takes — reads and writes what `condition` names. The rules that grant add up: a seller who also supervises reads every order; a caller meeting none of an aggregate's reads none of it |
| `record_rule(Agg, condition, name=…)` | a rule every caller is held to — a company, a state; the rules that restrict all hold. One that names nothing is refused where it is declared |
| `condition` | an expression, a `Criteria`, or a function of the verified identity answering one — never a value of the context, which a caller writes; `None` names every record |
| a provider's `scope(identity, aggregate)` | holds beside the rules, for the identity it vouched for |
| `field_rule(Agg, read=…, write=…)` | each field read through the entity, with what reading it — or changing it — takes; a name the entity lacks is refused where it is declared. A field a caller may not read it may not change |
| `self.auth.scope_of(Agg)` | what every read applies — the provider's scope and the rules —, for a read the store never sees as ORM (`text()`); nobody calling is `Unauthenticated` |

What a caller meets:

- **Reads.** A record out of reach is one that does not exist: `Get`, `PreviewEntity`, a
  record's history and a `Delete` answer `AggregateNotFound`, `GetMany` lists it as missing, a
  list, a select, an export and a count leave it out. The project's own reads through the
  repository are narrowed the same way. A record's history is read once the record is found
  within reach — in the trash too; a deleted one's, as the system. A draft shared with others
  (`drafts_by = ()`) is answered only when the record it holds is within the reader's reach.
- **Writes.** A record saved outside the rules is `PermissionDenied`, and so is one created under
  the identity of a record out of reach: it is never overwritten.
- **Fields.** A field the caller may not read is left out of every answer — a record, a page, a
  preview and a new record's defaults, a draft, an export, `Resolve`, a history's changes —
  wherever the answer is written, by the wire after the use case returned too. In what the
  caller sends: a filter on it is dropped and reported (`dropped`, reason `not_readable`) — the
  page is never narrowed by a value its caller may not see —, an order, a grouping or a measure
  on it is `PermissionDenied`, and a form or an import that sends it is `PermissionDenied`
  whatever the value. A change to a field the caller may read and not change is
  `PermissionDenied`, naming what it takes — never dropped in silence; sent as it was, it is no
  change, and what a computation of the entity writes is not the caller's change.
- **Who passes.** The system (`as_system`) reads and writes every record and every field. A
  caller nobody verified, on a use case open to anyone, is held to the rules alone — no provider
  scopes nobody: a rule that grants is met by no one, a rule every caller is held to still holds.

What the code of a use case assigns (`order.price = …`) or reads (`pluck`, a measure) is the
project's own decision: a field rule judges what a caller sends and what it is answered, never
the code — nor what the framework adds to a read, so a record found by a key the caller may not
read is still the one it names, and a record rule over a hidden field still narrows. A Query cached by `QueryCaching` is
partitioned by the caller under record or field rules: its cache key carries a digest of the
verified identity the rules were computed for — subject, permissions, roles, scopes, claims and
the tenant it acts in —, so no caller is served an answer computed for another, with nothing
declared ([caching](../caching/README.md)). Under the hood a record rule is a
[data filter](../persistence/data-filters.md) (`auth.record_rules`) and a field rule a
[field access](../persistence/field-access.md), applied for the call — a project with no auth
applies either by itself. Decisions are asked once per identity and tenant within a call: a
block that enters another company asks again. `describe()` lists each aggregate's rules
(`record_rules`, `field_rules`); `verify()` names a rule written out over a field its aggregate
lacks, a form hint (`readonly_when`, `required_when`, `visible_when`) whose condition reads a
field more restricted than the one it covers, and a field rule over a field the entity is found,
ordered or named by by default (`DEFAULT_GET_ID`, `DEFAULT_ORDER`, `DEFAULT_DISPLAY`) — a caller
without it would reach records by a value it may not see.

## Acting as someone

```python
def called_with(key: str) -> Identity:
    return auth.authenticate(Credentials(transport="http", headers={"X-Api-Key": key}))


with security.as_identity(called_with("k-accountant")):
    answer = billing(CommandCheckout(customer="c-1", total=500))
    assert isinstance(answer, Answer)
    assert (answer.by, answer.credit) == ("user:1", "skipped")

with security.as_identity(called_with("k-clerk")):
    try:
        billing(CommandIssueInvoice(total=10))
    except PermissionDenied as refused:
        assert refused.requirement == BillingPermission.ISSUE_INVOICE

try:
    billing(CommandIssueInvoice(total=10))
except Unauthenticated:
    pass

assert auth.authenticate(Credentials(transport="http")).is_anonymous
```

- `authenticate` tries the providers in order: the first that recognizes the credentials answers,
  and stamps its name on the `Identity` — the provider asked about that identity's permissions.
  Credentials no provider recognizes are `Identity.anonymous()`.
- `CreditReport` requires what the accountant lacks, and said `WhenDenied.SKIP`: inside the
  checkout it answered `None`, logged, and the checkout went on. `Price` declares nothing: it is
  not checked. A nested use case that declares its own requirement is checked again.
- Who acts is a `ContextVar` of its own, never a key of `bus.context(...)` — the context is a
  dict anyone writes, so an identity stored there could be forged by writing it. It follows the
  execution into every bus it calls and into `thread_context()`.
- On a guarded bus, who acts and where are the identity's — never what the caller's headers
  carried (`baggage`, `sincpro-context`). `user_id` unsaid is its subject, and a person's subject
  replaces one the caller carried, so every fact a use case records names it as `actor` (and an
  `AuditedMixin` record as `created_by`). An identity of a tenant fills `tenant_id`, and a call
  that carried another tenant is refused (`PermissionDenied`): `context["tenant_id"]`, a draft, a
  cached answer and an idempotent write are owned as verified. A caller nobody verified owns
  nothing it names: the `user_id`, `tenant_id` and `tenant_ids` it carried are dropped, so an
  open use case never hands it another's draft or cached answer. Code, a provider of the
  project's (`bus.context_provider(gives=["user_id"])`) and a scope still say what they say.
- An identity without a tenant — a platform user, a token with no tenant claim — acts where the
  call says. When the tenant must be the verified one, the provider or an `IdentityResolver`
  puts it on the identity (a claims transformation), and the rule above holds it.
- A bounded context reached in process — a bus injected as a dependency, guarded by an
  `AccessControl` of its own — decides about the same identity: its own provider of the name the
  identity carries when it holds one, else the provider of the process that let the caller in,
  else the identity's own permissions, as for one opened by hand. Nothing is refused for having
  been verified by another context of the process.

## Open, skipping, disabled, the system

```python
with security.as_system("cron: close cash registers"):
    billing(CommandCreditReport(customer="c-1"))

unchecked = AccessControl[BillingPermission](enabled=False)
```

| Situation | What happens |
|---|---|
| a use case or hook declares nothing | open: it runs for anybody, entered from outside or nested; the gateways log each one they publish open, and the manifest and OpenAPI say `open` |
| a use case that must not be reached from outside | `@entrypoints.internal`: on no entrypoint |
| `enabled=False` | nothing is checked; `on(...)` warns once |
| `when_denied=WhenDenied.SKIP` | a use case answers `None`, a hook's moment is left out — logged |
| `security.as_system(reason)` | every requirement is met; the reason is logged |
| a `replaces=` handler or hook that declares nothing | inherits the declaration of the one it replaces |
| one bus that must not be guarded | no `auth.on(bus)` for it |
| a new generation of the bus — `fresh()`, the runtime registry | guarded as the bus it came from, resolving its own handlers |
| a `fresh()` bus checked by other providers — a test's | `auth.using(providers=[...]).on(fresh, replaces=auth)`: the same declarations and `enabled`; its guard and its `auth` in the place of the original's, on every bus made of it too |
| `replaces=` naming an `AccessControl` that does not guard the bus | the one guarding it is replaced — or, nobody guarding it, the bus is guarded as `on(bus)` guards — with a warning |
| `auth.on(...)` twice on the same bus or `Hooks` | guarded once, with a warning |
| two `AccessControl`s with providers of different kinds under one name | a warning once per name: an identity vouched for under that name may be asked of either — name them apart |

## Hooks

```python
from dataclasses import dataclass

from sincpro_framework.ddd import Entity

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd.repositories.hooks import Hook, Hooks


@dataclass
class Invoice(Entity):
    total: int = 0


billing_hooks = Hooks(None)


@billing_hooks.on(Invoice)
@auth.requires(BillingPermission.ISSUE_INVOICE)
class OnlyIssuersWriteInvoices(Hook):
    def before_save(self, invoice: Invoice) -> None: ...


auth.on(billing_hooks)
invoices = MemoryRepository(hooks=billing_hooks)

with security.as_identity(called_with("k-accountant")):
    invoices.save(Invoice(total=1))

with security.as_identity(called_with("k-clerk")):
    try:
        invoices.save(Invoice(total=1))
    except PermissionDenied:
        pass
```

A hook's declaration holds whichever use case writes the aggregate: "writing an invoice requires
issuing them", decided before the hook's moment, inside the write. `auth.on(hooks)` registers the
guard as a gate of the collection — `Hooks.gate`, the extension point any component can use — and
the gate holds on every copy or combination made of it, before or after: a `without(...)` built
at import time is guarded all the same, and a replacement made in a `combined_with(...)` inherits
what the one it replaces required.

## Testing

```python
from sincpro_framework.runtime.testing import AuthProviderContract, RecordingProvider, granting

with granting(BillingPermission.ISSUE_INVOICE):
    billing(CommandIssueInvoice(total=1))

recording = RecordingProvider(keys)
recorded = AccessControl[BillingPermission](providers=[recording])
with security.as_identity(recorded.authenticate(Credentials(transport="http", headers={"x-api-key": "k-accountant"}))):
    recorded.allows(BillingPermission.ISSUE_INVOICE)
assert ("has_permission", "user:1", "billing.invoice.issue") in recording.asked


class TestTenantKeys(AuthProviderContract):
    def make_provider(self) -> AuthProvider:
        return keys

    def accepted(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": "k-accountant"})

    def foreign(self) -> Credentials:
        return Credentials(transport="http", headers={"authorization": "Bearer eyJ"})

    def rejected(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": "stolen"})
```

| In a test I need… | How |
|---|---|
| to be someone, no provider, no bus | `with security.as_identity(Identity.user("user:1", permissions={...})):` |
| only some permissions, in one line | `with granting(BillingPermission.ISSUE_INVOICE):` |
| an entrypoint with fake tokens | `StaticProvider({"token-a": identity_a})` |
| no access control at all | `AccessControl(enabled=False)`, or no `auth.on(bus)` |
| what the provider was asked | `RecordingProvider(real_or_none)` → `.asked` |
| a provider of mine to behave | inherit `AuthProviderContract`; `make_provider_whose_backend_is_down()` checks it says so as `ServiceUnavailableError` |
| production's rules on a `fresh()` bus, with fake tokens | `auth.using(providers=[StaticProvider({...})]).on(test, replaces=auth)` |
| what a use case requires | `auth.requirements_of(CommandIssueInvoice)` |
| a declaration that never runs | `assert auth.verify() == []` — it builds no bus and closes no collection |

## What it says about itself

```python
described = auth.describe()
assert described.use_cases[f"{__name__}.CommandIssueInvoice"] == "billing.invoice.issue"
assert described.use_cases[f"{__name__}.CommandPrice"] == "open"
assert auth.verify() == []
```

## An audit trail: what auth publishes

Every change auth makes and every security incident it sees is a `DomainEvent` with a versioned
name, handed to the publisher a piece was given — the framework's `Publisher`, so the project
chooses the queue. Its own audit context can store the events in its event table, or a broker can
carry them to the platform's audit service. Nothing is published without a publisher.

```python
from sincpro_framework.auth import AccessRefused, AuthEvent
from sincpro_framework.event_driven import Publisher, Subscriber, SyncQueue

audit_trail: list[AuthEvent] = []
audit = UseFramework("audit", log_after_execution=False)


@audit.feature([AccessRefused])
class StoreInTrail(Feature):
    def execute(self, dto: AccessRefused) -> None:
        audit_trail.append(dto)  # a project's audit context saves it in its event table


audited = UseFramework("billing-audited", log_after_execution=False)
audited_auth = AccessControl[BillingPermission](publisher=Publisher(SyncQueue(Subscriber(audit))))
audited.feature(CommandIssueInvoice)(
    audited_auth.requires(BillingPermission.ISSUE_INVOICE)(IssueInvoice)
)
audited_auth.on(audited)

with security.as_identity(Identity.user("user:ana", tenant="bo")):
    try:
        audited(CommandIssueInvoice(total=1))
    except PermissionDenied:
        pass

(refused,) = audit_trail
assert (refused.use_case, refused.actor, refused.requirement) == (
    "CommandIssueInvoice", "user:ana", "billing.invoice.issue"
)
```

| Door | Given `publisher=` | Publishes |
|---|---|---|
| `auth` | `AccessControl` | `AccessRefused` — a call refused before its use case or hook ran (not a `SKIP`); `CredentialRefused` — a credential refused at the door, naming the provider and why |
| `auth` | `AccessControl(runtime=True)` | `RequirementAdded`, `RequirementRemoved` |
| `auth.grants` | `Grants` | `RoleAssigned`, `RoleUnassigned`, `LevelChanged`, `TenantEntitled`, `EntitlementWithdrawn`; `RoleDefined`, `RoleChanged`, `RoleRemoved` |
| `auth.accounts` | `TokenIssuer` | `SignedIn`, `SignedOut`, `SignedOutEverywhere`, `TenantSwitched`, `RefreshTokenReused` — a replay: the session was revoked; each with the tenant the session worked in |
| `auth.server` | `JwtProvider(publisher=...)` | `SignedOut` — an identity provider signed a session out (`logout`) |
| `auth.accounts` | `LoginAttempts`, `OneTimeTokens` | `AccountLocked`, `AccountUnlocked`; `OneTimeTokenIssued`, `OneTimeTokenRedeemed` |

- **Who it is about and who did it.** `entity_type` is `auth.subject` or `auth.tenant` and
  `entity_id` names it. `actor` is the identity in play, as a provider verified it — never the
  context's `user_id`, which a caller's own headers may carry. Nobody known is `None`; the
  system is `system`.
- **The flow.** Published inside a call, an event is caused by it: `correlation_id` and
  `causation_id` follow it through every service.
- **Never a secret.** No token, no one-time link, no password is in an event: a session is named
  by its id and a link by its purpose.
- **A contract.** Every event is a `DeliverableEventMixin` named `auth.<what>.v1.<fact>`, so
  another service may depend on it. `AuthEvent` is their base: what a project maps to its event
  table, or subscribes to whole.

## Requirements added at runtime

An administrator raises the bar of a use case from a screen, without a deploy — for every tenant,
or for one. `AccessControl(runtime=True)` adds the `every_call` check `requirements added at
runtime`, and `auth.runtime` changes them: `require`, `release`, `required`. What is required is
judged as `requires` judges, and the refusal names what was missing.

```python
from sincpro_framework.auth import InMemoryAddedRequirements


class CommandRefund(DataTransferObject):
    total: int


payments = UseFramework("payments", log_after_execution=False)
payments_auth = AccessControl[BillingPermission](
    runtime=InMemoryAddedRequirements(),            # True: on the context's store (Redis)
)


@payments.feature(CommandRefund)
@payments_auth.requires(BillingPermission.READ_CREDIT)
class Refund(Feature):
    def execute(self, dto: CommandRefund) -> Answer:
        return Answer(by=security.identity.subject)


payments_auth.on(payments)

clerk = Identity.user("user:ana", tenant="bo", permissions={BillingPermission.READ_CREDIT})
with security.as_system("support raises the bar for refunds in bo"):
    payments_auth.runtime.require(CommandRefund, BillingPermission.APPROVE_PAYMENT, tenant="bo")

with security.as_identity(clerk):
    try:
        payments(CommandRefund(total=10), Answer)
    except PermissionDenied as refused:
        assert "billing.payment.approve" in str(refused)
with security.as_identity(clerk.model_copy(update={"tenant": "pe"})):
    assert payments(CommandRefund(total=10), Answer).by == "user:ana"   # pe: the code's alone

assert [one.permissions for one in payments_auth.runtime.required("bo")] == [
    {"billing.payment.approve"}]                                         # what a screen lists
```

`require` takes permissions — a member, or its value as a screen sends it — and at most one
`auth.role(...)`, met by any of its roles; a tenant's own role is named as the catalog holds it
(`auth.role("cash.lead@bo")`). Who may change them is bounded as for roles —
`AccessControl(..., administration=…)`, `BoundedAdministration()` by default
([who administers](grants.md#who-holds-which--grants)).

| Rule | Why |
|---|---|
| It only adds: what the code declares still holds | a mistake on the screen never opens what the code closed |
| A use case is named by its Command's dotted name — `describe()`'s key, `guarded_use_cases()` | two bounded contexts with a Command of one name never share what is added to either |
| Every tenant's (`tenant=None`) is the platform's; a tenant's administrator changes only its tenant's, under its tenant's administration lease, and only with what it holds — never requiring, replacing or releasing a permission or a role it lacks. A requirement still refuses every administrator who lacks it: one who holds it, or the platform, releases it | nobody requires what it could not meet itself, nor reaches another tenant; the platform always recovers a tenant |
| Read at most once a `check_interval` per tenant, one caller each; a store that does not answer leaves the last read in effect, and a tenant never read is refused (503) until it answers. A permission a replica does not know — a newer replica's — is never met | a change holds within a second everywhere; an outage never lets through what was restricted |
| A role a tenant's requirement names, removed, leaves the requirement unmet by anyone — release it first; the platform releases it otherwise | a requirement never loosens by a role disappearing |
| `runtime=True` stores them on the context's store (`KeyValueAddedRequirements()`), or on the `AddedRequirementStore` given — `KeyValueAddedRequirements(DatabaseKeyValue(...))` for the project's database; published as `RequirementAdded`, `RequirementRemoved` to the `publisher` | shared by every replica, audited |

## Entrypoints authenticate by themselves

A guarded bus needs nothing more on its entrypoints: each builds `Credentials` from what arrived,
the bus's `AccessControl` authenticates them, and the use case runs as that identity.

```python
from sincpro_framework.auth.server import (
    ApiKey,
    ApiKeyProvider,
    InMemoryApiKeys,
    ServiceTokenProvider,
)
from sincpro_framework.entrypoints.domain.surface import Exposure
from sincpro_framework.entrypoints import RpcGateway

api_keys = InMemoryApiKeys()
bot_key = api_keys.issue(
    ApiKey(subject="apikey:ops-bot", permissions=frozenset({BillingPermission.ISSUE_INVOICE}))
)

gated = UseFramework("billing-gated", log_after_execution=False)
gated_auth = AccessControl[BillingPermission](
    providers=[ApiKeyProvider(api_keys), ServiceTokenProvider("billing", {"2026-09": "shared"})]
)
gated.feature(CommandIssueInvoice)(gated_auth.requires(BillingPermission.ISSUE_INVOICE)(IssueInvoice))
gated_auth.on(gated)

rpc = RpcGateway({"billing": gated}, exposure=Exposure.CATALOG)
call = {"jsonrpc": "2.0", "id": 1, "method": "billing.issue_invoice", "params": {"total": 1}}

answered = rpc.handle(call, None, Credentials(transport="http", headers={"x-api-key": bot_key}))
assert answered["result"] == {"by": "apikey:ops-bot", "credit": ""}
refused = rpc.handle(call, None, Credentials(transport="http"))
assert refused["error"]["data"]["kind"] == "unauthenticated"
```

| Entrypoint | Credentials from | A refusal is |
|---|---|---|
| REST (`RestGateway`) | headers, cookies, query, method, target; the raw body when a provider verifies a signature | 401 with `WWW-Authenticate`, 403; the body's `error` carries `kind`, `reason` and the `requirement` not met |
| FastAPI (`FastApiGateway`) | the same, read off the request; the body only when a provider of the process verifies one | an `application/problem+json` 401 with `WWW-Authenticate`, or 403, with `kind` and `reason`; OpenAPI declares both on what requires something or when `every_call` checks |
| JSON-RPC (`RpcGateway`) | headers, cookies, query, method, target | a single call: HTTP 401 with `WWW-Authenticate`; `-32001` / `-32003` with `data.kind`, `data.reason`, `data.requirement` |
| gRPC (`GrpcGateway`) | metadata, the mTLS client certificate | `UNAUTHENTICATED` / `PERMISSION_DENIED`, with `sp-auth-refusal` and `www-authenticate` in the trailing metadata |
| MCP (`Entrypoint`, `McpGateway`) | the HTTP request of the tool call; with `auth=`, FastMCP's own bearer check first | a tool error; with `auth=`, FastMCP's 401 and — given `base_url` — the resource metadata (RFC 9728) |
| A queue (`QueueGateway`, `sqs_handler` on Lambda) | the message's headers; its raw body when a provider verifies a signature | dead-lettered, never retried, its `sincpro-dead-letter-kind` header `unauthenticated` or `permission_denied` |
| An ASGI app of the project's | `IdentityMiddleware(app, access=auth)` | 401 with `WWW-Authenticate`, 403 with the reason |
| A context hosted for another service | the caller's `ServiceTokenProvider` token | the refusal raised on the caller as itself |
| A cron, a script, a migration | nothing — nobody presents anything | runs as anonymous: an open use case runs, one that requires something is refused; the job opens `security.as_system(reason)` (or `as_identity`) to act as someone |

- **A call to another service** carries who it acts for: the calling process's provider issues a
  short JWT (`ServiceTokenProvider.credentials_for`) in its own header, and the host verifies it
  with the same keys. Only subject, kind, tenant and permissions travel — never the claims — and
  the request context it sends is never read for identity. The system does not cross services.
  Replicas' clocks may differ by `leeway_seconds` (5): a token signed a moment "ahead" by another
  replica, or a moment past its minute, is still accepted.
- **A bus nobody guards** is left alone by every entrypoint: nothing is authenticated, the
  identity is what the host opened.
- **Nothing here needs an extra**: `security`, `Credentials` and the middleware are the standard library;
  `grpc`, `fastmcp` and `starlette` are read only by the entrypoints that already need them.

## What no contract here covers

- **Kerberos, NTLM, SPNEGO** — handshakes over several round trips bound to a connection; done at
  the proxy, which hands on a header or a JWT.
- **A login screen, a user table, SAML, passkeys** — the identity provider's, or the project's
  own entity; what a service that manages its own accounts needs to hash, lock, link and issue is
  [accounts](accounts.md).
- **Revocation in the middle of a long stream** — a WebSocket is authenticated when it connects.
