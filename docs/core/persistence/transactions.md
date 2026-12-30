# Transactions, concurrency and recovery

The unit of work defines when changes commit together. Open it at the use case that owns an invariant. Joining an existing database unit and invoking a different database are different operations. Use a separate integration protocol to reconcile effects that cannot share a commit.

Check contention at the actual database boundary. Aggregate versions detect stale writes where mapped. Locks can serialize particular critical sections. Constraints protect invariants across writers. A read followed by a write needs an explicit concurrency strategy when another transaction can change the decision.

A callback after commit is downstream of the durable decision. Failure there cannot roll the decision back. Sequence numbers, externally published facts and response retry each need an explicit recovery rule. The examples exercise transaction scope, contention, callbacks and calls across use cases.

<a id="join-and-commit"></a>

## Join and commit boundaries

| Operation | Effect in the SQLAlchemy adapter |
|---|---|
| Enter the outer repository `context()` | Open a session/unit of work using the requested options |
| Enter another repository context on the same database | Join the unit in play when compatible |
| Call a Feature that uses a repository on the same database | Its repository can join the unit in play |
| Request `separate=True` | Open an independent unit. The database and pool must support the concurrent connections. |
| Raise from the outer unit | Roll back the transaction |
| Catch a refused write and go on in the block | Refused: the write undid the unit whole. Give what may be refused a `savepoint()` of its own |
| Finish the outer unit successfully | Commit under the selected write mode; eligible commit callbacks run afterwards |
| Keep the repository handed to a block and use it after the block | It goes on as the outer one: each call commits on its own, and its `context()` opens a new unit |

The default saved-write policy persists changes passed to repository operations. The
`Writes.CHANGED` mode delegates a larger set of changes to SQLAlchemy's tracking. Review
hooks and aggregate cascades before changing it. Prefer database constraints and a concurrency
test for operations such as allocating a receipt or closing a posting period.

[SQLAlchemy unit of work](../../../sincpro_framework/data_layer/orm/sqlalchemy/services/workflows/unit_of_work.py) ·
[Transaction tests](../../../tests/data_layer/orm/)

## Why editing one invoice line can conflict with editing another

Suppose an invoice has a limit of 100 and its lines currently total 80. Two callers load
the same invoice. Each adds 15 to a different line. Each computes a valid total of 95.
If the database checked only the two edited rows, both writes could succeed and the total
would become 110. The invariant belongs to the invoice as a whole.

In the SQLAlchemy adapter, saving a root with changed owned parts also checks and advances
the root version. The second writer can receive `StaleAggregate` even when the two callers
touched different lines. Reload the root and evaluate the business decision again. Saving
a child directly checks that child's write; operations that enforce an invoice-wide rule
must go through the invoice. A larger aggregate therefore has a real operational cost:
more edits can contend for the same version.

## What removing a child from a collection means

Removing an invoice line from an edited invoice expresses a decision about that line.
An invoice line absent from a filtered read conveys much less: the query may simply have
excluded it. Treating every missing row as a deletion would let editing a partial view
destroy data the editor never saw.

For owned relations the adapter tracks what was read and plans the cascade before flushing.
The default orphan policy refuses a removal that needs an explicit decision.
Declare `Orphans.DELETE` for a part that should cease to exist or `Orphans.DETACH`
when the child can survive without the parent and the mapping allows that. A reference
to an independently managed aggregate can declare `owned=False`. Check both replacement
of the collection and removal of the root when choosing a policy.

[Cascade implementation](../../../sincpro_framework/data_layer/orm/sqlalchemy/services/cascade.py) ·
[Cascade and aggregate version tests](../../../tests/data_layer/orm/test_cascade.py)

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The unit of work

```python
from dataclasses import dataclass, field

from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework.ddd import Entity
from sincpro_framework.data_layer.orm import Database, Isolation, Repository, map_aggregates, template_table


@dataclass
class Movement(Entity):
    account_id: str = ""
    amount: int = 0                                  # minor units, never a float
    memo: str = ""


@dataclass
class Account(Entity):
    holder: str = ""
    balance: int = 0
    movements: list[Movement] = field(default_factory=list)

    def withdraw(self, amount: int, memo: str) -> None:
        self.balance -= amount
        self.movements = [*self.movements, Movement(amount=-amount, memo=memo)]


treasury = registry()
account_table = template_table.entity_table(
    "account",
    treasury.metadata,
    Column("holder", Text, nullable=False, unique=True),
    Column("balance", Integer, nullable=False),
    CheckConstraint("balance >= 0", name="balance_never_negative"),
)
movement_table = template_table.entity_table(
    "movement",
    treasury.metadata,
    Column("account_id", Text, ForeignKey("account.id"), nullable=False),
    Column("amount", Integer, nullable=False),
    Column("memo", Text, nullable=False),
)
map_aggregates(treasury, {Account: account_table, Movement: movement_table})

database = Database("sqlite:///treasury.sqlite3", enforce_foreign_keys=True)
treasury.metadata.create_all(database.engine)
repository = Repository(database)
```

```python
with repository.context(isolation=Isolation.SERIALIZABLE) as unit:
    unit.save(Account(holder="ana", balance=100))
    unit.save(Account(holder="bob", balance=50))

with repository.context(read_only=True) as unit:      # a report: any write is refused
    assert unit.count(Account).value == 2
```

```python
from sincpro_framework.data_layer.orm import Writes

with repository.context() as unit:
    forgotten = unit.get_by(Account, holder="bob")
    forgotten.balance = 0                              # never saved: put back, and logged
assert repository.get_by(Account, holder="bob").balance == 50

with repository.context(writes=Writes.CHANGED) as unit:
    unit.get_by(Account, holder="bob").holder = "bob"  # written by the commit, saved or not
```

### The aggregate, whole

```python
with repository.context() as unit:
    ana = unit.get_by(Account, holder="ana")
    ana.withdraw(30, "rent")
    unit.save(ana)                                     # the account and its new movement
    ana.withdraw(5, "coffee")                          # after the save: put back, and logged

[rent] = repository.fetch_all(Movement).items
assert (rent.amount, rent.account_id) == (-30, ana.id)
assert ana.balance == 70
```

A save writes the root and its parts as they are then. What the block changes afterwards, or never
saves — a value assigned, one changed inside, a line added to a relation or taken out of it — is
put back when the block ends, and one warning names the classes. Another aggregate reached through
the root is not a part of it: `invoice.customer.name = "…"` is written by the save of the customer.

### Locks and isolation

A read asked `for_update=True` claims the rows it hands over, and no other, until the block ends:

| Read | Rows it holds |
|---|---|
| `get(…)`, `get_by(…)`, `one(…)` | That record |
| `first(…)` | The first one, whatever page the criteria asks for |
| `search(…)` | The page: as many as the criteria's `limit` |
| `search(…)` with a `grouping` | The first `limit` of each group: one job of each customer, say |

What it does with a row another block holds is asked on the same call: with nothing else it waits, and
answers what is there once the wait is over; `skip_locked=True` goes on past it, so the workers of one
queue never take the same record; `nowait=True` raises `TimedOut` at once.

A claimed record is handed over as its row is then. One the block had read before, and somebody else
wrote since, is read again — its parts too; one the block changed meanwhile, without saving it, is
`StaleAggregate`, because the change was decided over what is no longer there.

A claim is refused outside `context()`, where nothing would hold it, and inside a preview. SQLite has
no row locks: the read answers the same and holds nothing.

```python
with repository.context() as unit:
    locked = unit.get_by(Account, holder="bob", for_update=True)    # ours until the commit
    locked.withdraw(20, "groceries")
    unit.save(locked)
```

### What the engine refuses

```python
from sincpro_framework.ddd import exceptions

try:
    repository.save(Account(holder="ana", balance=1))
    raise AssertionError("a second ana should have been refused")
except exceptions.DuplicateAggregate:
    pass

overdrawn = repository.get_by(Account, holder="bob")
overdrawn.balance = -1
try:
    repository.save(overdrawn)
    raise AssertionError("the table refuses a negative balance")
except exceptions.ConstraintViolation as refused:
    assert "a rule the table holds" in str(refused)
```

A refused write undoes its unit of work, and the records in hand still answer, so whoever
catches the error can say which one it was, or correct it and save it again:

| The record was | Once its unit of work was undone |
|---|---|
| Read in the block | As it was read: what the block did to it is undone with the block |
| Changed by the caller, then saved in the block | As the caller had it, its changes still to be saved |
| New | New again, never stored |

What it recorded meanwhile is undone too: its event is told by the save that stands.

```python
assert (overdrawn.holder, overdrawn.balance) == ("bob", -1)      # in hand, still to be saved
overdrawn.balance = 30
repository.save(overdrawn)

with repository.context() as unit:
    try:
        with unit.savepoint():                                    # only this part is undone
            unit.save(Account(holder="ana", balance=1))
    except exceptions.DuplicateAggregate:
        assert unit.count(Account).value == 2                     # and the unit goes on
```

`MemoryRepository` refuses the same writes with the same errors, so a Feature that catches one is
tested without a database. Two things differ: it has no `savepoint()`, and a refused write leaves
its block open, where a database ends it.

```python
def pay_rent() -> None:
    with repository.context(isolation=Isolation.SERIALIZABLE) as unit:
        account = unit.get_by(Account, holder="ana")
        account.withdraw(10, "rent")
        unit.save(account)


repository.retrying(pay_rent)
assert repository.get_by(Account, holder="ana").balance == 60
```

### After the commit

```python
told: list[str] = []

with repository.context() as unit:
    bob = unit.get_by(Account, holder="bob")
    bob.withdraw(5, "coffee")
    unit.save(bob)
    unit.after_commit(lambda: told.append(f"bob paid, balance {bob.balance}"))
    assert told == []                                  # not yet: this can still be undone

assert told == ["bob paid, balance 25"]

try:
    with repository.context() as unit:
        unit.after_commit(lambda: told.append("never told"))
        unit.after_rollback(lambda: told.append("undone, let go"))
        raise RuntimeError("the gateway is down")
except RuntimeError:
    pass
assert told[-1] == "undone, let go"
```

### Writes past the aggregate

```python
@dataclass
class Rate(Entity):
    currency: str = ""
    per_usd: int = 0


rates = registry()
rate_table = template_table.entity_table(
    "rate",
    rates.metadata,
    Column("currency", Text, nullable=False, unique=True),
    Column("per_usd", Integer, nullable=False),
)
map_aggregates(rates, {Rate: rate_table})
rates.metadata.create_all(database.engine)

first = repository.upsert(
    [Rate(currency="BOB", per_usd=696), Rate(currency="EUR", per_usd=92)], on=("currency",)
)
again = repository.upsert(Rate(currency="BOB", per_usd=697), on=("currency",))   # overwritten
untouched = repository.upsert(Rate(currency="EUR", per_usd=1), on=("currency",), update=())
assert (first.written, again.written, untouched.skipped) == (2, 1, 1)
assert repository.get_by(Rate, currency="BOB").per_usd == 697
```

```python
from sincpro_framework.ddd import Condition, Criteria, Operator

small = Criteria(selection=Condition(field="amount", operator=Operator.GT, value=-10))
assert repository.update_all(Movement, small, {"memo": "petty cash"}) == 1
assert repository.remove_all(Movement, small) == 1
```

Inside a block, the records in hand that `update_all` reaches say what it wrote at once. Whatever
else had changed on them is still to be saved.

### Several use cases, one transaction

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework

repository.save([Account(holder="carla", balance=100), Account(holder="dan", balance=0)])
treasury_bus = UseFramework("treasury", log_after_execution=False)
treasury_bus.add_dependency("repository", repository)


class CommandMove(DataTransferObject):
    holder: str
    amount: int                                      # negative takes, positive gives


class ResponseMove(DataTransferObject):
    balance: int


class CommandTransfer(DataTransferObject):
    source: str
    target: str
    amount: int


class ResponseTransfer(DataTransferObject):
    source_balance: int


@treasury_bus.feature(CommandMove)
class Move(Feature):
    repository: Repository

    def execute(self, dto: CommandMove) -> ResponseMove:
        account = self.repository.get_by(Account, holder=dto.holder)
        account.withdraw(-dto.amount, "transfer")
        self.repository.save(account)                # joins the unit of work in play
        return ResponseMove(balance=account.balance)


@treasury_bus.app_service(CommandTransfer)
class Transfer(ApplicationService):
    repository: Repository

    def execute(self, dto: CommandTransfer) -> ResponseTransfer:
        with self.repository.context(isolation=Isolation.SERIALIZABLE):
            self.feature_bus(CommandMove(holder=dto.target, amount=dto.amount), ResponseMove)
            taken = self.feature_bus(
                CommandMove(holder=dto.source, amount=-dto.amount), ResponseMove
            )
        return ResponseTransfer(source_balance=taken.balance)


done = treasury_bus(CommandTransfer(source="carla", target="dan", amount=40), ResponseTransfer)
assert done.source_balance == 60

try:
    treasury_bus(CommandTransfer(source="carla", target="dan", amount=500), ResponseTransfer)
    raise AssertionError("carla cannot give what she does not have")
except exceptions.ConstraintViolation:
    pass
assert repository.get_by(Account, holder="dan").balance == 40     # the credit was undone too
```

### Numbers without gaps

```python
from sincpro_framework.data_layer.orm import template_table
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.numbering import DatabaseNumbering

counters = template_table.numbering_table("numbering", treasury.metadata)
treasury.metadata.create_all(database.engine)
numbering = DatabaseNumbering(database, counters)

with repository.context():
    batch = numbering.take("F", count=3, scope="branch-1/2026")    # one write, three numbers
assert batch == range(1, 4)

try:
    with repository.context():
        numbering.take("F", count=2, scope="branch-1/2026")
        raise RuntimeError("the invoices failed")
except RuntimeError:
    pass

with repository.context():
    assert numbering.next_number("F", scope="branch-1/2026") == 4    # nothing was lost
```

```python
from sincpro_framework.context import ContextKey, use_context

per_company = DatabaseNumbering(database, counters, owned_by=[ContextKey.TENANT_ID])

with repository.context():
    with use_context().scoped({ContextKey.TENANT_ID: "acme"}):      # the request's tenant
        assert per_company.next_number("F") == 1
    with use_context().scoped({ContextKey.TENANT_ID: "globex"}):
        assert per_company.next_number("F") == 1                    # its own F-1
```

### Stock under contention

```python
from sincpro_framework.ddd import All, Increment


@dataclass
class Show(Entity):
    title: str = ""
    available: int = 0


box_office = registry()
show_table = template_table.entity_table(
    "show",
    box_office.metadata,
    Column("title", Text, nullable=False),
    Column("available", Integer, nullable=False),
    CheckConstraint("available >= 0", name="show_never_oversold"),
)
map_aggregates(box_office, {Show: show_table})
box_office.metadata.create_all(database.engine)
```

```python
concert = Show(title="concert", available=2)
repository.save(concert)
in_stock = Criteria(
    selection=All(
        all=[
            Condition(field="id", value=concert.id),
            Condition(field="available", operator=Operator.GT, value=0),
        ]
    )
)


def take_a_seat() -> int | None:
    with repository.context() as unit:
        if unit.update_all(Show, in_stock, {"available": Increment(-1)}) == 0:
            return None                                # sold out: nothing was written
        return unit.get(Show, concert.id).available    # exact: the row is ours until the commit


assert [take_a_seat() for _ in range(3)] == [1, 0, None]
```

```python
from datetime import datetime, timedelta

from sqlalchemy import Boolean, DateTime

from sincpro_framework.ddd import Now, Sort, utc_now


@dataclass
class Seat(Entity):
    show_id: str = ""
    number: int = 0
    buyer: str | None = None
    held_until: datetime | None = None
    sold: bool = False


venue = registry()
seat_table = template_table.entity_table(
    "seat",
    venue.metadata,
    Column("show_id", Text, nullable=False),
    Column("number", Integer, nullable=False),
    Column("buyer", Text),
    Column("held_until", DateTime(timezone=True)),
    Column("sold", Boolean, nullable=False),
)
map_aggregates(venue, {Seat: seat_table})
venue.metadata.create_all(database.engine)
repository.save([Seat(show_id=concert.id, number=n) for n in (1, 2)])

free = Criteria(
    selection=All(
        all=[
            Condition(field="show_id", value=concert.id),
            Condition(field="buyer", operator=Operator.IS_NULL, value=True),
        ]
    ),
    order=(Sort(field="number"),),
)


def hold(buyer: str, minutes: int = 10) -> Seat | None:
    with repository.context() as unit:
        seat = unit.first(Seat, free, for_update=True, skip_locked=True)
        if seat is None:
            return None
        seat.buyer = buyer
        seat.held_until = utc_now() + timedelta(minutes=minutes)
        unit.save(seat)
        return seat


ana_seat, bob_seat = hold("ana"), hold("bob", minutes=-1)     # bob's hold has already expired
assert (ana_seat.number, bob_seat.number, hold("carla")) == (1, 2, None)

with repository.context() as unit:                           # ana paid
    paid = unit.get(Seat, ana_seat.id, for_update=True)
    paid.sold = True
    unit.save(paid)
```

```python
expired = Criteria(
    selection=All(
        all=[
            Condition(field="sold", value=False),
            Condition(field="held_until", operator=Operator.LT, value=Now()),
        ]
    )
)


def release_expired_holds() -> int:
    return repository.update_all(Seat, expired, {"buyer": None, "held_until": None})


assert release_expired_holds() == 1
assert hold("carla").number == 2
```
