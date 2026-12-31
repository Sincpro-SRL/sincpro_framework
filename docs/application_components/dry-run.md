# Preview a command

A command that can be previewed is asked twice: once to say what it would do, and once to do it. It is the same command,
with `dry_run=True` the first time. The use case answers with a text, and nothing is written.

## The problem: the assistant that was about to send three hundred mails

A salesperson asks an assistant to remind every customer who owes money. The assistant has a tool that sends mails, and
it calls it. Before it does, somebody wants to read which mails, to whom and with what amount.

A window that says "Are you sure?" does not serve: the assistant has no window. A text written by the assistant does not
either, because it says what the assistant believes that the server will do. Only the server knows that eleven of those
customers paid this morning.

## The engineering concept

- **A field of the request asks for the answer without the effect.** Google calls it
  [`validate_only`](https://google.aip.dev/163), and Kubernetes
  [`dryRun`](https://kubernetes.io/docs/reference/using-api/api-concepts/#dry-run).
- **A preview is not a promise.** Between the two calls somebody else may pay, or change the price. The second call
  asks its rules again, over what is there then.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A confirmation in the screen | The browser writes the text | Nothing to do in the server. It says what the browser knows, and who is not a browser does not see it |
| Doing it and undoing it | A transaction that is rolled back | It shows exactly what happens in the database. A mail that went out does not come back |
| A plan that is stored and then applied ([Terraform](https://developer.hashicorp.com/terraform/cli/commands/plan)) | The second step does exactly what the first one showed, or refuses | The most exact. The plan has to be stored, and compared with what is there |
| A field in the request | The same operation answers what it would do | One contract, for any client. Each operation has to know how to say it |

## How Sincpro does it, and why

- **It is the same Command.** `class CommandCreateQuotation(DryRunnable)` has the field, and the
  [contract](../entrypoints/contracts.md) says so. A screen, a tool of an assistant and another service ask in the same
  way.
- **What it would do is written beside what it does.** `preview(dto)` and `execute(dto)` are two methods of the same
  Feature. The bus calls one or the other, so `execute` never has an `if`.
- **It is a call like any other.** It has the same permissions, the same interceptors and the same trace. Who may not
  do it may not preview it.
- **It does not count as done.** The [metrics](metrics.md) do not add it, and it does not claim the
  [idempotency](reliability/idempotency.md) key of the real one.
- **The project says which of the two is the default.** For what an assistant calls, a base whose `dry_run` is `True`:
  whoever wants the effect has to say it.

```mermaid
sequenceDiagram
    actor Person
    participant Assistant
    participant Bus
    participant Feature
    Assistant->>Bus: CommandSendMail(to="ana", dry_run=True)
    Bus->>Feature: preview: reads, validates, writes nothing
    Feature-->>Assistant: Preview("A mail to ana, for 1,150")
    Assistant->>Person: shows the text
    Person-->>Assistant: yes
    Assistant->>Bus: CommandSendMail(to="ana", dry_run=False)
    Bus->>Feature: execute: asks its rules again, and sends it
```

## Executable example

### The Command, and its preview

```python
from sincpro_framework import DataTransferObject, DryRunnable, Feature, Preview, BoundedContext


class CommandCreateQuotation(DryRunnable):          # dry_run: bool = False, inherited
    customer: str
    total: int


class ResponseQuotation(DataTransferObject):
    quotation_id: str


sales = BoundedContext("sales-dry-run-guide", log_after_execution=False)
written: list[str] = []


@sales.feature(CommandCreateQuotation)
class CreateQuotation(Feature):
    def preview(self, dto: CommandCreateQuotation) -> Preview:          # validates, reads
        return Preview(text=f"Quotation for {dto.customer}, Bs {dto.total}")

    def execute(self, dto: CommandCreateQuotation) -> ResponseQuotation:  # writes
        written.append(dto.customer)
        return ResponseQuotation(quotation_id=f"Q-{len(written)}")


shown = sales(CommandCreateQuotation(customer="Juan", total=1150, dry_run=True), Preview)
assert shown.text == "Quotation for Juan, Bs 1150" and written == []

done = sales(CommandCreateQuotation(customer="Juan", total=1150), ResponseQuotation)
assert done.quotation_id == "Q-1" and written == ["Juan"]
```

### Several use cases, one preview

```python
from sincpro_framework import ApplicationService


class CommandCreateContact(DryRunnable):
    name: str


class ResponseContact(DataTransferObject):
    contact_id: str


class CommandSell(DryRunnable):
    customer: str
    total: int


class ResponseSold(DataTransferObject):
    contact_id: str
    quotation_id: str


selling = sales.fresh()                           # a new generation of the bus, not built yet


@selling.feature(CommandCreateContact)
class CreateContact(Feature):
    def preview(self, dto: CommandCreateContact) -> Preview:
        return Preview(text=f"Contact {dto.name}")

    def execute(self, dto: CommandCreateContact) -> ResponseContact:
        written.append(f"contact {dto.name}")
        return ResponseContact(contact_id=f"C-{dto.name}")


@selling.app_service(CommandSell)
class Sell(ApplicationService):
    def preview(self, dto: CommandSell) -> Preview:
        contact = self.feature_bus(CommandCreateContact(name=dto.customer, dry_run=True), Preview)
        quotation = self.feature_bus(
            CommandCreateQuotation(customer=dto.customer, total=dto.total, dry_run=True), Preview
        )
        return Preview(text=f"{contact.text}; then {quotation.text}")

    def execute(self, dto: CommandSell) -> ResponseSold:
        contact = self.feature_bus(CommandCreateContact(name=dto.customer), ResponseContact)
        quotation = self.feature_bus(
            CommandCreateQuotation(customer=dto.customer, total=dto.total), ResponseQuotation
        )
        return ResponseSold(contact_id=contact.contact_id, quotation_id=quotation.quotation_id)


written.clear()
told = selling(CommandSell(customer="Juan", total=1150, dry_run=True), Preview)
assert told.text == "Contact Juan; then Quotation for Juan, Bs 1150" and written == []
```

### Previewed by default

```python
class WriteCommand(DryRunnable):
    dry_run: bool = True                          # previewed unless the caller says dry_run=False


class CommandSendMail(WriteCommand):
    to: str


mailing = BoundedContext("mail-dry-run-guide", log_after_execution=False)
sent: list[str] = []


@mailing.feature(CommandSendMail)
class SendMail(Feature):
    def preview(self, dto: CommandSendMail) -> Preview:
        return Preview(text=f"A mail to {dto.to}")

    def execute(self, dto: CommandSendMail) -> None:
        sent.append(dto.to)


assert mailing(CommandSendMail(to="ana@acme.example")) == Preview(text="A mail to ana@acme.example")
mailing(CommandSendMail(to="ana@acme.example", dry_run=False))
assert sent == ["ana@acme.example"]
```

### Answered in `execute`, run once

```python
from datetime import timedelta


class CommandUpdateDeal(WriteCommand):
    deal_id: int
    stage: str


class ResponseDeal(DataTransferObject):
    deal_id: int


crm = BoundedContext("crm-dry-run-guide", log_after_execution=False)
crm.idempotency.declare_for(WriteCommand, expires_after=timedelta(minutes=2))
moved: list[str] = []


@crm.feature(CommandUpdateDeal)
class UpdateDeal(Feature):
    def execute(self, dto: CommandUpdateDeal) -> ResponseDeal | Preview:
        if dto.dry_run:
            return Preview(text=f"Deal {dto.deal_id} moves to {dto.stage}")
        moved.append(dto.stage)
        return ResponseDeal(deal_id=dto.deal_id)


with crm.context({"tenant_id": "acme", "user_id": "ana"}):
    assert crm(CommandUpdateDeal(deal_id=7, stage="won")) == Preview(
        text="Deal 7 moves to won"
    )
    crm(CommandUpdateDeal(deal_id=7, stage="won", dry_run=False))
    crm(CommandUpdateDeal(deal_id=7, stage="won", dry_run=False))     # a retry: replayed
assert moved == ["won"]
```

## Reference

| Name | What it is |
|---|---|
| `DryRunnable` | The base of the Command: it adds `dry_run: bool = False` |
| `def preview(self, dto) -> Preview` | The method that answers when `dry_run` is `True`. In a Feature and in an ApplicationService |
| `Preview(text=..., data={...})` | The answer: what a person reads, and values for a screen that wants to draw them |
| A handler with no `preview` | The bus calls `execute`, which looks at `dto.dry_run` and decides |
| `Delete`, `Archive`, `Restore`, `Purge`, `Import` of the [operations of a record](records.md) | They already have it: what would go, how many, which rows of a file are wrong |

## What it does not do

- **It is not a promise.** What was true in the preview may not be in the execution. That is why the second call asks
  everything again.
- **Nobody stops a `preview` that writes.** It is your code. One that only reads can open its unit of work with
  [`read_only=True`](../core/persistence/transactions.md), and then a write is refused.
- **It does not ask the person.** Showing the text and waiting for a yes is of the client. If the answer may take a day,
  it is a step of a [pipeline](pipelines.md) or an [interaction](interactions.md).
- **It is not for a form.** What is computed while somebody types is asked with `PreviewEntity`, of the
  [operations of a record](records.md).

[Implementation](../../sincpro_framework/sincpro_abstractions.py) · [Tests](../../tests/core/bus/test_dry_run.py) ·
[Use cases](../core/features.md) · [Record operations](records.md)
