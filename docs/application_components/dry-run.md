# Preview a command

A dry run lets a caller inspect the proposed effects of an operation before committing it. The application supplies the preview behavior. Use the same access policy and relevant state checks as the actual command.

## What can change after a preview?

A preview can show that a command would succeed using the prices, permissions and versions visible now. A second caller may change the record before confirmation. The committing operation must evaluate the relevant checks on the state it will write. A useful preview therefore explains assumptions the caller may need to revisit.

A later execution can observe different state. Treat the preview as a snapshot and revalidate when executing. Define which effects are suppressed and ensure dry-run calls do not claim the identity of a real write.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The Command, and its preview

```python
from sincpro_framework import DataTransferObject, DryRunnable, Feature, Preview, UseFramework


class CommandCreateQuotation(DryRunnable):          # dry_run: bool = False, inherited
    customer: str
    total: int


class ResponseQuotation(DataTransferObject):
    quotation_id: str


sales = UseFramework("sales-dry-run-guide", log_after_execution=False)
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


mailing = UseFramework("mail-dry-run-guide", log_after_execution=False)
sent: list[str] = []


@mailing.feature(CommandSendMail)
class SendMail(Feature):
    def preview(self, dto: CommandSendMail) -> Preview:
        return Preview(text=f"A mail to {dto.to}")

    def execute(self, dto: CommandSendMail) -> None:
        sent.append(dto.to)


assert mailing(CommandSendMail(to="ana@acme.bo")) == Preview(text="A mail to ana@acme.bo")
mailing(CommandSendMail(to="ana@acme.bo", dry_run=False))
assert sent == ["ana@acme.bo"]
```

### Answered in `execute`, run once

```python
from datetime import timedelta


class CommandUpdateDeal(WriteCommand):
    deal_id: int
    stage: str


class ResponseDeal(DataTransferObject):
    deal_id: int


crm = UseFramework("crm-dry-run-guide", log_after_execution=False)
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
