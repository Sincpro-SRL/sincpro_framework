"""A members context on a real SQLite database: registering writes a row through a session of
the framework's `Database`; its seeds and its one invariant are what the environment tests run.
"""

from pathlib import Path
from typing import Any

from sqlalchemy import Column, Integer, MetaData, String, Table, insert, select, text

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import StoreSection
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.entrypoints.entrypoint.decorators import rest
from sincpro_framework.testing import Seeds, TestEnvironment, TestExposure

metadata = MetaData()
members_table = Table(
    "members",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String, nullable=False),
    Column("dues_owed", Integer, nullable=False),
)
bookkeeping_table = Table(
    "alembic_version__members__main",
    metadata,
    Column("version_num", String, primary_key=True),
)


class CommandRegisterMember(DataTransferObject):
    name: str
    dues_owed: int = 0


class ResponseRegisterMember(DataTransferObject):
    id: int


def members_context(database: Database) -> UseFramework:
    members = UseFramework("members", log_after_execution=False)

    @members.feature(CommandRegisterMember)
    @rest.post("/members")
    class RegisterMember(Feature):
        def execute(self, dto: CommandRegisterMember) -> ResponseRegisterMember:
            members.logger.info("registering a member", name=dto.name)
            with database.session() as session:
                member_id = session.execute(
                    insert(members_table)
                    .values(name=dto.name, dues_owed=dto.dues_owed)
                    .returning(members_table.c.id)
                ).scalar_one()
                return ResponseRegisterMember(id=member_id)

    return members


def members_named(database: Database) -> list[str]:
    with database.engine.connect() as connection:
        return list(connection.execute(select(members_table.c.name).order_by("id")).scalars())


def members_environment(
    folder: Path, isolation: Any = None, url: str | None = None
) -> tuple[TestEnvironment, Database, UseFramework]:
    """The environment of a members context — on a database file in `folder`, or at `url`, a
    Postgres whose `public` schema is emptied first."""
    from sincpro_framework.testing import Isolation, TestDatabase

    database = Database(url or f"sqlite:///{folder / 'members.sqlite3'}")
    if database.engine.dialect.name == "postgresql":
        with database.engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    members = members_context(database)
    seeds = Seeds()

    @seeds.seed
    def two_members() -> dict[str, Any]:
        maria = members(CommandRegisterMember(name="María"), ResponseRegisterMember)
        juan = members(CommandRegisterMember(name="Juan"), ResponseRegisterMember)
        return {"maria": maria.id, "juan": juan.id}

    @seeds.seed
    def a_member_who_owes_negative_dues() -> dict[str, Any]:
        created = two_members()
        luis = members(
            CommandRegisterMember(name="Luis", dues_owed=-1), ResponseRegisterMember
        )
        return {**created, "luis": luis.id}

    @seeds.seed
    def a_member(name: str = "Ana") -> ResponseRegisterMember:
        return members(CommandRegisterMember(name=name), ResponseRegisterMember)

    def nobody_owes_negative_dues() -> list[str]:
        with database.engine.connect() as connection:
            return list(
                connection.execute(
                    select(members_table.c.name).where(members_table.c.dues_owed < 0)
                ).scalars()
            )

    exposure = TestExposure(members)
    exposure.stores(StoreSection.DRAFTS)
    environment = TestEnvironment(
        databases=[TestDatabase(database, metadata, isolation or Isolation.EMPTY_TABLES)],
        seeds=seeds,
        invariants=[nobody_owes_negative_dues],
        buses=[members],
        exposures=[exposure],
    )
    return environment, database, members
