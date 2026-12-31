"""What the SQL engine says about a step's body before it runs, and what it remembers after."""

from pathlib import Path

import pytest
from sqlalchemy import Column, Integer, MetaData, Numeric, String, Table

from sincpro_framework.data_layer.migrations import (
    BoundedContextMigrations,
    MigrationRefused,
    Migrations,
)
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)

from .engines import fresh


@pytest.fixture
def database(tmp_path: Path, engine_url: str) -> Database:
    """SQLite as a file (a migration needs the same database across connections), or the server
    with an emptied `public` schema."""
    if engine_url == "sqlite://":
        return Database(f"sqlite:///{tmp_path / 'erp.sqlite3'}")
    return fresh(engine_url, MetaData())


def tables(**columns: Column) -> MetaData:
    """An invoice with these columns besides its id."""
    metadata = MetaData()
    declared = [
        Column(name, column.type, nullable=column.nullable)
        for name, column in columns.items()
    ]
    Table("invoice", metadata, Column("id", Integer, primary_key=True), *declared)
    return metadata


def billing(tmp_path: Path, database: Database, metadata: MetaData) -> Migrations:
    context = BoundedContextMigrations("billing", tmp_path / "billing")
    context.store("main", AlembicEngine(metadata, database))
    return Migrations([context])


def test_a_first_step_has_nothing_to_warn_about(tmp_path, database):
    migrations = billing(tmp_path, database, tables(total=Column(Numeric, nullable=False)))

    step = migrations.revision("billing", "main", "create invoice")

    assert migrations.warnings(step) == []


def test_a_renamed_column_is_written_as_a_loss_and_said(tmp_path, database):
    before = billing(tmp_path, database, tables(total=Column(Numeric)))
    before.revision("billing", "main", "create invoice")
    before.upgrade()
    migrations = billing(tmp_path, database, tables(amount=Column(Numeric, nullable=False)))

    step = migrations.revision("billing", "main", "total is amount")

    assert migrations.warnings(step) == [
        "adds invoice.amount NOT NULL without a server_default: it fails when the table has rows",
        "drops column invoice.total with everything it holds",
        "drops invoice.total and adds invoice.amount: when it is a rename, "
        "alter_column(new_column_name=...) preserves what the column holds",
    ]


def test_a_dropped_table_is_said(tmp_path, database):
    migrations = billing(tmp_path, database, tables(total=Column(Numeric)))
    step = migrations.revision("billing", "main", "create invoice")
    body = migrations.chain("billing", "main").folder / step.file
    body.write_text(
        body.read_text().replace(
            "def upgrade() -> None:", "def upgrade() -> None:\n    op.drop_table('legacy')"
        )
    )

    assert migrations.warnings(step) == ["drops table legacy with everything it holds"]


def test_the_store_remembers_the_body_each_step_had(tmp_path, database):
    migrations = billing(tmp_path, database, tables(number=Column(String(20))))
    step = migrations.revision("billing", "main", "create invoice")
    migrations.upgrade()
    assert migrations.check() == []

    body = migrations.chain("billing", "main").folder / step.file
    body.write_text(body.read_text().replace("length=20", "length=40"))
    migrations.hash(offline=True)

    with pytest.raises(MigrationRefused, match="applied with another body"):
        migrations.upgrade()
    migrations.resolve("billing", "main", at=step.id)
    assert migrations.upgrade() == []


def test_a_step_reverted_and_edited_is_applied_as_it_is_now(tmp_path, database):
    migrations = billing(tmp_path, database, tables(number=Column(String(20))))
    step = migrations.revision("billing", "main", "create invoice")
    migrations.upgrade()
    migrations.downgrade(to="base")

    body = migrations.chain("billing", "main").folder / step.file
    body.write_text(body.read_text().replace("nullable=True", "nullable=False"))
    migrations.hash()
    migrations.upgrade()

    assert not [one for one in migrations.check() if "another body" in one]
