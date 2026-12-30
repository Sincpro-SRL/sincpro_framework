# Authentication and authorization

Authentication resolves who made a call. Authorization determines whether that identity may execute a particular operation. Application policy may also limit rows, fields and state transitions. Establish these at their respective boundaries, then test the real entrypoint and the use case.

Use [inbound authentication](authentication.md) for credentials a service accepts, [OAuth clients](oauth-client.md) for credentials it presents, [grants](grants.md) to resolve role-backed permissions, [accounts](accounts.md) for identities owned by the service, and [tenancy](tenancy.md) for company scope. Not sure which of them your case needs? Start at
[how callers stay signed in and which tenant they work in](choosing.md).

<a id="authorizing-an-operation"></a>

## Compose the three decisions

| Decision | Wiring | How to test |
|---|---|---|
| Which identity a credential represents | Configure a provider on `AccessControl` and attach it to the bounded context. | Call the entrypoint with an invalid credential and an accepted one. |
| Whether the identity can invoke the operation | Declare `authenticated` or the required permission and applicable rules. The default declaration model treats an undeclared operation as open. | Test an authenticated identity without permission separately from an unauthenticated request. |
| Which record or transition is allowed | Apply repository scope and business policy within the authorized operation. | Call an allowed operation with an out-of-scope record ID and then a record the caller is allowed to change. |

Review exposure and authorization independently. A gateway's published catalog determines what
a caller can discover and address. Authorization runs when the caller attempts the operation.
Use [tenancy](tenancy.md) for company and membership decisions and
[repository access](../../core/persistence/access.md) for constraints on the data.

[Access control implementation](../../../sincpro_framework/plugins/auth/access_control/entrypoint/access_control.py) ·
[HTTP authentication and permission tests](../../../tests/entrypoints/adapters/fastapi/test_fastapi_call_path.py)

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Permissions of a bounded context

```python
from collections.abc import Mapping
from typing import Any

from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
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

### Asking without running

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

### The data a caller may touch: record rules and field rules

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

### An audit trail: what auth publishes

```python
from sincpro_framework.plugins.auth import AccessRefused, AuthEvent
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue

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

### Requirements added at runtime

```python
from sincpro_framework.plugins.auth.access_control.adapters.access_policies import (
    InMemoryAccessPolicies,
)


class CommandRefund(DataTransferObject):
    total: int


payments = UseFramework("payments", log_after_execution=False)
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
