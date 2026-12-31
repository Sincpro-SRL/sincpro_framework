# Idempotency

A write declared idempotent runs once for each request, however many times the request arrives. The first
one runs and its answer is stored; a repetition gets that answer and runs nothing. `@billing.idempotency`
on the use case is all it takes, and it holds across replicas, over any wire.

## The problem: the answer that never arrived

A customer pays, the charge commits, and the connection drops before the answer reaches the phone. The
application says that something went wrong and offers to try again. The second attempt is a second
charge. Asking first whether it was already done does not help: the retry may arrive while the first one
is still running on another replica, and both of them see that nothing was done yet.

## The engineering concept

- An operation is **idempotent** when running it twice leaves what running it once left. A read is, by
  nature. A charge has to be made so, with a key that says *this is the same request*.
- Over HTTP that key is the
  [`Idempotency-Key`](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) header.
  Amazon explains how to choose it in
  [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/).
- For messages it is the
  [idempotent consumer](https://microservices.io/patterns/communication-style/idempotent-consumer.html)
  (Richardson).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A unique constraint | The second insert is refused by the database | Exact and simple. The caller gets an error, not the answer it lost |
| Check, run, remember | Asks a table, runs, writes that it ran | Two that arrive together both find nothing |
| [Stripe](https://docs.stripe.com/api/idempotent_requests) | The answer is stored under the key for a day | The caller is replayed the first answer. A service of its own behind the API |
| Exactly-once of a broker | The broker does not deliver twice | Between broker and consumer. The effect outside is still yours |

## How Sincpro does it, and why

- **It claims first.** The key is taken with one atomic operation, and only who takes it runs. Two that
  arrive together are told apart there, on whatever replica they are.
- **The Command says what identifies it**, with a method: `idempotency_key()`. Without one, it is the
  `Idempotency-Key` the transport brought, and without that, the whole Command.
- **A key belongs to somebody.** The tenant and the user are part of it, so one customer's `r-1` is not
  another's. The same key with other values is refused: it is a mistake of the caller and not a retry.
- **What failed can be tried again.** An error releases the key. Only an answer is replayed.
- **It is inside the use case.** The bus still says who is calling and what they may do, so an answer is
  replayed only to who may ask for it.
- **Two levels of promise, by their name.** On the store of the context, *once* holds unless a replica
  dies between the write and its record. With `exactly_once(records)`, the answer is written in the
  transaction of the write, and both are there or neither is.

```mermaid
sequenceDiagram
    participant Phone
    participant One as Replica 1
    participant Store as Records
    participant Two as Replica 2
    Phone->>One: charge, key r-1
    One->>Store: claim r-1
    Store-->>One: yours
    One->>One: execute
    Note over Phone: the connection drops
    Phone->>Two: charge, key r-1
    Two->>Store: claim r-1
    Store-->>Two: taken, still running
    One->>Store: completed, with its answer
    Two->>Store: ask again
    Store-->>Two: the answer
    Two-->>Phone: the answer of the first one
```

## Executable example

### Once per request

```python
from datetime import timedelta

from sincpro_framework import DataTransferObject, DryRunnable, Feature, Preview, BoundedContext
from sincpro_framework.data_layer.caching import IdempotencyOutcome, KeyReused

payments = BoundedContext("payments", log_after_execution=False)
paid: list[str] = []


class CommandPay(DataTransferObject):
    request_id: str
    amount: int

    def idempotency_key(self) -> str:                       # what identifies one request
        return self.request_id


class ResponsePay(DataTransferObject):
    payment_id: str


@payments.feature(CommandPay)
@payments.idempotency                                       # the answer is replayed for a day
class Pay(Feature):
    def execute(self, dto: CommandPay) -> ResponsePay:
        paid.append(dto.request_id)
        return ResponsePay(payment_id=f"pay-{len(paid)}")


first = payments(CommandPay(request_id="r-1", amount=10), ResponsePay)
again = payments(CommandPay(request_id="r-1", amount=10), ResponsePay)
assert first == again and paid == ["r-1"]

try:
    payments(CommandPay(request_id="r-1", amount=99), ResponsePay)      # the key of another request
except KeyReused:
    pass
else:
    raise AssertionError("one key was taken for two payments")
```

### For how long, and what a duplicate does meanwhile

```python
class CommandIssueReceipt(DataTransferObject):
    request_id: str
    total: int

    def idempotency_key(self) -> str:
        return self.request_id


class ResponseIssueReceipt(DataTransferObject):
    number: int


receipts = BoundedContext("receipts", log_after_execution=False)
issued: list[int] = []


@receipts.feature(CommandIssueReceipt)
@receipts.idempotency(
    expires_after=timedelta(minutes=2),        # a retry of the network, not a person who asks again
    in_progress_for=timedelta(minutes=1),      # a claim left by a replica that died expires
    wait_for_completion=timedelta(seconds=5),  # one that arrives meanwhile waits for the answer
    vary_by="pos_id",                          # beside the tenant and the user, always in the key
)
class IssueReceipt(Feature):
    def execute(self, dto: CommandIssueReceipt) -> ResponseIssueReceipt:
        issued.append(dto.total)
        return ResponseIssueReceipt(number=len(issued))


order = CommandIssueReceipt(request_id="r-1", total=10)
with receipts.context({"tenant_id": "acme"}):
    assert receipts(order, ResponseIssueReceipt) == receipts(order, ResponseIssueReceipt)
with receipts.context({"tenant_id": "globex"}):
    receipts(order, ResponseIssueReceipt)                 # another company's r-1 is another request
assert issued == [10, 10]
```

### Tell the caller that nothing was written

```python
charge = CommandPay(request_id="r-2", amount=10)
assert payments.idempotency.completed(charge) is False       # confirming it writes
with payments.idempotency.outcomes() as seen:
    payments(charge, ResponsePay)
    payments(charge, ResponsePay)
assert seen == [IdempotencyOutcome.CLAIMED, IdempotencyOutcome.REPLAYED]
assert payments.idempotency.completed(charge) is True        # confirming it again replays
```

### Every write of a service, declared once

A command that can be [previewed](../dry-run.md) claims nothing while it only shows what it would do.

```python
class WriteCommand(DryRunnable):
    dry_run: bool = True                                     # previewed unless said otherwise


class CommandRefund(WriteCommand):
    request_id: str
    amount: int


class ResponseRefund(DataTransferObject):
    refunded: int


refunds = BoundedContext("refunds", log_after_execution=False)
refunds.idempotency.declare_for(WriteCommand, expires_after=timedelta(minutes=2))
refunded: list[int] = []


@refunds.feature(CommandRefund)
class Refund(Feature):                                       # declares nothing itself
    def execute(self, dto: CommandRefund) -> ResponseRefund | Preview:
        if dto.dry_run:
            return Preview(text=f"Refund {dto.amount}")
        refunded.append(dto.amount)
        return ResponseRefund(refunded=dto.amount)


refunds(CommandRefund(request_id="f-1", amount=5))                    # a preview: nothing claimed
refunds(CommandRefund(request_id="f-1", amount=5, dry_run=False))
refunds(CommandRefund(request_id="f-1", amount=5, dry_run=False))     # replayed
assert refunded == [5]
```

### Exactly once, in the transaction of the write

The repository and the records are on the same database, so the answer is stored in the unit of work that
stores the receipt.

```python
from dataclasses import dataclass

from sqlalchemy import Column, Integer
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Database,
    DatabaseIdempotencyRecords,
    Repository,
    map_aggregates,
    template_table,
)
from sincpro_framework.ddd import Entity


@dataclass
class Receipt(Entity):
    total: int = 0


tables = registry()
receipt_table = template_table.entity_table(
    "receipt", tables.metadata, Column("total", Integer, nullable=False)
)
records_table = template_table.idempotency_table("idempotency", tables.metadata)  # in its migrations
map_aggregates(tables, {Receipt: receipt_table})
database = Database("sqlite://")
tables.metadata.create_all(database.engine)

ledger = BoundedContext("ledger", log_after_execution=False)
ledger.add_dependency("repository", Repository(database))
records = DatabaseIdempotencyRecords(database, records_table)


@ledger.feature(CommandIssueReceipt)
@ledger.idempotency.exactly_once(records)
class IssueLedgerReceipt(Feature):
    def execute(self, dto: CommandIssueReceipt) -> ResponseIssueReceipt:
        with self.repository.context() as unit:            # joins the unit the records opened
            unit.save(Receipt(total=dto.total))
        return ResponseIssueReceipt(number=self.repository.count(Receipt).value)


written = ledger(CommandIssueReceipt(request_id="r-9", total=10), ResponseIssueReceipt)
replayed = ledger(CommandIssueReceipt(request_id="r-9", total=10), ResponseIssueReceipt)
assert written == replayed and Repository(database).count(Receipt).value == 1
```

## Reference

### Declaring it

| Written | Effect |
|---|---|
| `@ledger.idempotency` on the use case | Once per request, in the store of the [context](../../core/context.md#store-selection) |
| `@ledger.idempotency.exactly_once(records)` | The answer in the transaction of the write |
| `ledger.idempotency.declare_for(Command, …)` | Every use case whose Command is of that type. One that declares its own keeps it |
| `from sincpro_framework import idempotency` | The same for the whole service: `idempotency.declare_for(…)` reaches every bus |
| `idempotency_key(self)` on the Command | What identifies a request: a value, or a tuple of them |

| Option | Default | Effect |
|---|---|---|
| `expires_after` | a day | How long the answer is replayed |
| `in_progress_for` | a minute | How long a claim holds with no answer. It has to outlive the longest run |
| `wait_for_completion` | none | How long one that arrives meanwhile waits, before it is refused |
| `vary_by` | | Keys of the context that also separate one request from another |

The use case has to declare the type it answers, and its `execute` is synchronous: the answer is read
back as that type. The asynchronous bus runs it as any other.

### The key

It has the name of the bus, the Command, whose it is and what identifies it, in this order: the Command's
`idempotency_key()`, the `Idempotency-Key` the transport brought, or every field of the Command. The
whole Command is compared too.

### What a repetition gets

| The first one | The second one gets |
|---|---|
| Completed, same values | Its answer. Nothing runs |
| Completed or running, other values | `KeyReused`: 422 over HTTP |
| Still running | Its answer if it comes within `wait_for_completion`, or `AlreadyInProgress`: 409, and the time to come back |
| Failed | It runs |
| Died with its replica | It runs, once `in_progress_for` has passed |

### Asking about it

| Name | What it answers |
|---|---|
| `ledger.idempotency.completed(dto)` | Whether running it now would replay an answer |
| `with ledger.idempotency.outcomes() as seen:` | What each run did: `CLAIMED`, `REPLAYED`, `IN_PROGRESS`, `KEY_REUSED` |
| `ledger.idempotency.run(key, function, policy, codec)` | Once per key, around anything that is no use case |
| `ledger.idempotency.policies()` | Which use cases declared it, and how |

### Records

| Where | Promise |
|---|---|
| The store of the context: memory, Redis, Valkey, Memcached, DynamoDB | Once, but for a replica that dies after the write and before its record |
| `DatabaseIdempotencyRecords(database, table)` | Exactly once, for what is written on that database |
| An `IdempotencyRecords` of the project's | What it keeps: prove it with `IdempotencyRecordsContract` |

## What it does not do

- **It does not reach another service.** A payment sent to a bank is not undone by your transaction. Hand
  the bank the same key, if it takes one, and ask it before sending again.
- **It does not tell a retry from a person who wants two.** That is the key's work. A key made of the time
  of the request makes each retry a new one.
- **It does not remember forever.** Past `expires_after` the same request runs again, so choose a time
  longer than the retries of the caller. A natural key with a unique constraint has no such end.
- **It is not needed for a read**, and is refused by none: a repeated read changes nothing.

[Implementation](../../../sincpro_framework/data_layer/caching/services/idempotency.py) ·
[Tests](../../../tests/data_layer/caching/test_idempotency.py) ·
[Exactly once, on a database](../../../tests/data_layer/orm/test_idempotency_records.py) ·
[Cache](cache.md) · [Leases](leases.md) · [Queue inbox](../../entrypoints/queue.md)
