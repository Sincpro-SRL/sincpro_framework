"""`PostgresNoticeChannel`: change notices across every replica on one Postgres — `pg_notify` to
announce, one `LISTEN` connection per process to hear.

    store_context_in(store, notice_channel=PostgresNoticeChannel(database))

Context: for a service with no Redis that already shares one Postgres. The listening connection
is taken out of the pool (`detach`) and closed when the last listener leaves: it is never handed
back to the pool still listening. On another engine (SQLite) it is refused when built — name a
channel that engine has, or none.
"""

import threading
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database
from sincpro_framework.data_layer.store import ChangeNotice, NoticeChannel
from sincpro_framework.data_layer.store.infrastructure.listeners import Heard, Listeners
from sincpro_framework.exceptions import ProgrammingError


class PostgresNoticeChannel(NoticeChannel):
    """`LISTEN`/`NOTIFY` on `database`, on the channel `name`."""

    def __init__(
        self, database: Database, name: str = ChangeNotice.NAMESPACE.lower()
    ) -> None:
        if database.engine.dialect.name != "postgresql":
            raise ProgrammingError(
                f"PostgresNoticeChannel needs Postgres, not {database.engine.dialect.name}: name "
                "another channel, or none — the positions are read again every second"
            )
        self.database = database
        self.name: str = name[:63]
        self._listeners = Listeners(self._hearing, f"{self.name}-notices")

    def _hearing(self, tell: Heard, stopped: threading.Event) -> None:
        """A connection of its own, `LISTEN`ing, asked at least every second whether to stop."""
        raw = self.database.engine.raw_connection()
        connection: Any = raw.driver_connection
        raw.detach()
        try:
            connection.autocommit = True
            connection.execute(f'LISTEN "{self.name}"')
            while not stopped.is_set():
                for notice in connection.notifies(timeout=1.0, stop_after=1):
                    tell(notice.payload)
        finally:
            connection.close()

    def announce(self, topic: str) -> None:
        with self.database.session() as session:
            session.execute(select(func.pg_notify(self.name, topic)))

    def listen(self, heard: Heard) -> Callable[[], None]:
        return self._listeners.add(heard)
