# Authentication and authorization

For each call there are two questions. Who is calling, and may they do this? `AccessControl` asks both at the
use case, so the answer is the same whether the call came by REST, from an assistant, from a queue or from
another service.

| If you came to… | Read |
|---|---|
| Say what a use case asks for, and check it | This page |
| Accept the tokens of an identity provider, API keys or signed notices | [Authentication](authentication.md) |
| Let the applications of others act for your users, as an assistant does | [Authorization server](authorization-server.md) |
| Have users with a password, and give them tokens | [Accounts of the service](accounts.md) |
| Say who holds which role, and change it on a screen | [Roles and permissions](grants.md) |
| Serve many companies with one deployment | [Tenancy](tenancy.md) |
| Call another service with its credentials | [Credentials for the calls a service makes](oauth-client.md) |
| Give a client an identifier that lasts while it is used | [Sessions](sessions.md) |
| Decide how soon a token stops working, or who says the company | [How to choose](choosing.md) |
| Limit the rows and the fields each one sees | [Row and field access](../../core/persistence/access.md) |

## The problem: the door and the window

Cancelling an invoice is a route, and the route looks at the token and at the role. A year later the same use
case is a tool of an assistant, and nobody remembers that the check was in the route: anybody who reaches the
assistant cancels invoices. Then a cron calls it, and the check has to be left out for the cron. Then somebody
asks who may cancel an invoice, and the answer is spread over three files.

It goes wrong in silence. An invoice that is cancelled by who should not looks the same as any other, and
[broken access control](https://owasp.org/Top10/A01_2021-Broken_Access_Control/) is the first of the
weaknesses that OWASP counts.

## The engineering concept

- **Authentication** says who somebody is. **Authorization** says what they may do. They fail apart: *I do not
  know you* (401), and *I know you, and no* (403).
- Each operation is checked every time, whatever way it was reached.
  [Saltzer and Schroeder](https://web.mit.edu/Saltzer/www/publications/protection/) called it complete
  mediation in 1975.
- A permission may come from a [role](https://csrc.nist.gov/projects/role-based-access-control), from
  [what is being asked](https://csrc.nist.gov/pubs/sp/800/162/upd2/final) — its own invoice, below a limit —, or
  from both.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A dependency of the route: [FastAPI](https://fastapi.tiangolo.com/tutorial/security/), Django | The route receives who is calling, or does not run | Easy to read. It is of the route: another way in has to repeat it |
| On the method: [Spring Security](https://docs.spring.io/spring-security/reference/servlet/authorization/method-security.html) | `@PreAuthorize` on the service | The same idea as here. Its rules are expressions in a text |
| On the records: [Odoo](https://www.odoo.com/documentation/19.0/developer/reference/backend/security.html) | Rules by model and group, applied to each reading | Whatever the code does, the record is guarded. It does not know which operation is running |
| A service of decisions: [Open Policy Agent](https://www.openpolicyagent.org/docs) | Each question goes to an engine, in a language of its own | One place for many services. One more thing that has to answer |

## How Sincpro does it, and why

- **What is asked for is written on the use case.** Every way in reaches it by the bus, and the bus asks. There
  is no second door to remember.
- **A provider says who is calling, and there may be several.** Each one answers *not mine* for what it does not
  know, so an API key, a token and the certificate of a machine live together.
- **What says nothing is open, and it is told.** Each gateway writes in its log what anybody may call, and
  `auth.describe()` answers the whole list, for a test or a screen.
- **A rule may look at the request, and at the record.** *Its own entry* is a function with a name, and the
  refusal says it.
- **The rows and the fields are guarded too**, in the repository, so no listing forgets them.
- **A use case that another one calls is asked as well.** With `when_denied=WhenDenied.SKIP` it is left out, and
  the rest goes on.
- **What is refused can be told**, as an event with who, what and why.

```mermaid
flowchart LR
    Wire["REST, MCP, a queue,<br/>another service"] -- "what it brought" --> Provider{"Which provider<br/>knows this?"}
    Provider -- "none, or it fails" --> Unknown["401: who are you?"]
    Provider -- "who it is" --> Roles["Its roles<br/>and its company"]
    Roles --> Asks{"What the use case<br/>asks for"}
    Asks -- "no" --> Refused["403, and why"]
    Asks -- "yes" --> Case["The use case"]
    Case --> Repository["The repository:<br/>the rows and fields it may see"]
```

## Executable example

### Permissions of a bounded context

```python
from collections.abc import Mapping
from typing import Any

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.plugins.auth import (
    AccessControl,
    AuthProvider,
    Credentials,
    Identity,
    Permission,
    WhenDenied,
    security,
)
from sincpro_framework.plugins.auth import PermissionDenied, Unauthenticated


class BillingPermission(Permission):
    ISSUE_INVOICE = "billing.invoice.issue"
    READ_CREDIT = "billing.credit.read"
    APPROVE_PAYMENT = "billing.payment.approve"
```

### A provider: the one contract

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

### Declaring what a use case requires

```python
billing = BoundedContext("billing", log_after_execution=False)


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

### Acting as someone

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

### Roles, rules, and a check on every call

```python
from sincpro_framework.plugins.auth import AccessCall, Identity, PermissionDenied, security


class LedgerPermission(Permission):
    READ = "ledger.entry.read"


class QueryEntry(DataTransferObject):
    number: str
    owner: str


class CommandClose(DataTransferObject):
    period: str


class Done(DataTransferObject):
    by: str


ledger = BoundedContext("ledger", log_after_execution=False)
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

### Asking without running

A screen that hides what somebody may not do asks the same question that the bus asks.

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
finance = BoundedContext("finance-asking", log_after_execution=False)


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
assert finance_auth.requirements_of(CommandRegisterPayment, bounded_context=finance) is not None
```

### Open, skipping, disabled, the system

```python
with security.as_system("cron: close cash registers"):
    billing(CommandCreditReport(customer="c-1"))

unchecked = AccessControl[BillingPermission](enabled=False)
```

### Hooks

```python
from dataclasses import dataclass

from sincpro_framework.ddd import Entity

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Hook, Hooks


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

### Entrypoints authenticate by themselves

```python
from sincpro_framework.plugins.auth.server import ApiKey
from sincpro_framework.plugins.auth.server.adapters.api_keys import (
    ApiKeyProvider,
    InMemoryApiKeys,
)
from sincpro_framework.plugins.auth.server.adapters.service_tokens import ServiceTokenProvider
from sincpro_framework.entrypoints import Exposure, RpcGateway

api_keys = InMemoryApiKeys()
bot_key = api_keys.issue(
    ApiKey(subject="apikey:ops-bot", permissions=frozenset({BillingPermission.ISSUE_INVOICE}))
)

gated = BoundedContext("billing-gated", log_after_execution=False)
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

### Requirements added at runtime

```python
from sincpro_framework.plugins.auth.access_control.adapters.access_policies import (
    InMemoryAccessPolicies,
)


class CommandRefund(DataTransferObject):
    total: int


payments = BoundedContext("payments", log_after_execution=False)
payments_auth = AccessControl[BillingPermission](
    policies=InMemoryAccessPolicies(),            # True: on the context's store (Redis)
)


@payments.feature(CommandRefund)
@payments_auth.requires(BillingPermission.READ_CREDIT)
class Refund(Feature):
    def execute(self, dto: CommandRefund) -> Answer:
        return Answer(by=security.identity.subject)


payments_auth.on(payments)

clerk = Identity.user("user:ana", tenant="bo", permissions={BillingPermission.READ_CREDIT})
with security.as_system("support raises the bar for refunds in bo"):
    payments_auth.policies.require(CommandRefund, BillingPermission.APPROVE_PAYMENT, tenant="bo")

with security.as_identity(clerk):
    try:
        payments(CommandRefund(total=10), Answer)
    except PermissionDenied as refused:
        assert "billing.payment.approve" in str(refused)
with security.as_identity(clerk.model_copy(update={"tenant": "pe"})):
    assert payments(CommandRefund(total=10), Answer).by == "user:ana"   # pe: the code's alone

assert [one.permissions for one in payments_auth.policies.required("bo")] == [
    {"billing.payment.approve"}]                                         # what a screen lists
```

### An audit trail: what auth publishes

```python
from sincpro_framework.plugins.auth import AccessRefused, AuthEvent
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue

audit_trail: list[AuthEvent] = []
audit = BoundedContext("audit", log_after_execution=False)


@audit.feature([AccessRefused])
class StoreInTrail(Feature):
    def execute(self, dto: AccessRefused) -> None:
        audit_trail.append(dto)  # a project's audit context saves it in its event table


audited = BoundedContext("billing-audited", log_after_execution=False)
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

### Testing

```python
from sincpro_framework.test_environment.unit import AuthProviderContract, RecordingProvider, granting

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

### What it says about itself

```python
described = auth.describe()
assert described.use_cases[f"{__name__}.CommandIssueInvoice"] == "billing.invoice.issue"
assert described.use_cases[f"{__name__}.CommandPrice"] == "open"
assert auth.verify() == []
```

## Reference

### What a use case or a hook declares

| Written | Who may run it |
|---|---|
| nothing | Anybody. `@internal` of the [entrypoints](../../entrypoints/README.md) takes it off every wire |
| `@auth.authenticated` | Whoever is known |
| `@auth.requires(A, B)` | Who meets all of them. Several `requires` add up |
| `auth.any_of(A, B)` | Who meets one |
| `auth.role("ledger.manager", …)` | Who holds one of those roles |
| `auth.rule("its own entry", check)` | Who makes `check(call)` true: it has the `dto`, the `identity`, the `context` and the name of the use case |
| `auth.by_field("direction", {value: permission})` | It depends on a field of the request |
| `auth.assurance(methods=…, max_age=…)` | Who signed in with a second factor, or not long ago |
| `@auth.every_call` | One more question, for every use case of the bus |
| `when_denied=WhenDenied.SKIP` | Who may not does not run it, and gets `None` in place of an error |

### Inside a use case: `self.auth`

| Name | |
|---|---|
| `.identity` | Who is calling. Never `None`: with nobody, `is_anonymous` |
| `.allows(requirement, resource)`, `.has_role(…)` | Yes or no |
| `.check(requirement, resource)` | The same, or `PermissionDenied` |
| `.permitted(permission, resources)` | For many at once |

`security.identity` and `security.credentials` are the same from anywhere: a hook, an adapter.

### Acting as somebody

| Written | For |
|---|---|
| `with security.as_identity(identity)` | A test, and code that already knows who it is |
| `with security.as_system("why")` | A cron, a migration. Everything is allowed, and the reason stays in the log |
| `with security.authenticated_as(billing, credentials)` | What each gateway does with what arrived |

### `AccessControl`

| Option or method | |
|---|---|
| `providers` | Who may know the caller, in order |
| `enabled=False` | Nothing is checked |
| `publisher` | Is told what was refused, and each change of who may do what |
| `policies=True` | An administrator may ask for more of a use case, with `.policies.require(…)`. Never for less |
| `.on(billing)`, `.on(hooks)` | What it guards |
| `.record_rule(…)`, `.field_rule(…)` | Which rows and which fields each one sees and changes: [row and field access](../../core/persistence/access.md) |
| `.may_run(billing, command, identity)`, `.refusal_of(…)` | Whether somebody may, and why not, with nothing run |
| `.describe()`, `.verify()` | Everything that is declared, and what would not work as it is |

### `AuthProvider`: a provider of the project

| Method | Answers |
|---|---|
| `authenticate(credentials)` | An `Identity`; `None` when it is not its kind; `Unauthenticated` when it is and it fails |
| `has_permission(identity, permission, resource, context)` | Yes or no. With none written, what the identity has |
| `permitted(…)`, `scope(identity, aggregate)` | For many resources at once, and the filter of what it may read |
| `security_scheme()`, `challenge()` | How it is described in OpenAPI, and what a 401 says to come back with |
| `outbound_for(identity, audience)` | What to send to another service on behalf of who is calling |

`AuthProviderContract` tests one: what it accepts, what is not its own, and what it refuses.

### What is raised

| Error | On the wires | When |
|---|---|---|
| `Unauthenticated` | 401 | Nobody, or a credential that is not good. `step_up` says what is missing: a second factor |
| `PermissionDenied` | 403 | It is known, and it may not. `requirement` and `reason` say what |
| `EndpointUnavailable` | 503 | Who knows the caller does not answer |

## What it does not do

- **It is not a rule of the business.** Whether an invoice may still be cancelled is of the
  [domain](../../core/domain.md): the answer is the same whoever asks.
- **What is open is open.** A use case that declares nothing runs for anybody who reaches it. `describe()` in a
  test is how a project makes sure that none is forgotten.
- **Being in no catalog is not being guarded.** A gateway decides what is published, and this decides what is
  allowed.
- **It does not read a permission from the context.** What a caller writes in it is not who they are.

[Access control](../../../sincpro_framework/plugins/auth/access_control/entrypoint/access_control.py) ·
[Tests](../../../tests/plugins/auth/test_access_control.py) ·
[Over the wires](../../../tests/plugins/auth/test_entrypoints.py) ·
[Context](../../core/context.md)
