# Transactions, concurrency and recovery

A unit of work is a block in which several reads and writes are one: all of them stay, or none. The use case
that owns the decision opens it, and what it calls on the same database joins. The same block is where it is
decided what happens when two people change the same record at the same time.

## The problem: the money that left and never arrived, and the seat sold twice

A transfer takes 40 from one account and puts 40 in another. They are two use cases, each with its save.
Between the two the server restarts. One account has 40 less, and nobody has 40 more.

The other half of the problem has no failure in it. Two people buy the last seat in the same second. Both
read that there is one left, both sell it, and every line of the program did what it says.

## The engineering concept

- **[Unit of Work](https://martinfowler.com/eaaCatalog/unitOfWork.html)**: an object that knows what a business
  operation changed, and writes it in one transaction of the database.
- **[Isolation](https://www.postgresql.org/docs/current/transaction-iso.html)**: how much a transaction sees of
  the others while it runs. The higher the level, the fewer the surprises, and the more transactions that lose
  and have to run again.
- **Two ways to deal with a race.** The
  [optimistic](https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html) one lets everybody work, and
  tells the second that the record changed. The
  [pessimistic](https://martinfowler.com/eaaCatalog/pessimisticOfflineLock.html) one takes the row before
  reading it, and the second waits.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Each save commits alone | The repository opens and closes | Nothing to think of, and no operation is one |
| A transaction for each HTTP request | The web framework commits at the end | The use case does not say what is one. A cron and a queue have no request |
| [`transaction.atomic`](https://docs.djangoproject.com/en/stable/topics/db/transactions/) (Django) | A block; inside of another it is a savepoint | Clear where it starts. A save writes over what somebody else changed, unless it is locked by hand |
| [`@Transactional`](https://docs.spring.io/spring-framework/reference/data-access/transaction/declarative.html) (Spring) | A mark on the method of the service | Short to write. Seven ways to join, and a call inside the same class does not pass by the mark |
| [`lock_version`](https://api.rubyonrails.org/classes/ActiveRecord/Locking/Optimistic.html) (Rails) | A column that each save checks | The second save is refused. Each model has to ask for it |

## How Sincpro does it, and why

- **The use case says where it starts and where it ends.** `with self.repository.context():`. Out of a block,
  each save commits on its own. The bus opens none, because only the use case knows what has to be one.
- **What is called inside joins it.** A Feature executed with `self.feature_bus` that uses the same database
  takes part, and does nothing for it. The same Feature works alone.
- **Only what was saved is written.** A change that nobody saved is put back when the block ends, and the log
  names it. The save is what runs the [rules](rules.md) and the [hooks](hooks.md), so no write goes around
  them unnoticed.
- **Every aggregate has a version, without asking for it.** Whoever saves over a newer one gets
  `StaleAggregate`. `repository.retrying` runs the whole block again over a new reading.
- **What the engine refuses has a name of the domain.** `DuplicateAggregate`, `ConstraintViolation`,
  `TransactionConflict`, `TimedOut`: the same on each database, so a use case does not import the driver.
- **What goes out waits for the commit.** `after_commit` runs when it can no longer be undone.

```mermaid
sequenceDiagram
    participant Transfer as Transfer, an ApplicationService
    participant Move as Move, a Feature
    participant Unit as Unit of work
    participant Database
    Transfer->>Unit: with repository.context()
    Unit->>Database: BEGIN
    Transfer->>Move: put 40 in the second account
    Move->>Unit: save, which joins
    Transfer->>Move: take 40 from the first
    Move->>Unit: save, which joins
    alt both were accepted
        Unit->>Database: COMMIT
        Unit->>Unit: what waited in after_commit
    else one was refused
        Unit->>Database: ROLLBACK, and nobody has the 40
    end
```

### Why editing one invoice line can conflict with editing another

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

### What removing a child from a collection means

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

## Executable example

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
from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext

repository.save([Account(holder="carla", balance=100), Account(holder="dan", balance=0)])
treasury_bus = BoundedContext("treasury", log_after_execution=False)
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

## Reference

### Which tool, for which race

| What must not happen | What prevents it |
|---|---|
| One overwrites what another changed | Nothing to write: the version of the aggregate, and `StaleAggregate` |
| Two workers take the same record of a queue | `first(..., for_update=True, skip_locked=True)` |
| Many lower the same counter and it goes under zero | `update_all(..., {"available": Increment(-1)})` with the condition in the criteria, and a `CHECK` in the table |
| A rule over many rows is broken by two transactions that each saw it hold | `Isolation.SERIALIZABLE`, with `retrying` around |
| The same thing is stored twice | A `UNIQUE` in the table, and `DuplicateAggregate` |
| A series of numbers has a hole | `DatabaseNumbering`, inside of the block that saves the record |
| The same request is attended twice | [Idempotency](../../application_components/reliability/idempotency.md) |

### What a block is opened with

| Option of `context()` | What it does |
|---|---|
| `isolation=Isolation.SERIALIZABLE` | The level. One that the database lacks is refused, unless a stronger one honours it: SQLite runs all of them as serializable |
| `read_only=True` | Any write is refused before it runs |
| `timeout=5.0` | The seconds one statement may run, in PostgreSQL. Where it cannot be honoured, the log says so |
| `writes=Writes.CHANGED` | The commit also writes what the block changed and nobody saved |
| `separate=True` | A transaction of its own, even inside of another: the record of an attempt that was undone |
| `engine={...}` | Execution options of SQLAlchemy, as they are |

A block inside of another joins the one in play. If it asks for other options it is refused, because the
transaction already began.

<a id="join-and-commit"></a>

### Join and commit boundaries

| Operation | Effect in the SQLAlchemy adapter |
|---|---|
| Enter the outer repository `context()` | Open a session/unit of work using the requested options |
| Enter another repository context on the same database | Join the unit in play when compatible |
| Call a Feature that uses a repository on the same database | Its repository can join the unit in play |
| Request `separate=True` | Open an independent unit. The database and pool must support the concurrent connections |
| Raise from the outer unit | Roll back the transaction |
| Catch a refused write and go on in the block | Refused: the write undid the unit whole. Give what may be refused a `savepoint()` of its own |
| Call `commit()` on the unit | What it did so far is durable and the next transaction begins, in the same block: a long process, group by group |
| Finish the outer unit successfully | Commit under the selected write mode; what waited in `after_commit` runs afterwards |
| Keep the repository handed to a block and use it after the block | It goes on as the outer one: each call commits on its own, and its `context()` opens a new unit |
| Need what the criteria cannot say | `unit.session` is the session of SQLAlchemy, inside of the same transaction |

### What a refused write raises

| Error | What happened | What to do |
|---|---|---|
| `StaleAggregate` | Somebody stored a newer version since it was read | Read and decide again. `retrying` does it |
| `TransactionConflict` | It lost to another transaction: serialization, a deadlock | Run the whole block again. `retrying` does it |
| `TimedOut` | It ran into the bound the block set: `nowait`, `timeout` | The bound was your choice, so nobody repeats it for you |
| `DuplicateAggregate` | A value that has to be unique is already there | Read the one that is there |
| `ConstraintViolation` | A rule of the table | The write is wrong. Repeating it changes nothing |

Its message is for whoever called. What the engine itself said —the statement, the name of the constraint,
the value that collided— is a note on the error (`__notes__`): the line of the log and the traceback show it,
and no entry point answers it.

## What it does not do

- **It does not cross databases.** Two databases, or another service, are two commits. What has to happen
  later in the other is told with [an event](../../application_components/events.md). A work of several steps in
  several places is a [pipeline](../../application_components/pipelines.md), which goes on where it stopped.
  Neither of them undoes what was already done: that is another use case, which you write.
- **It does not repeat a callback.** If what waited in `after_commit` fails, it is logged and the commit
  stands. What cannot be lost is an event that is stored with the rest and sent again.
- **It does not repeat a block by itself.** `retrying` is a call, because a block that already sent an email
  cannot run twice.
- **SQLite has no row locks.** `for_update` answers the same and holds nothing. Test a race against the
  database of production: [integration tests](../../application_components/test-environment.md).
- **A repository in memory is not a database.** It refuses the same writes with the same errors, and it has no
  `savepoint()`.

[Unit of work](../../../sincpro_framework/data_layer/orm/sqlalchemy/services/workflows/unit_of_work.py) ·
[Cascade](../../../sincpro_framework/data_layer/orm/sqlalchemy/services/cascade.py) ·
[Errors of the engine](../../../sincpro_framework/data_layer/orm/sqlalchemy/infrastructure/engine_errors.py) ·
[Transaction tests](../../../tests/data_layer/orm/) · [Persistence](README.md)
