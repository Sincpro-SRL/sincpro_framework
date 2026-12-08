"""The sessions of one owner, in the context store — the same place a draft and a pipeline run go.

    SINCPRO_INTERACTION_CONTEXT : <owner> : sales.BuyTicket : <id>
    SINCPRO_INTERACTION_PRESENCE : <owner> : sales.BuyTicket : <id>

The owner is `Owner.of` over the keys the class names. An empty owner is everybody's. The
presence document is not an entry: a heartbeat merges into it and never takes the session's
version.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, unquote

from sincpro_framework.context import (
    Context,
    ContextKey,
    ContextStore,
    Entry,
    Owner,
    use_context,
)


def _fresh(at: str | None, now: datetime, ttl: timedelta) -> bool:
    """Whether a heartbeat at `at` still counts."""
    if not at:
        return False
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return now - moment <= ttl


def expired(expires_at: str | None, now: datetime) -> bool:
    """Whether the session's own deadline has passed. No deadline never expires."""
    return bool(expires_at) and expires_at <= now.isoformat()


class Sessions:
    """The sessions of one owner, read once from the context that opened them."""

    def __init__(
        self, store: ContextStore, context: Mapping[Any, Any], by: Sequence[str]
    ) -> None:
        """Sessions in `store` for the owner `context` names by `by`."""
        self.store = store
        self.context = context
        self.owner = Owner.of(context, by)

    def _folder(self, interaction: str) -> str:
        """The folder of one class's sessions for this owner."""
        return f"{ContextKey.INTERACTION_CONTEXT}:{self.owner}:{quote(interaction, safe='')}"

    def _presence_key(self, interaction: str, session_id: str) -> str:
        """Where the heartbeats of one session merge. Not the session's entry."""
        return (
            f"{ContextKey.INTERACTION_PRESENCE}:{self.owner}:"
            f"{quote(interaction, safe='')}:{quote(session_id, safe='')}"
        )

    def key(self, interaction: str, session_id: str) -> str:
        """The entry key of one session. The id is the last segment, so a listing by folder
        finds it."""
        return f"{self._folder(interaction)}:{quote(session_id, safe='')}"

    def read(self, interaction: str, session_id: str) -> Entry | None:
        """The live entry, or none."""
        return self.store.get_entry(self.key(interaction, session_id))

    def save(
        self,
        interaction: str,
        session_id: str,
        values: Mapping[str, Any],
        expected: int,
    ) -> Entry:
        """`values` under a new version when `expected` is the one there now. `0` creates it.
        Anything else raises `EntryConflict`."""
        return self.store.save_entry(
            self.key(interaction, session_id), dict(values), expected
        )

    def delete(self, interaction: str, session_id: str) -> None:
        """The entry is gone. A second delete is not an error."""
        self.store.delete_entry(self.key(interaction, session_id))

    def due(self, interaction: str, now: datetime) -> list[tuple[str, int]]:
        """`(id, version)` of entries whose `expires_at` has passed and that `release` has not
        already swept."""
        found: list[tuple[str, int]] = []
        for key in self.store.list_entries(self._folder(interaction)):
            entry = self.store.get_entry(key)
            if entry is None or entry.values.get("released"):
                continue
            expires = entry.values.get("expires_at")
            if expires and expires <= now.isoformat():
                found.append((unquote(key.rsplit(":", 1)[-1]), entry.version))
        return found

    def heartbeat(
        self,
        interaction: str,
        session_id: str,
        client_id: str,
        user: str,
        says: str,
        at: datetime,
        ttl: timedelta,
    ) -> None:
        """Record one client. A client quiet for `ttl` is dropped. This does not touch the
        session entry."""
        key = self._presence_key(interaction, session_id)
        moment = at.isoformat()

        def merging(held: dict[str, Any]) -> dict[str, Any]:
            clients = dict(held.get("clients") or {})
            clients[client_id] = {"user": user, "says": says, "at": moment}
            fresh = {
                one: values
                for one, values in clients.items()
                if _fresh(values.get("at"), at, ttl)
            }
            return {"clients": fresh}

        self.store.change(key, merging)

    def who(
        self, interaction: str, session_id: str, now: datetime, ttl: timedelta
    ) -> list[dict[str, str]]:
        """The clients still fresh, oldest first."""
        held = self.store.load(self._presence_key(interaction, session_id)) or {}
        clients = held.get("clients") or {}
        alive = [
            {"client_id": client_id, **values}
            for client_id, values in clients.items()
            if _fresh(values.get("at"), now, ttl)
        ]
        alive.sort(key=lambda one: one.get("at", ""))
        return alive

    @classmethod
    def of(
        cls,
        by: Sequence[str],
        context: Context | None = None,
        store: ContextStore | None = None,
    ) -> "Sessions":
        """The sessions of whoever is in play — or of `context` — over the keys `by`."""
        read = context if context is not None else use_context()
        return cls(read.store_in_use(store), read, by)


__all__ = ["Sessions", "expired"]
