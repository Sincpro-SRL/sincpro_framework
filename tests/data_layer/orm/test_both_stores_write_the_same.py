"""The same writes leave the same records, made in memory or on a database.

What `test_both_stores_answer_the_same.py` asks of a question, asked of a write: which one is
refused and by what error, what it left written, and what the caller is left holding. First the
differences that were found, each by its name; then scripts of writes nobody wrote, from a fixed
seed — a run that fails, fails again.

Two callers of a database hold a record each; memory hands both the one it holds. So a caller here
takes a copy of its own (`own`), and a save that changes nothing — a write in memory, none on a
database — is not in the scripts.
"""

import random
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    delete,
)
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import JsonText, Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    archive_columns,
    entity_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, exceptions
from sincpro_framework.ddd.criteria import (
    Archived,
    Condition,
    Criteria,
    Operator,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.entity import ArchivableMixin
from sincpro_framework.ddd.events import ChangeTrackingMixin, DomainEvent, EntityUpdated
from sincpro_framework.ddd.repositories import Hook, Hooks, Increment
from sincpro_framework.exceptions import FrameworkError, ProgrammingError

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class Product(ArchivableMixin, ChangeTrackingMixin, Entity):
    code: str = ""
    name: str | None = None
    price: Decimal | None = None
    stock: int = 0
    active: bool | None = None
    since: date | None = None
    tags: list[str] = field(default_factory=list)


inventory = registry()
product_table = entity_table(
    "written_product",
    inventory.metadata,
    *archive_columns(),
    Column("code", Text, nullable=False),
    Column("name", Text),
    Column("price", Numeric(12, 2)),
    Column("stock", Integer, nullable=False),
    Column("active", Boolean),
    Column("since", Date),
    Column("tags", JsonText),
    UniqueConstraint("code"),
)
map_aggregates(inventory, {Product: product_table})

type Store = MemoryRepository | Repository

VALUES: dict[str, list[Any]] = {
    "name": [None, "", "ana", "Ñandú"],
    "price": [None, *map(Decimal, ("0", "10.00", "99.99", "-5.50"))],
    "stock": [0, 1, 2, 10, -3],
    "active": [None, True, False],
    "since": [None, date(2026, 1, 31), date(2026, 3, 1)],
    "tags": [[], ["a"], ["a", "b"]],
}


hooks = Hooks(package=None)


@hooks.on(Product)
class CountsIn(Hook[Product]):
    """A rule that changes the record it is shown, and says so — of a product counted by it."""

    def before_save(self, record: Product) -> None:
        if record.name == "counted":
            record.stock += 1
            record.record(DomainEvent())


@pytest.fixture(params=["memory", *ENGINES])
def store(request) -> Store:
    """An empty repository of each kind: in memory, and over each engine."""
    if request.param == "memory":
        return MemoryRepository(hooks=hooks)
    return Repository(fresh(request.param, inventory.metadata), hooks=hooks)


def own(store: Store, identity: str) -> Product:
    """The record as one more caller of a database reads it: an object of its own, which recorded
    nothing yet."""
    found = store.get(Product, identity)
    assert found is not None
    if isinstance(store, MemoryRepository):
        found = deepcopy(found)
        found.pull_events()
    return found


def stored(store: Store) -> list[tuple[Any, ...]]:
    """Everything the store holds, archived included."""
    every = Criteria(
        archived=Archived.INCLUDED,
        order=(Sort(field="id"),),
        pagination=Pagination(limit=1000),
    )
    return [
        (
            one.id,
            one.version,
            one.updated_at is None,
            one.archived_at is None,
            one.code,
            *(getattr(one, name) for name in VALUES),
        )
        for one in store.fetch_all(Product, every)
    ]


# ------------------------------------------------------------------ the differences, by name


def test_a_new_record_whose_identity_is_taken_is_a_duplicate(store: Store):
    store.save(Product(id="a", code="A"))
    second = Product(id="a", code="B", stock=5)

    with pytest.raises(exceptions.DuplicateAggregate):
        store.save(second)

    assert (second.version, second.stock, own(store, "a").code) == (0, 5, "A")


@pytest.mark.parametrize("identity", ["b", "c"])
def test_a_batch_that_is_refused_leaves_nothing_of_it_written(store: Store, identity: str):
    """`b` is stored already; the second `c` is the batch's own."""
    store.save(Product(id="b", code="B"))
    batch = [Product(id="c", code="C"), Product(id=identity, code="another")]

    with pytest.raises(exceptions.DuplicateAggregate):
        store.save(batch)

    assert [row[0] for row in stored(store)] == ["b"]
    assert [one.version for one in batch] == [0, 0]


def test_a_stale_copy_in_a_batch_leaves_the_rest_unwritten(store: Store):
    store.save([Product(id="a", code="A"), Product(id="b", code="B")])
    first, stale = own(store, "a"), own(store, "b")
    current = own(store, "b")
    current.stock = 1
    store.save(current)
    first.stock, stale.stock = 7, 7

    with pytest.raises(exceptions.StaleAggregate):
        store.save([first, stale])

    assert (own(store, "a").stock, own(store, "b").stock) == (0, 1)
    assert (first.version, stale.version) == (1, 1)


@pytest.mark.parametrize("write", ["save", "remove", "archive"])
def test_a_record_removed_since_it_was_read_is_stale(store: Store, write: str):
    store.save(Product(id="a", code="A"))
    held = own(store, "a")
    store.remove(own(store, "a"))
    held.stock = 9

    with pytest.raises(exceptions.StaleAggregate):
        getattr(store, write)(held)

    assert stored(store) == []


def test_a_copy_somebody_saved_since_is_not_removed(store: Store):
    store.save(Product(id="a", code="A"))
    held, current = own(store, "a"), own(store, "a")
    current.stock = 3
    store.save(current)

    with pytest.raises(exceptions.StaleAggregate):
        store.remove(held)

    assert own(store, "a").stock == 3


def test_what_was_never_stored_cannot_be_removed(store: Store):
    with pytest.raises(ProgrammingError, match="Product a was never stored here"):
        store.remove(Product(id="a", code="A"))


@pytest.mark.parametrize("version", [0, 3])
def test_a_first_save_is_version_one(store: Store, version: int):
    """Whatever the record says of itself: one built from what another system had."""
    record = Product(id="a", code="A", version=version)
    store.save(record)

    assert (record.version, own(store, "a").version) == (1, 1)


def test_a_record_given_twice_is_written_once(store: Store):
    record = Product(id="a", code="A")
    store.save([record, record])
    assert record.version == 1

    held = own(store, "a")
    held.stock = 2
    store.save([held, held])
    assert (held.version, own(store, "a").version) == (2, 2)


def test_a_new_record_is_new_again_when_its_unit_of_work_fails(store: Store):
    record = Product(id="a", code="A", stock=4)
    with pytest.raises(LookupError):
        with store.context() as unit:
            unit.save(record)
            assert record.version == 1
            raise LookupError

    assert (record.version, record.updated_at, record.stock) == (0, None, 4)
    with pytest.raises(ProgrammingError, match="never stored"):
        store.remove(record)
    store.save(record)
    assert (record.version, own(store, "a").stock) == (1, 4)


def test_a_record_handed_to_a_unit_that_fails_is_as_its_caller_had_it(store: Store):
    store.save(Product(id="a", code="A", stock=1))
    held = own(store, "a")
    held.stock = 8
    with pytest.raises(LookupError):
        with store.context() as unit:
            unit.save(held)
            raise LookupError

    assert (held.version, held.stock, own(store, "a").stock) == (1, 8, 1)
    store.save(held)
    assert (held.version, own(store, "a").stock) == (2, 8)


def test_what_a_write_that_never_was_recorded_is_not_told(store: Store):
    """What the caller recorded before is still to be told; the change, once, when it is saved."""
    store.save(Product(id="a", code="A", stock=1))
    held = own(store, "a")
    counted = held.record(DomainEvent())
    held.stock = 8
    with pytest.raises(LookupError):
        with store.context() as unit:
            unit.save(held)
            assert len(held.recorded_events()) == 2
            raise LookupError

    assert held.recorded_events() == (counted,)
    store.save(held)
    first, updated = held.pull_events()
    assert first is counted
    assert isinstance(updated, EntityUpdated)
    assert updated.changes == {"stock": (1, 8)}


def test_what_a_hook_did_is_undone_with_the_write_it_ran_for(store: Store):
    store.save(Product(id="a", code="A"))
    collides = Product(id="a", code="B", name="counted", stock=10)
    with pytest.raises(exceptions.DuplicateAggregate):
        store.save(collides)
    assert (collides.stock, collides.recorded_events()) == (10, ())

    collides.id = "b"
    store.save(collides)

    assert (collides.stock, own(store, "b").stock) == (11, 11)
    assert len(collides.pull_events()) == 1


# ------------------------------------------------------------------ scripts nobody wrote


def some_values(chance: random.Random) -> dict[str, Any]:
    chosen = chance.sample(list(VALUES), chance.randint(1, 3))
    return {name: deepcopy(chance.choice(VALUES[name])) for name in chosen}


def some_product(chance: random.Random, number: int) -> Product:
    values = {name: deepcopy(chance.choice(held)) for name, held in VALUES.items()}
    return Product(id=f"p{number}", code=f"P{number}", **values)


def some_batch(chance: random.Random) -> list[Product]:
    numbers = chance.sample(range(12), chance.randint(1, 3))
    return [some_product(chance, number) for number in numbers]


def some_criteria(chance: random.Random) -> Criteria:
    asked = {
        "code": ([Operator.EQ, Operator.NE], [f"P{number}" for number in range(6)]),
        "stock": ([Operator.GT, Operator.LTE, Operator.EQ], VALUES["stock"]),
        "active": ([Operator.EQ], [True, False]),
        "price": ([Operator.GTE], VALUES["price"][1:]),
    }
    archived = chance.choice(list(Archived))
    name = chance.choice([None, *asked])
    if name is None:
        return Criteria(archived=archived)
    operators, values = asked[name]
    selection = Condition(
        field=name, operator=chance.choice(operators), value=chance.choice(values)
    )
    return Criteria(selection=selection, archived=archived)


def save_new(store: Store, chance: random.Random) -> None:
    store.save(some_product(chance, chance.randrange(8)))


def save_a_batch(store: Store, chance: random.Random) -> None:
    store.save(some_batch(chance))


def of_a_stored_one(write: Callable[[Store, Product, random.Random], Any]):
    """The write made to one of the first products, when the store holds it."""

    def made(store: Store, chance: random.Random) -> Any:
        identity = f"p{chance.randrange(8)}"
        if store.get(Product, identity) is None:
            return "none"
        return write(store, own(store, identity), chance)

    made.__name__ = write.__name__
    return made


def changed(product: Product, chance: random.Random) -> Product:
    """With other values, assigned or changed inside — and a stock that is never the one it had, so
    it is always a write."""
    for name, value in some_values(chance).items():
        setattr(product, name, value)
    if chance.random() < 0.5:
        product.tags.append("late")
    product.stock = 100 + product.version
    return product


def told(product: Product) -> list[Any]:
    """What the writes of a record recorded: the name of each event, and what it says changed."""
    return [
        (type(event).__name__, getattr(event, "changes", None))
        for event in product.pull_events()
    ]


@of_a_stored_one
def change(store: Store, held: Product, chance: random.Random) -> list[Any]:
    store.save(changed(held, chance))
    return told(held)


@of_a_stored_one
def change_twice(store: Store, held: Product, chance: random.Random) -> list[Any]:
    store.save(changed(held, chance))
    store.save(changed(held, chance))
    return [held.version, *told(held)]


@of_a_stored_one
def change_after_somebody_else(store: Store, held: Product, chance: random.Random) -> None:
    store.save(changed(own(store, held.id), chance))
    store.save(changed(held, chance))


@of_a_stored_one
def change_what_was_removed(store: Store, held: Product, chance: random.Random) -> None:
    store.remove(own(store, held.id))
    store.save(changed(held, chance))


@of_a_stored_one
def archive_or_restore(store: Store, held: Product, chance: random.Random) -> list[Any]:
    if held.is_archived:
        held.restore()
        store.save(held)
    else:
        store.archive(held)
    return told(held)


@of_a_stored_one
def remove(store: Store, held: Product, chance: random.Random) -> list[Any]:
    store.remove(held)
    return told(held)


def update_all(store: Store, chance: random.Random) -> int:
    values = some_values(chance)
    if chance.random() < 0.3:
        values["stock"] = Increment(chance.choice([1, -2]))
    return store.update_all(Product, some_criteria(chance), values)


def remove_all(store: Store, chance: random.Random) -> int:
    return store.remove_all(Product, some_criteria(chance))


def upsert(store: Store, chance: random.Random) -> Any:
    update = chance.choice([None, [], ["name"], ["stock", "price"], ["archived_at"]])
    return store.upsert(
        some_batch(chance), on=chance.choice([["code"], ["id"]]), update=update
    )


ANYWHERE = [
    save_new,
    save_a_batch,
    change,
    change_twice,
    archive_or_restore,
    remove,
    update_all,
    remove_all,
    upsert,
]


def block(store: Store, chance: random.Random) -> list[Any]:
    """Three writes as one; a refused one leaves the block, which it ends on a database."""
    with store.context() as unit:
        return [chance.choice(ANYWHERE)(unit, chance) for _ in range(3)]


def block_that_fails(store: Store, chance: random.Random) -> None:
    with store.context() as unit:
        for _ in range(3):
            chance.choice(ANYWHERE)(unit, chance)
        raise LookupError


WRITES = [
    *ANYWHERE,
    # Two callers, so never in one block: a record read twice in it is one object.
    change_after_somebody_else,
    change_what_was_removed,
    block,
    block_that_fails,
]


def outcome(write: Callable[[Store, random.Random], Any], store: Store, seed: int) -> Any:
    """What the write answered, or the name of the error that refused it."""
    try:
        return write(store, random.Random(seed))
    except (FrameworkError, LookupError) as error:
        return type(error).__name__


@pytest.mark.parametrize("seed", range(4))
def test_a_script_of_writes_leaves_the_same_records(engine_url: str, seed: int):
    database = fresh(engine_url, inventory.metadata)
    chance = random.Random(seed)
    for _ in range(50):
        with database.engine.begin() as connection:
            connection.execute(delete(product_table))
        in_memory, on_database = MemoryRepository(), Repository(database)
        script: list[tuple[str, int]] = []
        for _ in range(chance.randint(3, 10)):
            write, of_write = chance.choice(WRITES), chance.randrange(2**30)
            script.append((write.__name__, of_write))

            answers = [outcome(write, each, of_write) for each in (in_memory, on_database)]

            assert answers[0] == answers[1], script
            assert stored(in_memory) == stored(on_database), script
