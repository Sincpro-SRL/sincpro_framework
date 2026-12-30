"""The refresh tokens on a database, and their table — declared by the project in its own metadata and
migrations. A token is stored by its digest, never as it is.

    DatabaseRefreshTokens(database, refresh_token_table("refresh_token", metadata))

Context: what changes atomically is decided by the database — a compare-and-set `UPDATE`
(`rotated_at IS NULL`) for a rotation —, so replicas sharing it race safely.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import Column, DateTime, Index, MetaData, Table, Text, delete, select, update

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.stored_moments import (
    read_moment,
    stored_moment,
)
from sincpro_framework.plugins.auth.accounts import RefreshRecord, RefreshTokens


def refresh_token_table(name: str, metadata: MetaData) -> Table:
    """A refresh token by its digest — never the token — its session and when it was rotated.

    out     digest TEXT PRIMARY KEY · session · subject · record (JSON) · rotated_at NULL
            · session_ends TIMESTAMP (UTC) — its session's end; a session with no absolute end, its token's
    """
    return Table(
        name,
        metadata,
        Column("digest", Text, primary_key=True),
        Column("session", Text, nullable=False),
        Column("subject", Text, nullable=False),
        Column("record", Text, nullable=False),
        Column("rotated_at", DateTime, nullable=True),
        Column("session_ends", DateTime, nullable=False),
        Index(f"ix_{name}_subject", "subject"),
        Index(f"ix_{name}_session", "session"),
    )


class DatabaseRefreshTokens(RefreshTokens):
    """Refresh tokens in `table`, rotated by a compare-and-set `UPDATE`. What ended is deleted on
    the way: a subject's ended sessions when one is saved, a session's old rotated tokens when it
    rotates."""

    def __init__(
        self,
        database: Database,
        table: Table,
        now: Callable[[], datetime] = partial(datetime.now, UTC),
        rotated_ttl: timedelta = timedelta(minutes=10),
    ) -> None:
        """`rotated_ttl` is how long a rotated token is remembered — longer than the issuer's
        `reuse_grace`; past it, its family recognizes it."""
        self.database = database
        self.table = table
        self.now = now
        self.rotated_ttl = rotated_ttl

    def _values(self, record: RefreshRecord) -> dict[str, object]:
        return {
            "digest": record.digest,
            "session": record.session,
            "subject": record.subject,
            "record": record.model_dump_json(),
            "rotated_at": stored_moment(record.rotated_at),
            "session_ends": stored_moment(record.session_ends or record.expires_at),
        }

    def _record(self, found: Any) -> RefreshRecord:
        record = RefreshRecord.model_validate_json(found.record)
        return record.model_copy(update={"rotated_at": read_moment(found.rotated_at)})

    def save(self, record: RefreshRecord) -> None:
        """An `INSERT` — a digest is saved once —, the subject's ended sessions deleted."""
        row = self.table.c
        with self.database.session() as session:
            session.execute(
                delete(self.table).where(
                    (row.subject == record.subject)
                    & (row.session_ends < stored_moment(self.now()))
                )
            )
            session.execute(self.table.insert().values(**self._values(record)))

    def find(self, digest: str) -> RefreshRecord | None:
        """The row of `digest` — `None` when unknown."""
        with self.database.session() as session:
            found = session.execute(
                select(self.table).where(self.table.c.digest == digest)
            ).first()
        return None if found is None else self._record(found)

    def find_session(self, session: str) -> RefreshRecord | None:
        """The newest row of `session` not rotated — `None` when there is none."""
        row = self.table.c
        with self.database.session() as opened:
            found = opened.execute(
                select(self.table).where((row.session == session) & row.rotated_at.is_(None))
            ).all()
        records = [self._record(one) for one in found]
        return max(records, key=lambda one: one.issued_at, default=None)

    def _forget_rotated(self, opened: Any, session: str, at: datetime) -> None:
        """The tokens of `session` rotated `rotated_ttl` before `at` deleted — of a known family
        only: nothing else would recognize the replay of another."""
        row = self.table.c
        old = opened.execute(
            select(self.table).where(
                (row.session == session)
                & (row.rotated_at < stored_moment(at - self.rotated_ttl))
            )
        ).all()
        digests = [one.digest for one in old if self._record(one).family is not None]
        if digests:
            opened.execute(delete(self.table).where(row.digest.in_(digests)))

    def rotate(self, digest: str, successor: RefreshRecord, at: datetime) -> bool:
        """One conditional `UPDATE` of a row not rotated yet, and the successor inserted in
        the same transaction — of racing rotations exactly one updates the row."""
        row = self.table.c
        with self.database.session() as session:
            done = session.execute(
                update(self.table)
                .where((row.digest == digest) & row.rotated_at.is_(None))
                .values(rotated_at=stored_moment(at))
            )
            if getattr(done, "rowcount", 0) != 1:
                return False
            session.execute(self.table.insert().values(**self._values(successor)))
            self._forget_rotated(session, successor.session, at)
        return True

    def sessions_of(self, subject: str) -> list[RefreshRecord]:
        """The subject's rows not rotated, and of them the ones still live — oldest first."""
        row = self.table.c
        now = self.now()
        with self.database.session() as session:
            found = session.execute(
                select(self.table).where((row.subject == subject) & row.rotated_at.is_(None))
            ).all()
        records = [self._record(one) for one in found]
        return sorted(
            (one for one in records if now < one.ends_at),
            key=lambda one: one.issued_at,
        )
