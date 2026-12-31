"""`AlembicEngine`: the engine the framework ships for SQL stores.

Two contexts on one SQLite database: `common` owns `partner`, `billing` owns `invoice` with a
foreign key to it. Each chain keeps its own version table, autogenerate looks only at the
context's own tables, and the orchestrator runs them in one order.

A foreign key into another context names that context's column — `ForeignKey(partner.c.id)` —
not the string `"partner.id"`, which SQLAlchemy resolves only inside one `MetaData`.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import (
    Column,
    Enum,
    ForeignKey,
    Integer,
    Interval,
    MetaData,
    String,
    Table,
    Text,
    TypeDecorator,
    inspect,
)
from sqlalchemy.types import UserDefinedType

from sincpro_framework.data_layer.migrations import (
    BoundedContextMigrations,
    Chain,
    ChainState,
    Migrations,
)
from sincpro_framework.data_layer.migrations.domain import exceptions
from sincpro_framework.data_layer.orm import Database, JsonText, TypedJson
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
    version_table,
)

from .engines import fresh


def _common_tables() -> MetaData:
    metadata = MetaData()
    Table(
        "partner",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String(80)),
    )
    return metadata


def _billing_tables(common_tables: MetaData) -> MetaData:
    partner = common_tables.tables["partner"]
    metadata = MetaData()
    Table(
        "invoice",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("partner_id", Integer, ForeignKey(partner.c.id)),
    )
    return metadata


@pytest.fixture
def database(tmp_path: Path) -> Database:
    return Database(f"sqlite:///{tmp_path / 'erp.sqlite3'}")


def _migrations(tmp_path: Path, database: Database, common_tables: MetaData) -> Migrations:
    common = BoundedContextMigrations("common", tmp_path / "common")
    common.store("main", AlembicEngine(common_tables, database))
    billing = BoundedContextMigrations("billing", tmp_path / "billing")
    billing.store("main", AlembicEngine(_billing_tables(common_tables), database))
    return Migrations([common, billing])


def _tables(database: Database) -> set[str]:
    return set(inspect(database.engine).get_table_names())


def test_each_context_migrates_its_own_tables_with_its_own_version_table(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())
    partner = migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    invoice = migrations.revision("billing", "main", "create invoice", requires=[partner.key])

    body = migrations.chain("billing", "main").folder / invoice.file
    assert "create_table('partner'" not in body.read_text()

    migrations.upgrade()

    assert {"partner", "invoice"} <= _tables(database)
    assert {"alembic_version__common__main", "alembic_version__billing__main"} <= _tables(
        database
    )
    assert {one.state for one in migrations.status().chains.values()} == {
        ChainState.UP_TO_DATE
    }


def test_a_step_body_is_named_by_its_id(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())

    step = migrations.revision("common", "main", "create partner")

    assert Path(step.file).name.startswith(step.id)
    body = migrations.chain("common", "main").folder / step.file
    assert f'revision = "{step.id}"' in body.read_text()


def test_downgrade_to_base_drops_what_every_context_created(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())
    migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    migrations.revision("billing", "main", "create invoice")
    migrations.upgrade()

    reverted = migrations.downgrade(to="base")

    assert [step.message for step in reverted] == ["create invoice", "create partner"]
    assert "partner" not in _tables(database) and "invoice" not in _tables(database)


def test_a_column_declared_without_a_revision_is_reported_as_drift(tmp_path, database):
    common_tables = _common_tables()
    migrations = _migrations(tmp_path, database, common_tables)
    migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    migrations.revision("billing", "main", "create invoice")
    migrations.upgrade()
    assert migrations.check() == []

    common_tables.tables["partner"].append_column(Column("tax_id", String(20)))

    problems = migrations.check()
    assert "common/main: column partner.tax_id is declared but no step adds it" in problems


def test_a_store_behind_its_steps_is_not_checked_for_drift(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())
    migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    migrations.revision("billing", "main", "create invoice")

    assert migrations.check() == []  # a table no step created yet is not drift


def test_resolve_records_where_the_store_really_stands(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())
    first = migrations.revision("common", "main", "create partner")
    migrations.upgrade()

    migrations.resolve("common", "main", at=None)
    assert migrations.status().chains["common/main"].state == ChainState.BEHIND

    migrations.resolve("common", "main", at=first.id)
    assert migrations.status().chains["common/main"].state == ChainState.UP_TO_DATE


def test_a_step_that_fails_part_way_on_sqlite_leaves_the_store_dirty(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())
    first = migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    broken = migrations.revision("common", "main", "half done")
    body = migrations.chain("common", "main").folder / broken.file
    body.write_text(f'''"""half done"""

import sqlalchemy as sa
from alembic import op

revision = "{broken.id}"
down_revision = "{first.id}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("t1", sa.Column("id", sa.Integer))
    raise RuntimeError("boom")


def downgrade() -> None:
    op.drop_table("t1")
''')
    migrations.hash()

    with pytest.raises(exceptions.MigrationFailed, match="half done"):
        migrations.upgrade()

    assert "t1" in _tables(database)  # SQLite does not take DDL back
    status = migrations.status().chains["common/main"]
    assert status.state == ChainState.DIRTY and status.position.head == first.id


def test_version_tables_of_different_chains_never_share_a_name():
    folder = Path(".")

    assert version_table(Chain("a_b", "c", folder)) != version_table(
        Chain("a", "b_c", folder)
    )
    with pytest.raises(ValueError, match="63"):
        version_table(Chain("a" * 40, "b" * 30, folder))


def test_a_store_with_several_heads_is_refused(tmp_path, database):
    migrations = _migrations(tmp_path, database, _common_tables())
    migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    table = version_table(migrations.chain("common", "main"))
    with database.engine.begin() as connection:
        connection.exec_driver_sql(f"INSERT INTO {table} (version_num) VALUES ('other')")

    with pytest.raises(exceptions.MigrationRefused, match="common/main.*several heads"):
        migrations.status()


def test_a_revision_on_a_store_that_is_behind_is_refused_and_records_nothing(
    tmp_path, database
):
    migrations = _migrations(tmp_path, database, _common_tables())
    migrations.revision("common", "main", "create partner")

    with pytest.raises(exceptions.MigrationRefused, match="common/main.*upgrade"):
        migrations.revision("common", "main", "second")

    assert [step.message for step, _ in migrations.status().timeline] == ["create partner"]


# ---------------------------------------------------------------------------------------------
# Column types a project declares
# ---------------------------------------------------------------------------------------------


class JsonList(TypeDecorator):
    """A project's column type whose constructor takes an argument `repr()` does not show."""

    impl = Text
    cache_ok = True

    def __init__(self, item_type: type) -> None:
        super().__init__()
        self.item_type = item_type


class Point(UserDefinedType):
    """A type with no `impl` — the kind a project maps with `render_types`."""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "TEXT"


def _custom_tables() -> MetaData:
    metadata = MetaData()
    Table(
        "run",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("entities", JsonList(dict)),
        Column("payload", JsonText()),
        Column("elapsed", Interval()),
    )
    return metadata


def _context(tmp_path: Path, engine: AlembicEngine) -> Migrations:
    execution = BoundedContextMigrations("execution", tmp_path / "execution")
    execution.store("main", engine)
    return Migrations([execution])


def test_a_project_column_type_is_written_as_its_impl_and_never_imported(tmp_path, database):
    migrations = _context(tmp_path, AlembicEngine(_custom_tables(), database))

    step = migrations.revision("execution", "main", "create run")

    body = (migrations.chain("execution", "main").folder / step.file).read_text()
    assert "sqlalchemy.Column('entities', sqlalchemy.Text()" in body
    assert "sqlalchemy.Column('payload', sqlalchemy.Text()" in body
    assert "sqlalchemy.Interval()" in body  # a type SQLAlchemy ships stays itself
    assert __name__ not in body and "custom_fields" not in body
    migrations.upgrade()
    assert "run" in _tables(database)
    assert migrations.check() == []


@dataclass
class Shape:
    width: int
    height: int


def test_a_typed_json_column_is_written_as_the_stores_own_json_type(tmp_path, engine_url):
    """`JSONB` on Postgres, `JSON` elsewhere — what the store holds, and nothing of the project."""
    metadata = MetaData()
    Table(
        "box",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("size", TypedJson(Shape)),
        Column("sizes", TypedJson(list[Shape]), nullable=False),
    )
    database = fresh(engine_url, MetaData())
    migrations = _context(tmp_path, AlembicEngine(metadata, database))

    step = migrations.revision("execution", "main", "create box")

    body = (migrations.chain("execution", "main").folder / step.file).read_text()
    written = {
        "sqlite": "sqlalchemy.JSON(none_as_null=True)",
        "postgresql": "postgresql.JSONB(none_as_null=True, astext_type=sqlalchemy.Text())",
    }[database.engine.dialect.name]
    assert f"sqlalchemy.Column('size', {written}, nullable=True)" in body
    assert __name__ not in body and "custom_fields" not in body and "Shape" not in body
    migrations.upgrade()
    assert "box" in _tables(database)
    assert migrations.check() == []


class Stage(StrEnum):
    DRAFT = "draft"
    POSTED = "posted"


def test_the_choices_of_an_enum_are_written_as_the_texts_they_are(tmp_path, database):
    """`values_callable=list` hands over the members, and a step that wrote them as Python prints
    them, `<Stage.DRAFT: 'draft'>`, would be a file nobody can run."""
    metadata = MetaData()
    Table(
        "document",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("stage", Enum(Stage, values_callable=list, native_enum=False, length=20)),
    )
    migrations = _context(tmp_path, AlembicEngine(metadata, database))

    step = migrations.revision("execution", "main", "create document")

    body = (migrations.chain("execution", "main").folder / step.file).read_text()
    assert "sqlalchemy.Enum('draft', 'posted', name='stage', native_enum=False" in body
    migrations.upgrade()
    assert "document" in _tables(database)
    assert migrations.check() == []


def test_render_types_decides_how_a_type_is_written_in_a_step(tmp_path, database):
    metadata = MetaData()
    Table(
        "place",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("where", Point()),
        Column("payload", JsonText()),
    )
    engine = AlembicEngine(
        metadata, database, render_types={Point: Text(), JsonText: String(4000)}
    )
    migrations = _context(tmp_path, engine)

    step = migrations.revision("execution", "main", "create place")

    body = (migrations.chain("execution", "main").folder / step.file).read_text()
    assert "sqlalchemy.Column('where', sqlalchemy.Text()" in body
    assert "sqlalchemy.Column('payload', sqlalchemy.String(length=4000)" in body
    migrations.upgrade()
    assert "place" in _tables(database)


# ---------------------------------------------------------------------------------------------
# A database that already has its tables
# ---------------------------------------------------------------------------------------------


def _existing_database(tmp_path: Path, metadata: MetaData) -> Database:
    """The database as another tool left it: its tables, and that tool's `alembic_version`."""
    database = Database(f"sqlite:///{tmp_path / 'existing.sqlite3'}")
    metadata.create_all(database.engine)
    with database.engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32))")
        connection.exec_driver_sql("INSERT INTO alembic_version VALUES ('3f2a9c1d7b4e')")
    return database


def _baseline(tmp_path: Path, metadata: MetaData) -> str:
    """The baseline step, autogenerated against an empty store."""
    empty = Database(f"sqlite:///{tmp_path / 'empty.sqlite3'}")
    return (
        _context(tmp_path, AlembicEngine(metadata, empty))
        .revision("execution", "main", "baseline")
        .id
    )


def test_adopt_records_an_existing_database_on_the_last_step(tmp_path):
    metadata = _custom_tables()
    database = _existing_database(tmp_path, metadata)
    baseline = _baseline(tmp_path, metadata)
    migrations = _context(tmp_path, AlembicEngine(metadata, database))
    assert migrations.status().chains["execution/main"].state == ChainState.BEHIND

    adopted = migrations.adopt("execution", "main")

    assert adopted.id == baseline
    assert migrations.status().chains["execution/main"].state == ChainState.UP_TO_DATE
    assert migrations.check() == []
    assert migrations.upgrade() == []


def test_adopt_refuses_a_database_that_differs_from_the_code(tmp_path):
    database = _existing_database(tmp_path, _custom_tables())
    declared = _custom_tables()
    declared.tables["run"].append_column(Column("stage", String(16)))
    _baseline(tmp_path, declared)
    migrations = _context(tmp_path, AlembicEngine(declared, database))

    with pytest.raises(exceptions.MigrationRefused, match="run.stage is declared"):
        migrations.adopt("execution", "main")

    assert migrations.status().chains["execution/main"].position.head is None


def test_adopt_refuses_a_store_that_already_stands_on_a_step(tmp_path, database):
    migrations = _context(tmp_path, AlembicEngine(_custom_tables(), database))
    migrations.revision("execution", "main", "create run")
    migrations.upgrade()

    with pytest.raises(exceptions.MigrationRefused, match="already stands on"):
        migrations.adopt("execution", "main")
