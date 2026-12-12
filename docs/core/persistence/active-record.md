# Active Record: an aggregate that knows how to find its own

An aggregate can select its own records — `Due.pending_of(member)`, `Due.count(overdue)` — through
the repository its bounded context already has. It is an opt-in door over the same Data Mapper and
Unit of Work: nothing about mapping, sessions or rules changes.

## The problem: the rule lives in the aggregate, its selection in every Feature

A member's pending dues decide whether they may pay, whether they are in good standing and what a
reminder says. The rule over loaded dues sits in `Due`, but **which** dues are pending is a query,
and with repositories only it is written again in each Feature that needs it:

```text
GenerateDues     self.repository.fetch_all(Due, Criteria(… member_id … state in (PENDING, IN_REVIEW)))
PayDues          self.repository.fetch_all(Due, Criteria(… member_id … state in (PENDING, IN_REVIEW)))
SendReminders    self.repository.fetch_all(Due, Criteria(… state in (PENDING, IN_REVIEW) …))
```

Each copy can drift — one forgets `IN_REVIEW` —, the Features fill with private query helpers, and
the aggregate becomes a bag of fields whose meaning lives elsewhere: Fowler's
[anemic domain model](https://martinfowler.com/bliki/AnemicDomainModel.html).

## The engineering concept

- **Active Record** ([Fowler, PoEAA](https://martinfowler.com/eaaCatalog/activeRecord.html)): the
  object that carries the data also carries the way to find and save it.
- **Rich domain model**: an aggregate holds its rules **and** the vocabulary of its selections, so
  a Feature reads as the use case and not as a query.
- **Data Mapper** ([Fowler](https://martinfowler.com/eaaCatalog/dataMapper.html)) underneath: the
  class still never knows its table; the repository does.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Repositories only (DDD, Evans) | Every selection is a repository call in the application layer | Pure domain; selections repeat across use cases, aggregates thin out |
| Active Record (Rails, Django `Model.objects`, Odoo `self.env[...].search`) | The model class finds and saves its records | Quick and expressive; the model drags one ORM and its session into every rule |
| A named query class per aggregate | `Dues(self.repository).pending_of(member)` | Clean; one more class per aggregate, and the name lives away from the model |
| **Sincpro: Active Record over the Data Mapper, opt-in** | `Due.pending_of(member)` calls the bounded context's repository | Selections live with the aggregate; mapping, sessions, hooks and access rules stay the repository's |

## How Sincpro does it, and why

- **Opt-in, per bounded context.** A context declares its own mixin and binds it to the repository
  instance its Features already use (`configure_active_record_model`). Models that do not inherit
  it are untouched, and two contexts never share one.
- **The same repository, not a second path.** Every call goes through that instance: the same
  hooks, version checks, named errors, and — inside a use case — the same record and field rules.
- **No session to open.** A model call opens and closes its own session, as a repository call
  does. Reading an object directly is a domain act and needs nothing around it.
- **Composing several operations is the application's.** A Feature that writes several things as
  one transaction says so with `self.repository.context()`; a model call inside joins it. For the
  rare grouping a model method itself needs, `Model.repository_session()` is the same unit of work
  under a name that says what it is.
- **Encapsulate on purpose, not everything.** A selection that is part of the aggregate's language
  (`pending_of`, `last_period_by_member`) belongs to the model; the rule over loaded records stays
  a plain method that a test runs without a database. Orchestrating several aggregates, calling
  another bounded context, sending, dispatching events and building response DTOs stay in Features.

```mermaid
sequenceDiagram
  participant feature as Feature PayDues
  participant due as Due (model)
  participant repo as Context repository
  participant db as Store
  feature->>due: Due.pending_of(member)
  due->>repo: fetch_all(Due, criteria)
  repo->>db: one session · hooks · record rules of the call
  db-->>feature: dues
  feature->>feature: due.pay() — a plain rule
  feature->>due: due.save()
  due->>repo: save(due) — version checked
```

## Executable example

The dues context declares its mixin once, in its infrastructure, and binds it where it registers
its dependencies:

```python
from dataclasses import dataclass

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import ActiveRecordMixin as FrameworkActiveRecordMixin
from sincpro_framework.ddd import Condition, Criteria, Entity, Operator


class DuesModel(FrameworkActiveRecordMixin):
    """The dues context's models find their records through its repository."""


repository = MemoryRepository()
dues = UseFramework("dues", log_after_execution=False)
dues.add_dependency("repository", repository)
dues.configure_active_record_model(DuesModel, repository)
```

The aggregate names its selection; the rule over loaded dues stays a plain method:

```python
OWED = ["PENDING", "IN_REVIEW"]


@dataclass
class Due(DuesModel, Entity):
    member_id: str = ""
    amount: int = 0
    state: str = "PENDING"

    @classmethod
    def pending_of(cls, member_id: str) -> list["Due"]:
        """What a member still owes — the one definition every use case reads."""
        owed = Condition(field="state", operator=Operator.IN, value=OWED)
        of_member = Condition(field="member_id", value=member_id)
        return list(cls.fetch_all(Criteria(selection={"all": [of_member, owed]})).items)

    def pay(self) -> None:
        if self.state not in OWED:
            raise ValueError(f"a {self.state} due is not paid")
        self.state = "PAID"


for amount in (100, 120):
    Due(member_id="ana", amount=amount).save()
Due(member_id="bea", amount=90).save()

assert sum(one.amount for one in Due.pending_of("ana")) == 220
```

A Feature reads as the use case — no query, no session to open:

```python
class PayDues(DataTransferObject):
    member_id: str


class Paid(DataTransferObject):
    total: int


@dues.feature(PayDues)
class PayAll(Feature):
    def execute(self, dto: PayDues) -> Paid:
        with self.repository.context():  # several writes, one transaction: the application's
            owed = Due.pending_of(dto.member_id)
            for due in owed:
                due.pay()
                due.save()
        return Paid(total=sum(due.amount for due in owed))


assert dues(PayDues(member_id="ana"), Paid).total == 220
assert Due.pending_of("ana") == []
assert len(Due.pending_of("bea")) == 1
```

A model method that must group its own writes uses `repository_session()`; an error inside undoes
them all:

```python
undone = Due(member_id="bea", amount=50)
try:
    with Due.repository_session():
        undone.save()
        raise RuntimeError("undo")
except RuntimeError:
    pass
assert Due.get(undone.id) is None
```

A model whose context never bound its mixin says so, instead of failing somewhere else:

```python
from sincpro_framework.exceptions import ProgrammingError


class LooseModel(FrameworkActiveRecordMixin):
    pass


@dataclass
class Orphan(LooseModel, Entity):
    pass


try:
    Orphan.get("x")
except ProgrammingError as error:
    assert "configure_active_record_model" in str(error)
else:
    raise AssertionError("an unbound model must refuse")
```

## Reference

| API | Behavior |
|---|---|
| `bus.configure_active_record_model(Mixin, repository)` | Binds the context's mixin, and every model that inherits it, to `repository` — the instance its Features use. Binding another repository to the same mixin is refused |
| `Model.get(id, detail=...)` | The aggregate or `None`, with the repository's locking options |
| `Model.browse(ids)` | The visible records in the order asked; check completeness when every key is required |
| `Model.search(criteria)` | One page (`EntityCollection`) with its metadata |
| `Model.fetch_all(criteria)` | Every match, for a result known to be small |
| `Model.count(criteria)` | The count, with the repository's count metadata |
| `Model.measures(criteria, total=("sum", "amount"))`, `Model.distinct(...)`, `Model.group_by(...)`, `Model.group_by_levels(...)`, `Model.count_groups(...)` | Computed by the store; a store without `Analyzes` refuses with a configuration error |
| `instance.save()` | The repository's `save`: hooks, version check, `PublishOnCommit` |
| `Model.repository_session()` | The repository's unit of work, for a model method's own grouped writes; joins the one in play |
| `Model.repository` | The bound repository itself, for what the methods above do not cover |

A model call made before its mixin is bound raises `ProgrammingError` naming
`configure_active_record_model`.

## Risks and limits

- **A call outside a use case reads as the code around it.** Inside a Feature the call's identity,
  record rules and field rules apply; a script or a test outside any call reads without them, as a
  repository read by hand does. This is on purpose — the door enriches the model, it is not an
  access boundary —, so code that serves a person goes through a use case.
- **Each call is its own session.** An object read in one call and saved in another is two
  transactions: the version check refuses a stale save, but nothing is locked in between. A
  Feature that reads and writes as one operation opens `self.repository.context()`.
- **The domain imports one module of its own context**, the mixin's. A project that checks its
  layers allows exactly that module.
- **One mixin per bounded context.** A model never reaches another context's records through it.

## What it does not do

- It does not replace the repository, the mapping or the unit of work: it calls them.
- It does not open or keep a session for the model, nor commit for it.
- It does not decide what belongs in the model: a selection of the aggregate's own language does;
  orchestration, other contexts, side effects and response DTOs do not.

See [repository access policies](access.md) and [transactions](transactions.md).
