"""The interactions of one owner, in the context store — where a draft and a pipeline run go.

    SINCPRO_INTERACTION_CONTEXT  : <owner> : sales.BuyTicket : <id>    the state, versioned
    SINCPRO_INTERACTION_PRESENCE : <owner> : sales.BuyTicket : <id>    who is here, merged
    SINCPRO_INTERACTION_OWNERS   : sales.BuyTicket                     every owner that started one

The owner is `Owner.of` over the keys the class names: empty is everybody's. Presence is a
document apart, merged by each heartbeat, so a client saying it is here never moves the version
another client is writing over. The owners document is merged too, the first time an owner
starts one: a sweep walks it to give back what every owner holds, without a user in play.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, unquote

from sincpro_framework.context import (
    ContextKey,
    ContextStore,
    Entry,
    Owner,
    use_context,
)
from sincpro_framework.interactions.domain.calls import ClientPresent


@dataclass(frozen=True)
class StoredInteraction:
    """One interaction as the store holds it: the state as JSON, its version, when it expires,
    and whether `release` already ran."""

    state: dict[str, Any]
    version: int
    expires_at: datetime | None
    released: bool

    def expired(self, now: datetime) -> bool:
        """Whether its deadline has passed. One without a deadline never expires."""
        return self.expires_at is not None and self.expires_at <= now


def _stored(entry: Entry) -> StoredInteraction:
    """An entry read back. A deadline without a zone is UTC: the base writes them all in UTC."""
    deadline = entry.values.get("expires_at")
    expires_at = datetime.fromisoformat(deadline) if deadline else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return StoredInteraction(
        entry.values["state"], entry.version, expires_at, bool(entry.values.get("released"))
    )


class InteractionEntries:
    """The interactions of one class for one owner, read from the context that opened them."""

    def __init__(
        self, store: ContextStore, context: Mapping[Any, Any], by: Sequence[str], name: str
    ) -> None:
        """The interactions `name` (`sales.BuyTicket`) in `store`, of the owner `context`
        names by the keys `by`."""
        self.store = store
        self.context = context
        self.name = name
        self.owner = Owner.of(context, by)
        self.owner_values = {str(key): context.get(key) for key in by}
        """What the context says of each key of the owner — how a sweep opens its context."""
        self.owners_key = f"{ContextKey.INTERACTION_OWNERS}:{quote(name, safe='')}"
        self.folder = f"{ContextKey.INTERACTION_CONTEXT}:{self.owner}:{quote(name, safe='')}"
        self.presence_folder = (
            f"{ContextKey.INTERACTION_PRESENCE}:{self.owner}:{quote(name, safe='')}"
        )

    def key(self, interaction_id: str) -> str:
        """The entry of one interaction. Its id is the last segment, so a listing finds it."""
        return f"{self.folder}:{quote(interaction_id, safe='')}"

    def read(self, interaction_id: str) -> StoredInteraction | None:
        """The stored interaction, or none."""
        entry = self.store.get_entry(self.key(interaction_id))
        return None if entry is None else _stored(entry)

    def save(
        self,
        interaction_id: str,
        state: dict[str, Any],
        expires_at: datetime | None,
        released: bool,
        expected: int,
    ) -> int:
        """Store the state over `expected` — `0` creates it — and answer the new version. A
        version that moved raises `EntryConflict`."""
        entry = self.store.save_entry(
            self.key(interaction_id),
            {
                "state": state,
                "expires_at": None if expires_at is None else expires_at.isoformat(),
                "released": released,
            },
            expected,
        )
        if expected == 0:
            self.store.change(
                self.owners_key,
                lambda held: {
                    "owners": {**(held.get("owners") or {}), self.owner: self.owner_values}
                },
            )
        return entry.version

    def delete(self, interaction_id: str) -> None:
        """The entry is gone. A second delete is not an error."""
        self.store.delete_entry(self.key(interaction_id))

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
        held = self.store.load(self.owners_key) or {}
        return list((held.get("owners") or {}).values())

    def heartbeat(self, interaction_id: str, present: ClientPresent, ttl: timedelta) -> None:
        """Merge one client into who is here, and drop every client quiet for longer than
        `ttl`. The interaction's entry is not touched."""

        def merging(held: dict[str, Any]) -> dict[str, Any]:
            clients = {
                **(held.get("clients") or {}),
                present.client_id: present.model_dump(mode="json"),
            }
            return {
                "clients": {
                    client_id: values
                    for client_id, values in clients.items()
                    if present.at - datetime.fromisoformat(values["at"]) <= ttl
                }
            }

        self.store.change(f"{self.presence_folder}:{quote(interaction_id, safe='')}", merging)

    def present(
        self, interaction_id: str, now: datetime, ttl: timedelta
    ) -> list[ClientPresent]:
        """The clients that beat within `ttl` of `now`, the longest here first."""
        held = (
            self.store.load(f"{self.presence_folder}:{quote(interaction_id, safe='')}") or {}
        )
        clients = [
            ClientPresent.model_validate(values)
            for values in (held.get("clients") or {}).values()
        ]
        return sorted(
            (client for client in clients if now - client.at <= ttl),
            key=lambda client: client.at,
        )

    @classmethod
    def of(cls, by: Sequence[str], name: str) -> "InteractionEntries":
        """The interactions `name` of whoever is in play, over the keys `by`, in the store the
        context uses."""
        context = use_context()
        return cls(context.store_in_use(), context, by, name)
