"""What `check` sees and `revision` writes when a table declares something else than its columns:
a CHECK, the values of an enumeration, a default the store fills, an index.

Each test runs on SQLite, which stores a CHECK as it was written, and on PostgreSQL, which
rewrites it: `total BETWEEN 1 AND 5` is stored as `total >= 1 AND total <= 5`.
"""

from enum import StrEnum
from pathlib import Path

import pytest
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    func,
    insert,
    text,
)
from sqlalchemy.exc import IntegrityError

from sincpro_framework.data_layer.migrations import BoundedContextMigrations, Migrations
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)

from .engines import fresh


class State(StrEnum):
    DRAFT = "draft"
    DONE = "done"


class LaterState(StrEnum):
    DRAFT = "draft"
    DONE = "done"
    VOID = "void"


class LongerState(StrEnum):
    DRAFT = "draft"
    DONE = "done"
    CANCELLED = "cancelled"


def states(enumeration: type[StrEnum]) -> Enum:
    """A column that holds one of the values, checked by the store."""
    return Enum(
        enumeration,
        name="state",
        native_enum=False,
        create_constraint=True,
        values_callable=lambda members: [member.value for member in members],
    )


def invoice_tables(*extra, state: type[StrEnum] = State, total_default=None) -> MetaData:
    metadata = MetaData(naming_convention={"ck": "ck_%(table_name)s_%(constraint_name)s"})
    Table(
        "invoice",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("number", String(20)),
        Column("total", Numeric(18, 2), server_default=total_default),
        Column("state", states(state)),
        Column("created_at", DateTime, server_default=func.now()),
        *extra,
    )
    return metadata


@pytest.fixture
def database(tmp_path: Path, engine_url: str) -> Database:
    """SQLite as a file (a migration needs the same database across connections), or the server
    with an emptied `public` schema."""
    if engine_url == "sqlite://":
        return Database(f"sqlite:///{tmp_path / 'erp.sqlite3'}")
    return fresh(engine_url, MetaData())


def billing(tmp_path: Path, database: Database, metadata: MetaData) -> Migrations:
    """The billing context on this database, declared by these tables."""
    context = BoundedContextMigrations("billing", tmp_path / "billing")
    context.store("main", AlembicEngine(metadata, database))
    return Migrations([context])


def released(tmp_path: Path, database: Database, metadata: MetaData) -> None:
    """A store that already applied the step that creates these tables."""
    migrations = billing(tmp_path, database, metadata)
    migrations.revision("billing", "main", "create invoice")
    migrations.upgrade()
    assert migrations.check() == []


def test_a_new_value_of_an_enumeration_is_drift_and_its_step_lets_it_in(tmp_path, database):
    released(tmp_path, database, invoice_tables())
    later = invoice_tables(state=LaterState)
    migrations = billing(tmp_path, database, later)

    assert migrations.check() == [
        "billing/main: constraint ck_invoice_state of invoice is not the one declared"
    ]

    migrations.revision("billing", "main", "an invoice may be void")
    migrations.upgrade()

    assert migrations.check() == []
    with database.engine.begin() as connection:
        connection.execute(insert(later.tables["invoice"]).values(id=1, state="void"))


def test_a_value_longer_than_the_column_widens_it_and_is_let_in(tmp_path, database):
    released(tmp_path, database, invoice_tables())
    later = invoice_tables(state=LongerState)
    migrations = billing(tmp_path, database, later)

    migrations.revision("billing", "main", "an invoice may be cancelled")
    migrations.upgrade()

    assert migrations.check() == []
    with database.engine.begin() as connection:
        connection.execute(insert(later.tables["invoice"]).values(id=1, state="cancelled"))


def test_undoing_the_step_refuses_the_value_again(tmp_path, database):
    released(tmp_path, database, invoice_tables())
    later = invoice_tables(state=LaterState)
    migrations = billing(tmp_path, database, later)
    migrations.revision("billing", "main", "an invoice may be void")
    migrations.upgrade()

    first = migrations.status().timeline[0][0]
    migrations.downgrade(to=first.id)

    with pytest.raises(IntegrityError), database.engine.begin() as connection:
        connection.execute(insert(later.tables["invoice"]).values(id=1, state="void"))


@pytest.mark.parametrize(
    "condition",
    [
        "total BETWEEN 1 AND 5",
        "total >= -1.5 AND total < 100",
        "number LIKE 'A%' OR number IN ('B', 'it''s')",
    ],
)
def test_a_check_the_store_already_has_is_no_drift(tmp_path, database, condition):
    released(tmp_path, database, invoice_tables(CheckConstraint(condition, name="accepted")))


def test_a_check_that_is_added_changed_and_removed_is_written_in_a_step(tmp_path, database):
    released(tmp_path, database, invoice_tables())
    conditions = ["total >= 0", "total > 0", None]
    expected = [
        "constraint ck_invoice_positive of invoice is declared but no step creates it",
        "constraint ck_invoice_positive of invoice is not the one declared",
        "constraint ck_invoice_positive of invoice is in the store but not declared",
    ]

    for condition, sentence in zip(conditions, expected):
        checks = [CheckConstraint(condition, name="positive")] if condition else []
        migrations = billing(tmp_path, database, invoice_tables(*checks))

        assert migrations.check() == [f"billing/main: {sentence}"]

        migrations.revision("billing", "main", sentence)
        migrations.upgrade()
        assert migrations.check() == []


def test_a_check_without_a_name_is_not_compared(tmp_path, database):
    metadata = MetaData()
    Table("invoice", metadata, Column("total", Integer), CheckConstraint("total >= 0"))
    released(tmp_path, database, metadata)


def test_a_new_column_brings_its_checks_in_the_same_step(tmp_path, database):
    metadata = MetaData()
    Table("invoice", metadata, Column("id", Integer, primary_key=True))
    released(tmp_path, database, metadata)
    metadata = MetaData()
    Table(
        "invoice",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("state", states(State)),
        Column("total", Integer, CheckConstraint("total > 0", name="ck_invoice_total")),
    )
    migrations = billing(tmp_path, database, metadata)
    first = migrations.status().timeline[0][0]

    migrations.revision("billing", "main", "an invoice has a state and a total")
    migrations.upgrade()

    assert migrations.check() == []
    for refused in ("(id, state) VALUES (1, 'void')", "(id, total) VALUES (1, 0)"):
        with pytest.raises(IntegrityError), database.engine.begin() as connection:
            connection.execute(text(f"INSERT INTO invoice {refused}"))

    migrations.downgrade(to=first.id)
    migrations.upgrade()
    assert migrations.check() == []


def test_a_new_table_has_the_checks_its_columns_declare(tmp_path, database):
    metadata = MetaData()
    Table(
        "invoice",
        metadata,
        Column("total", Integer, CheckConstraint("total > 0", name="ck_invoice_total")),
    )
    released(tmp_path, database, metadata)


def test_a_check_declared_for_another_kind_of_store_is_no_drift(tmp_path, database):
    released(tmp_path, database, invoice_tables())
    other = "postgresql" if database.engine.dialect.name == "sqlite" else "sqlite"
    check = CheckConstraint("total > 0", name="positive").ddl_if(dialect=other)

    assert billing(tmp_path, database, invoice_tables(check)).check() == []


def test_a_default_the_store_fills_is_compared(tmp_path, database):
    released(tmp_path, database, invoice_tables(total_default="0"))
    migrations = billing(tmp_path, database, invoice_tables(total_default="1"))

    [problem] = migrations.check()
    assert problem.startswith("billing/main: the default of invoice.total is ")

    migrations.revision("billing", "main", "a total starts at one")
    migrations.upgrade()
    assert migrations.check() == []


def test_a_default_a_step_left_for_the_rows_there_were_is_no_drift(tmp_path, database):
    released(tmp_path, database, invoice_tables(total_default="0"))

    assert billing(tmp_path, database, invoice_tables()).check() == []


def test_an_empty_text_the_store_fills_is_no_drift_and_another_text_is(tmp_path, database):
    def with_customer(default: str) -> MetaData:
        return invoice_tables(
            Column("customer", String(80), nullable=False, server_default=default)
        )

    released(tmp_path, database, with_customer(""))

    [problem] = billing(tmp_path, database, with_customer("nobody")).check()
    assert problem.startswith("billing/main: the default of invoice.customer is ")


def test_a_declared_default_the_store_lacks_is_drift(tmp_path, database):
    released(tmp_path, database, invoice_tables())

    [problem] = billing(tmp_path, database, invoice_tables(total_default="0")).check()

    assert problem == (
        "billing/main: the default of invoice.total is none in the store and is declared 0"
    )


def test_a_change_of_a_column_is_a_sentence(tmp_path, database):
    released(tmp_path, database, invoice_tables())
    metadata = invoice_tables()
    metadata.tables["invoice"].c.number.type = String(40)
    metadata.tables["invoice"].c.number.nullable = False

    assert billing(tmp_path, database, metadata).check() == [
        "billing/main: the type of invoice.number is VARCHAR(20) in the store and is declared "
        "VARCHAR(40)",
        "billing/main: invoice.number accepts NULL in the store and is declared NOT NULL",
    ]


def test_an_index_and_a_check_a_module_declares_on_a_shared_table_are_its_own(
    tmp_path, database
):
    core = MetaData()
    Table("move", core, Column("id", Integer, primary_key=True), Column("number", String(20)))
    module = MetaData()
    move = Table(
        "move",
        module,
        Column("id", Integer, primary_key=True),
        Column("zone", String(20)),
        CheckConstraint("zone <> ''", name="ck_move_zone"),
    )
    Index("ix_move_zone", move.c.zone)
    sales = BoundedContextMigrations("sales", tmp_path / "sales")
    sales.store("main", AlembicEngine(core, database))
    delivery = BoundedContextMigrations("delivery", tmp_path / "delivery")
    delivery.store("main", AlembicEngine(module, database))
    migrations = Migrations([sales, delivery])
    created = migrations.revision("sales", "main", "create move")
    migrations.upgrade()
    migrations.revision("delivery", "main", "add zone", requires=[created.key])
    migrations.upgrade()

    assert migrations.check() == []
