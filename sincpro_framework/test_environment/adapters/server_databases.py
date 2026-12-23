"""`ServerDatabases`: the databases a run creates on a PostgreSQL server, taken away with it.

Context: a suite that runs in parallel needs a database for each worker, and only the run knows how
many. One that was already there is somebody's: it is used, and never taken away.
"""

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import URL, Connection, create_engine, make_url, text

IS_THERE = text("SELECT 1 FROM pg_database WHERE datname = :name")


@contextmanager
def _server_of(url: URL) -> Generator[Connection]:
    """A connection to the server of `url`, not to its database."""
    engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            yield connection
    finally:
        engine.dispose()


class ServerDatabases:
    """What a run created, for it alone to drop."""

    def __init__(self) -> None:
        self._created: list[URL] = []

    def create(self, database: str) -> None:
        """The database of a SQLAlchemy URL, when its server has none of that name. Nothing on another
        engine: a SQLite file is created by whoever opens it."""
        url = make_url(database)
        if url.get_backend_name() != "postgresql":
            return
        with _server_of(url) as server:
            if server.execute(IS_THERE, {"name": url.database}).first() is None:
                quoted = server.dialect.identifier_preparer.quote(url.database or "")
                server.execute(text(f"CREATE DATABASE {quoted}"))
                self._created.append(url)

    def close(self) -> None:
        """Drop what this run created, whoever is still connected to it."""
        while self._created:
            url = self._created.pop()
            with _server_of(url) as server:
                quoted = server.dialect.identifier_preparer.quote(url.database or "")
                server.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
