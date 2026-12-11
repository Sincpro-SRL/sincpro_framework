# Attributes on execution spans

Span attributes describe the work of one execution and help trace a request across nested use cases. Select the values that explain the operation and avoid adding sensitive payload fields.

## Which question belongs on a span?

A span describes one execution. Recording the bounded context and operation helps an engineer locate a slow nested call. Copying every DTO field into attributes increases the data exposed by instrumentation. Select fields for a diagnostic question and keep the operation identity consistent across transports.

Attributes can be declared from inputs or outputs and added while executing. Use [observability](observability.md) to correlate these spans with events and errors.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The context

```python
from decimal import Decimal
from enum import StrEnum

from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
from sincpro_framework.observability import traces
from sincpro_framework.observability import field_path


class Environment(StrEnum):
    PRODUCTION = "production"
    TEST = "test"


class CommandSendInvoice(DataTransferObject):
    nit: int | str
    branch_office: int
    point_of_sale: int
    environment: Environment
    xml: bytes = b""


class ResponseSendInvoice(DataTransferObject):
    reception_code: str
    total: Decimal


siat = UseFramework("siat", log_after_execution=False)
```

### Declared: on the class, read off the Command and the Response

```python
@siat.feature(CommandSendInvoice)
@traces.attributes(
    field_path(CommandSendInvoice).nit,  # siat.nit
    field_path(CommandSendInvoice).environment,  # siat.environment
    field_path(ResponseSendInvoice).reception_code,  # siat.reception_code
    namespace="siat",
    branch=field_path(CommandSendInvoice).branch_office,  # siat.branch — named, not derived
    pos=field_path(CommandSendInvoice).point_of_sale,  # siat.pos
)
class SendInvoice(Feature):
    def execute(self, dto: CommandSendInvoice) -> ResponseSendInvoice:
        return ResponseSendInvoice(reception_code="R-77", total=Decimal("15.50"))


answer = siat(
    CommandSendInvoice(
        nit=1020304050, branch_office=0, point_of_sale=1, environment=Environment.TEST
    ),
    ResponseSendInvoice,
)
assert answer is not None and answer.reception_code == "R-77"
```

### By hand, inside `execute`: known only midway

```python
class CommandCreateQR(DataTransferObject):
    merchant_id: str
    amount: Decimal


class ResponseCreateQR(DataTransferObject):
    qr_id: int


payments = UseFramework("payments-qr", log_after_execution=False)


@payments.feature(CommandCreateQR)
@traces.attributes(namespace="payment", merchant_id=field_path(CommandCreateQR).merchant_id)
class CreateQR(Feature):
    def execute(self, dto: CommandCreateQR) -> ResponseCreateQR:
        bank_reference = "BNB-000981"  # what the bank answered
        traces.annotate({"payment.bank_reference": bank_reference, "payment.retried": False})
        return ResponseCreateQR(qr_id=42)


assert payments(CommandCreateQR(merchant_id="M-1", amount=Decimal(10)), ResponseCreateQR)
```

### In an ApplicationService

```python
class CommandIssue(DataTransferObject):
    nit: str


class ResponseIssue(DataTransferObject):
    cuf: str


issuing = UseFramework("issuing", log_after_execution=False)


@issuing.feature(CommandSendInvoice)
class Send(Feature):
    def execute(self, dto: CommandSendInvoice) -> ResponseSendInvoice:
        traces.annotate({"siat.attempt": 1})  # on issuing/CommandSendInvoice
        return ResponseSendInvoice(reception_code="R-1", total=Decimal(1))


@issuing.app_service(CommandIssue)
@traces.attributes(field_path(CommandIssue).nit, field_path(ResponseIssue).cuf, namespace="siat")
class Issue(ApplicationService):
    def execute(self, dto: CommandIssue) -> ResponseIssue:
        sent = self.feature_bus.execute(
            CommandSendInvoice(
                nit=dto.nit, branch_office=0, point_of_sale=0, environment=Environment.TEST
            ),
            ResponseSendInvoice,
        )
        traces.annotate({"siat.reception_code": sent.reception_code})  # on issuing/CommandIssue
        return ResponseIssue(cuf="ABC")


assert issuing(CommandIssue(nit="1020304050"), ResponseIssue)
```

### The rules

```python
class CommandLogin(DataTransferObject):
    access_token: str


assert callable(traces.attributes(field_path(CommandLogin).access_token, namespace="auth"))
```

### Nothing here can fail a use case

```python
traces.annotate({"payment.order": "O-1", "payment.payload": {"not": "a span value"}})
```
