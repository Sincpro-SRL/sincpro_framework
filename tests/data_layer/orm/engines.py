"""The engines a suite runs on: SQLite always, and a Postgres when one is given.

    make test-integration        # the whole suite, on servers Docker starts for it
    SINCPRO_POSTGRES_URL=postgresql+psycopg://postgres:test@localhost:55432/fw make test

The suites that depend on what the engine does — isolation, locks, its error codes, a foreign
key it enforces — take the `engine_url` fixture and run once per engine.
"""

import os

import pytest
from sqlalchemy import MetaData, create_engine, make_url, text

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database


def _database_of_this_worker(server: str | None) -> str | None:
    """The database this process empties: the one given, or, when the suite runs over several
    workers, one per worker beside it — `fresh` starts from no table at all, and another worker's
    tables are not its own."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if server is None or worker is None:
        return server
    given = make_url(server)
    own = given.set(database=f"{given.database}_{worker}")
    engine = create_engine(given, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        named = text("SELECT 1 FROM pg_database WHERE datname = :name")
        if connection.execute(named, {"name": own.database}).scalar() is None:
            connection.execute(text(f'CREATE DATABASE "{own.database}"'))
    engine.dispose()
    return own.render_as_string(hide_password=False)


POSTGRES_URL = _database_of_this_worker(os.environ.get("SINCPRO_POSTGRES_URL"))

ENGINES = [
    pytest.param("sqlite://", id="sqlite"),
    *([pytest.param(POSTGRES_URL, id="postgresql")] if POSTGRES_URL else []),
]
"""Named by the engine: every worker collects the same tests, each on a database of its own."""


def fresh(url: str, metadata: MetaData, **options) -> Database:
    """A database with exactly these tables, empty: created in memory on SQLite; on a server,
    in a `public` schema emptied first, so another suite's tables never stand in the way."""
    database = Database(url, **options)
    if database.engine.dialect.name == "postgresql":
        with database.engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    metadata.create_all(database.engine)
    return database
