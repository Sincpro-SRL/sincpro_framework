"""The interactions of one owner, in the context store — where a draft and a pipeline run go.

    SINCPRO_INTERACTION_CONTEXT  : <owner> : sales.BuyTicket : <id>    the state, versioned
    SINCPRO_INTERACTION_PRESENCE : <owner> : sales.BuyTicket : <id>    who is here, merged
    SINCPRO_INTERACTION_OWNERS   : sales.BuyTicket                     every owner that started one

The owner is `Owner.of` over the keys the class names: empty is everybody's. Presence is a
document apart, merged by each heartbeat, so a client saying it is here never moves the version
another client is writing over. The owners document is merged too, before an owner's first
interaction is stored: a sweep walks it to give back what every owner holds, without a user in
play.

Presence and owners are the framework's own documents, nested: they are JSON in the store's
key-value section (`key_value_store()`), merged atomically, never through the context's codec —
which carries one level of simple values, as a header does.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, unquote

from sincpro_framework.context import (
    ContextKey,
    ContextStore,
    Entry,
    Owner,
)
from sincpro_framework.data_layer.store import ChangeNotices, KeyValueStore
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions.domain.calls import OWNER_MARK, ClientPresent
from sincpro_framework.sincpro_logger import logger


@dataclass(frozen=True)
class StoredInteraction:
    """One interaction as the store holds it: the state as JSON, its version, when it expires,
    and whether `release` already ran."""

    state: dict[str, Any]
    version: int
    expires_at: datetime | None
    released: bool
    timers: list[dict[str, Any]] = field(default_factory=list)
    """The calls it scheduled to itself, not run yet."""
    answered: dict[str, Any] = field(default_factory=dict)
    """The result of each `call_id` already run."""
    changes: list[dict[str, Any]] = field(default_factory=list)
    """The fields each recent write changed, over the version it read (`Concurrency.MERGE`)."""
    history: list[dict[str, Any]] = field(default_factory=list)
    """The writes the class remembers, the oldest first."""

    def due(self, now: datetime) -> list[dict[str, Any]]:
        """Its timers whose moment came, the earliest first."""
        return sorted(
            (one for one in self.timers if datetime.fromisoformat(one["at"]) <= now),
            key=lambda one: one["at"],
        )

    def expired(self, now: datetime) -> bool:
        """Whether its deadline has passed. One without a deadline never expires."""
        return self.expires_at is not None and self.expires_at <= now


def _merged(
    store: KeyValueStore,
    key: str,
    changing: Callable[[dict[str, Any]], dict[str, Any]],
    ttl: timedelta | None = None,
) -> dict[str, Any]:
    """`changing` applied to the JSON document under `key` and written over exactly what was
    read — every replica races safely.

    1. The document read back — `{}` when there is none.
    2. Unchanged: nothing to write.
    3. Written with the store's atomic `add` when it was not there, its `replace` otherwise;
       another writer in between → back to 1.
    Final: the changed document. A store that cannot compare before it writes has it written
    as `set` does — best effort.
    """
    while True:
        data = store.get(key)
        held = {} if data is None else json.loads(data)
        changed = changing(dict(held))
        encoded = json.dumps(changed, separators=(",", ":")).encode()
        if encoded == data:
            return changed
        if data is None:
            written = store.add(key, encoded, ttl)
        else:
            try:
                written = store.replace(key, data, encoded, ttl)
            except ProgrammingError:
                store.set(key, encoded, ttl)
                return changed
        if written:
            return changed


def _stored(entry: Entry) -> StoredInteraction:
    """An entry read back. A deadline without a zone is UTC: the base writes them all in UTC."""
    deadline = entry.values.get("expires_at")
    expires_at = datetime.fromisoformat(deadline) if deadline else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return StoredInteraction(
        entry.values["state"],
        entry.version,
        expires_at,
        bool(entry.values.get("released")),
        list(entry.values.get("timers") or []),
        dict(entry.values.get("answered") or {}),
        list(entry.values.get("changes") or []),
        list(entry.values.get("history") or []),
    )


class InteractionEntries:
    """The interactions of one class for one owner, read from the context that opened them."""

    def __init__(
        self,
        store: ContextStore,
        notices: ChangeNotices,
        context: Mapping[Any, Any],
        by: Sequence[str],
        name: str,
    ) -> None:
        """The interactions `name` (`sales.BuyTicket`) in `store`, of the owner `context`
        names by the keys `by`, each change told on `notices`."""
        self.store = store
        self.context = context
        self.name = name
        self.owner = Owner.of(context, by)
        self.owner_values = {
            str(key): context.get(key) for key in by if context.get(key) is not None
        }
        """What the context says of each key of the owner — how a sweep opens a context the
        bus accepted. A key the context did not say stays absent: the owner is the same."""
        self.owners_key = f"{ContextKey.INTERACTION_OWNERS}:{quote(name, safe='')}"
        self.folder = f"{ContextKey.INTERACTION_CONTEXT}:{self.owner}:{quote(name, safe='')}"
        self.presence_folder = (
            f"{ContextKey.INTERACTION_PRESENCE}:{self.owner}:{quote(name, safe='')}"
        )
        self.notices = notices

    def topic(self, interaction_id: str) -> str:
        """What the changes of one interaction are told on: its class, its owner's mark and its
        id (`interaction:sales.BuyTicket:9f2c…:T-9`). The mark is a digest of the owner, never
        the owner: two tenants that share an id (`dues-2026-12`) never hear each other, and a
        notice never says whose it is."""
        mark = hashlib.sha256(self.owner.encode()).hexdigest()[:OWNER_MARK]
        return f"interaction:{self.name}:{mark}:{interaction_id}"

    def notify(self, interaction_id: str, position: str) -> None:
        """The interaction stands at `position` now — its version, empty once dropped. What was
        stored stays stored when the notice cannot be told: a client streaming it reads the
        position again."""
        try:
            self.notices.notify(self.topic(interaction_id), position)
        except Exception as error:
            logger.warning(f"{self.name} {interaction_id}: its change was not told: {error}")

    def key(self, interaction_id: str) -> str:
        """The entry of one interaction. Its id is the last segment, so a listing finds it."""
        return f"{self.folder}:{quote(interaction_id, safe='')}"

    def read(self, interaction_id: str) -> StoredInteraction | None:
        """The stored interaction, or none."""
        entry = self.store.get_entry(self.key(interaction_id))
        return None if entry is None else _stored(entry)

    def register_owner(self, interaction_id: str | None = None) -> None:
        """This owner in the owners document, before its first interaction is stored: an owner
        with none yet costs a sweep one empty listing; an interaction no sweep finds would hold
        what it holds forever. With `interaction_id`, the owner of that id too: what `signal`
        finds the interaction by, from a caller that is not its owner."""
        store = self.store.key_value_store()
        _merged(store, self.owners_key, lambda held: {**held, self.owner: self.owner_values})
        if interaction_id is not None:
            store.set(
                f"{self.owners_key}:{quote(interaction_id, safe='')}",
                json.dumps(self.owner_values, separators=(",", ":")).encode(),
                None,
            )

    def owner_of(self, interaction_id: str) -> dict[str, Any] | None:
        """What the context said of the owner keys when `interaction_id` was opened — none for an id
        never opened."""
        data = self.store.key_value_store().get(
            f"{self.owners_key}:{quote(interaction_id, safe='')}"
        )
        return None if data is None else json.loads(data)

    def save(
        self,
        interaction_id: str,
        stored: StoredInteraction,
        expected: int,
    ) -> int:
        """Store the interaction over `expected` — `0` creates it — and answer the new version. A
        version that moved raises `EntryConflict`."""
        if expected == 0:
            self.register_owner(interaction_id)
        entry = self.store.save_entry(
            self.key(interaction_id),
            {
                "state": stored.state,
                "expires_at": (
                    None if stored.expires_at is None else stored.expires_at.isoformat()
                ),
                "released": stored.released,
                "timers": stored.timers,
                "answered": stored.answered,
                "changes": stored.changes,
                "history": stored.history,
            },
            expected,
        )
        self.notify(interaction_id, str(entry.version))
        return entry.version

    def delete(self, interaction_id: str) -> None:
        """The entry is gone, and told so. A second delete is not an error."""
        self.store.delete_entry(self.key(interaction_id))
        self.notify(interaction_id, "")

    def stored(self) -> list[tuple[str, StoredInteraction]]:
        """Every interaction of this owner, with its id, the most recently written first. One
        read per entry: the store lists keys, not values."""
        found: list[tuple[str, StoredInteraction]] = []
        for key in self.store.list_entries(self.folder):
            entry = self.store.get_entry(key)
            if entry is not None:
                found.append((unquote(key.rsplit(":", 1)[-1]), _stored(entry)))
        return found

    def owners(self) -> list[dict[str, Any]]:
        """What the context said of the owner keys, for every owner that started an
        interaction of this class."""
        data = self.store.key_value_store().get(self.owners_key)
        return [] if data is None else list(json.loads(data).values())

    def heartbeat(self, interaction_id: str, present: ClientPresent, ttl: timedelta) -> None:
        """Merge one client into who is here, and drop every client quiet for longer than
        `ttl`. The interaction's entry is not touched."""

        def merging(held: dict[str, Any]) -> dict[str, Any]:
            clients = {**held, present.client_id: present.model_dump(mode="json")}
            return {
                client_id: values
                for client_id, values in clients.items()
                if present.at - datetime.fromisoformat(values["at"]) <= ttl
            }

        _merged(
            self.store.key_value_store(),
            f"{self.presence_folder}:{quote(interaction_id, safe='')}",
            merging,
            max(ttl, timedelta(0)) + timedelta(minutes=1),
        )

    def present(
        self, interaction_id: str, now: datetime, ttl: timedelta
    ) -> list[ClientPresent]:
        """The clients that beat within `ttl` of `now`, the longest here first."""
        data = self.store.key_value_store().get(
            f"{self.presence_folder}:{quote(interaction_id, safe='')}"
        )
        held = {} if data is None else json.loads(data)
        clients = [ClientPresent.model_validate(values) for values in held.values()]
        return sorted(
            (client for client in clients if now - client.at <= ttl),
            key=lambda client: client.at,
        )
