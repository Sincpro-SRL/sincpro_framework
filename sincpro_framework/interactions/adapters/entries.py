"""The interactions of one owner, in the context store — where a draft and a pipeline run go.

    SINCPRO_INTERACTION_CONTEXT  : <owner> : sales.BuyTicket : <id>    the state, versioned
    SINCPRO_INTERACTION_PRESENCE : <owner> : sales.BuyTicket : <id>    who is here, merged
    SINCPRO_INTERACTION_INDEX    : <owner> : sales.BuyTicket : <n>     its open ones, each with
                                                                       the moment it is due
    SINCPRO_INTERACTION_OWNERS   : sales.BuyTicket : shard : <n>       the owners holding one
    SINCPRO_INTERACTION_OWNERS   : sales.BuyTicket : <id>              every owner of one id

The owner is `Owner.of` over the keys the class names: empty is everybody's. Presence is a
document apart, merged by each heartbeat, so a client saying it is here never moves the version
another client is writing over.

**What is open, and what is due.** Each owner keeps an index of its open interactions, each with
the next moment it is due — its deadline or its earliest timer. A listing reads the index; a
sweep reads only what is due — no folder is listed, so no count of interactions is ever too large
to see. An owner is in the owners index while it holds one, spread over `OWNER_SHARDS`
documents so owners that start at once seldom write the same one; it leaves with its last.

**Every owner of an id.** Two tenants may open the same named id (`dues-2026-12`): the owners of
an id are kept together, so a `signal` runs as the one owner, or as the owner the context in play
names — never as whichever opened it last.

Presence, indexes and owners are the framework's own documents, nested: they are JSON in the
store's key-value section (`key_value_store()`), merged atomically, never through the context's
codec — which carries one level of simple values, as a header does.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from pydantic import field_validator

from sincpro_framework.context import (
    ContextKey,
    ContextStore,
    Entry,
    Owner,
)
from sincpro_framework.data_layer.store import ChangeNotices, KeyValueStore
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions.domain.calls import OWNER_MARK, ClientPresent
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject
from sincpro_framework.sincpro_logger import logger

OWNER_SHARDS = 64
"""How many documents the owners holding an interaction of a class are spread over: an owner's
first interaction rewrites one of them, not one document every owner shares."""

INDEX_SHARDS = 16
"""How many documents one owner's index of open interactions is spread over."""

PENDING = timedelta(minutes=1)
"""How long an interaction indexed and not stored yet is taken for a start on its way, never
forgotten by a listing that read it in between."""


class StoredInteraction(ImmutableDataTransferObject):
    """One interaction as the store holds it: the state as JSON, its version, when it expires,
    and whether `release` already ran."""

    state: dict[str, Any]
    version: int
    expires_at: datetime | None = None
    released: bool = False
    timers: list[dict[str, Any]] = []
    """The calls it scheduled to itself, not run yet."""
    answered: dict[str, Any] = {}
    """The result of each `call_id` already run."""
    changes: list[dict[str, Any]] = []
    """The fields each recent write changed, over the version it read (`Concurrency.MERGE`)."""
    history: list[dict[str, Any]] = []
    """The writes the class remembers, the oldest first."""
    saved_at: datetime | None = None
    """When it was last written — how a listing orders them."""

    @field_validator("expires_at")
    @classmethod
    def _of_utc(cls, deadline: datetime | None) -> datetime | None:
        """A deadline without a zone is UTC: they are all written in UTC."""
        if deadline is None or deadline.tzinfo is not None:
            return deadline
        return deadline.replace(tzinfo=UTC)

    def due(self, now: datetime) -> list[dict[str, Any]]:
        """Its timers whose moment came, the earliest first."""
        return sorted(
            (one for one in self.timers if datetime.fromisoformat(one["at"]) <= now),
            key=lambda one: one["at"],
        )

    def expired(self, now: datetime) -> bool:
        """Whether its deadline has passed. One without a deadline never expires."""
        return self.expires_at is not None and self.expires_at <= now

    def next_due(self) -> datetime | None:
        """The next moment a sweep has something to do with it — its earliest timer, or its
        deadline when that comes first —; none when it has neither.

            timers at 10:05 and 10:20, expires at 10:30   ->  10:05
            no timer, expires at 10:30                    ->  10:30
            no timer, no deadline                         ->  None, never swept
        """
        moments = [datetime.fromisoformat(one["at"]) for one in self.timers]
        if self.expires_at is not None:
            moments.append(self.expires_at)
        return min(moments, default=None)


def _interaction_in(entry: Entry) -> StoredInteraction:
    """The interaction an entry of the store holds, with its version and when it was saved."""
    return StoredInteraction.model_validate(
        {**entry.values, "version": entry.version, "saved_at": entry.saved_at}
    )


def _merged(
    store: KeyValueStore,
    key: str,
    changing: Callable[[dict[str, Any]], dict[str, Any]],
    ttl: timedelta | None = None,
) -> dict[str, Any]:
    """`changing` applied to the JSON document under `key` and written over exactly what was
    read — every replica races safely. A document `changing` leaves empty is deleted.

    1. The document read back — `{}` when there is none.
    2. Unchanged: nothing to write.
    3. Written with the store's atomic `add` when it was not there, its `replace` otherwise
       — `None`, a delete, when nothing is left; another writer in between → back to 1.
    Final: the changed document. A store that cannot compare before it writes has it written
    as `set` does — best effort.
    """
    while True:
        data = store.get(key)
        held = {} if data is None else json.loads(data)
        changed = changing(dict(held))
        encoded = json.dumps(changed, separators=(",", ":")).encode() if changed else None
        if encoded == data or (encoded is None and data is None):
            return changed
        if data is None:
            written = store.add(key, encoded or b"", ttl)
        else:
            try:
                written = store.replace(key, data, encoded, ttl)
            except ProgrammingError:
                if encoded is None:
                    store.delete(key)
                else:
                    store.set(key, encoded, ttl)
                return changed
        if written:
            return changed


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
        self.owner: str = Owner.of(context, by)
        self.owner_values: dict[str, Any] = {
            str(key): context.get(key) for key in by if context.get(key) is not None
        }
        """What the context says of each key of the owner — how a sweep opens a context the
        bus accepted. A key the context did not say stays absent: the owner is the same."""
        named = quote(name, safe="")
        self.owners_key: str = f"{ContextKey.INTERACTION_OWNERS}:{named}"
        self.folder: str = f"{ContextKey.INTERACTION_CONTEXT}:{self.owner}:{named}"
        self.presence_folder: str = f"{ContextKey.INTERACTION_PRESENCE}:{self.owner}:{named}"
        self.index_key: str = f"{ContextKey.INTERACTION_INDEX}:{self.owner}:{named}"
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
        """The entry of one interaction."""
        return f"{self.folder}:{quote(interaction_id, safe='')}"

    def read(self, interaction_id: str) -> StoredInteraction | None:
        """The stored interaction, or none."""
        entry = self.store.get_entry(self.key(interaction_id))
        return None if entry is None else _interaction_in(entry)

    def _shard(self, owner: str) -> str:
        """The document of the owners index `owner` is kept in."""
        digest = int(hashlib.sha256(owner.encode()).hexdigest()[:8], 16)
        return f"{self.owners_key}:shard:{digest % OWNER_SHARDS}"

    def _index_shard(self, interaction_id: str) -> str:
        """The document of this owner's index `interaction_id` is kept in — an owner with
        thousands open rewrites a sixteenth of them at a time."""
        digest = int(hashlib.sha256(interaction_id.encode()).hexdigest()[:8], 16)
        return f"{self.index_key}:{digest % INDEX_SHARDS}"

    def _owners_of_id(self, interaction_id: str) -> str:
        """The document of every owner that opened `interaction_id`."""
        return f"{self.owners_key}:{quote(interaction_id, safe='')}"

    def _due_at(self, interaction_id: str, due: datetime | None) -> None:
        """`interaction_id` in this owner's index, due at `due` — written only when it moved.
        What the store holds once a save went through: never before it."""
        moment = "" if due is None else due.isoformat()

        def exact(index: dict[str, Any]) -> dict[str, Any]:
            held = index.get(interaction_id)
            if isinstance(held, dict) and held.get("due") == moment:
                return index
            return {
                **index,
                interaction_id: {"due": moment, "at": datetime.now(UTC).isoformat()},
            }

        _merged(self.store.key_value_store(), self._index_shard(interaction_id), exact)

    def _due_no_later_than(self, interaction_id: str, due: datetime | None) -> None:
        """`interaction_id` due no later than `due` in this owner's index — before a save that
        may lose: an earlier moment is written at once, a later one, or none, waits for the save
        to go through (`_due_at`). A sweep that comes early reads the entry and finds nothing to
        do; one that came late would miss what is due."""
        if due is None:
            return

        def earlier(index: dict[str, Any]) -> dict[str, Any]:
            held = index.get(interaction_id)
            moment = held.get("due", "") if isinstance(held, dict) else ""
            if moment and datetime.fromisoformat(moment) <= due:
                return index
            return {
                **index,
                interaction_id: {"due": due.isoformat(), "at": datetime.now(UTC).isoformat()},
            }

        _merged(self.store.key_value_store(), self._index_shard(interaction_id), earlier)

    def _opened(self, interaction_id: str, due: datetime | None) -> None:
        """`interaction_id` opened by this owner: in its index, the owner in the owners index
        and among the owners of the id. Before the interaction is stored, so none is ever
        stored that no sweep finds."""
        store = self.store.key_value_store()
        self._due_at(interaction_id, due)
        _merged(
            store,
            self._shard(self.owner),
            lambda shard: {**shard, self.owner: self.owner_values},
        )
        _merged(
            store,
            self._owners_of_id(interaction_id),
            lambda owners: {**owners, self.owner: self.owner_values},
        )

    def _index(self) -> dict[str, dict[str, str]]:
        """This owner's open interactions, each with the moment it is due and when it was last
        indexed — its shards read at once; empty when none."""
        shards = self.store.key_value_store().get_many(
            [f"{self.index_key}:{one}" for one in range(INDEX_SHARDS)]
        )
        return {
            interaction_id: indexed
            for shard in shards
            if shard is not None
            for interaction_id, indexed in json.loads(shard).items()
        }

    def _forgotten(self, interaction_id: str) -> None:
        """`interaction_id` out of this owner's index and its owners; the owner out of the
        owners index once it holds none — and back in it when another interaction of the owner
        was opened meanwhile, so an owner holding one is never left out of a sweep."""
        store = self.store.key_value_store()
        _merged(
            store,
            self._index_shard(interaction_id),
            lambda index: {key: due for key, due in index.items() if key != interaction_id},
        )
        if not self._index():
            _merged(
                store,
                self._shard(self.owner),
                lambda shard: {
                    key: values for key, values in shard.items() if key != self.owner
                },
            )
            if self._index():
                _merged(
                    store,
                    self._shard(self.owner),
                    lambda shard: {**shard, self.owner: self.owner_values},
                )
        _merged(
            store,
            self._owners_of_id(interaction_id),
            lambda owners: {
                key: values for key, values in owners.items() if key != self.owner
            },
        )

    def owner_of(self, interaction_id: str) -> dict[str, Any] | None:
        """What the context said of the owner keys when `interaction_id` was opened — none for an
        id never opened. Opened by several owners (a named id two tenants share), the owner the
        context in play names; refused when it names none of them.

            owner_of("T-9")             ->  {"tenant_id": "acme", "user_id": "ana"}
            owner_of("dues-2026-12")    ->  acme's, inside acme's context; refused outside any
        """
        data = self.store.key_value_store().get(self._owners_of_id(interaction_id))
        owners: dict[str, dict[str, Any]] = {} if data is None else json.loads(data)
        if not owners:
            return None
        if len(owners) == 1:
            return next(iter(owners.values()))
        if self.owner in owners:
            return owners[self.owner]
        raise ProgrammingError(
            f"{self.name} {interaction_id} is open for {len(owners)} owners: signal it inside "
            "the context of the one it is for — with bounded_context.context({...}): ..."
        )

    def save(
        self,
        interaction_id: str,
        stored: StoredInteraction,
        expected: int,
    ) -> int:
        """Store the interaction over `expected` — `0` creates it — and answer the new version. A
        version that moved raises `EntryConflict`. A new one is indexed first, so none is stored
        that no sweep finds; the moment it is due is written no later before the save and exact
        after it, so a save that loses never leaves a sweep late.
        """
        if expected == 0:
            self._opened(interaction_id, stored.next_due())
        else:
            self._due_no_later_than(interaction_id, stored.next_due())
        entry = self.store.save_entry(
            self.key(interaction_id),
            stored.model_dump(mode="json", exclude={"version", "saved_at"}),
            expected,
        )
        self._due_at(interaction_id, stored.next_due())
        self.notify(interaction_id, str(entry.version))
        return entry.version

    def delete(self, interaction_id: str) -> None:
        """The entry is gone, forgotten by the indexes, and told so. A second delete is not an
        error."""
        self.store.delete_entry(self.key(interaction_id))
        self._forgotten(interaction_id)
        self.notify(interaction_id, "")

    def _read_indexed(
        self,
        indexed: Sequence[tuple[str, dict[str, str]]],
        read: Mapping[str, StoredInteraction],
    ) -> list[tuple[str, StoredInteraction]]:
        """Each indexed interaction, read by itself unless it is among the ones already `read`; one
        the store no longer holds — its entry outlived — forgotten, unless it was indexed within
        `PENDING`: a start that indexed it and has not stored it yet."""
        found: list[tuple[str, StoredInteraction]] = []
        now = datetime.now(UTC)
        for interaction_id, held in indexed:
            stored = read.get(self.key(interaction_id)) or self.read(interaction_id)
            if stored is None:
                at = held.get("at", "") if isinstance(held, dict) else ""
                if not at or now - datetime.fromisoformat(at) > PENDING:
                    self._forgotten(interaction_id)
                continue
            found.append((interaction_id, stored))
        return found

    def stored(self) -> list[tuple[str, StoredInteraction]]:
        """Every open interaction of this owner, with its id, the most recently written first: the
        ones its folder names read together, one it does not — past the thousand it can name — by
        itself."""
        read = {
            entry.key: _interaction_in(entry)
            for entry in self.store.read_entries(self.folder)
        }
        found = self._read_indexed(list(self._index().items()), read)
        oldest = datetime.min.replace(tzinfo=UTC)
        return sorted(found, key=lambda pair: pair[1].saved_at or oldest, reverse=True)

    def due_by(self, now: datetime) -> list[tuple[str, StoredInteraction]]:
        """This owner's interactions with something due by `now` — a timer, a deadline —, the
        earliest first. One the index says is due later is never read."""
        due = sorted(
            (held["due"], interaction_id, held)
            for interaction_id, held in self._index().items()
            if isinstance(held, dict)
            and held.get("due")
            and datetime.fromisoformat(held["due"]) <= now
        )
        return self._read_indexed(
            [(interaction_id, held) for _, interaction_id, held in due], {}
        )

    def owners(self) -> list[dict[str, Any]]:
        """What the context said of the owner keys, for every owner that holds an interaction
        of this class — the shards read at once."""
        shards = self.store.key_value_store().get_many(
            [f"{self.owners_key}:shard:{one}" for one in range(OWNER_SHARDS)]
        )
        return [
            values
            for shard in shards
            if shard is not None
            for values in json.loads(shard).values()
        ]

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
