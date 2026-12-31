"""The context saved in a store — the same tree, each level saved where the one who owns it said:
the process in the process's store, a bounded context in its own.

    store_context_in(KeyValueContexts(RedisKeyValue(redis)))              the process
    billing.store_context_in(KeyValueContexts(RedisKeyValue(billing_redis)))   a bounded context

    global          "global"                    the process's store: every service that set it
     └ process      "process:<service>"         the process's store: this service's replicas
        └ bus       "bus:<name>"                the bounded context's store: its N pods
           └ entrypoint → application → feature → hook → scope
                    "node:<id>" + "node:<id>:meta"     the bounded context's store: the nodes of
                                                       an execution that hands its context on

A bounded context may grow into a service of its own: its level and its executions never live in
another context's store, nor in the process's — a Redis of its own is one line in its own wiring.

**The flow travels, and its id.** Handing the context on — the remote bus, a message (`inject`) —
carries the flow (`ContextNode.flow`) and `sincpro.context_node`, the node in play. A receiving bus
that set the same store opens its entrance under the sender's nodes, read back from the store:
what the sender's ApplicationService wrote is what the receiver's Feature reads, and a value written
after the hand-off is read fresh; on a store of its own it reads the flow as it was handed on. The
sender's nodes are read here, never written; the sender's process, global and bounded context's
level never reach the receiver.

**A node is saved when its context is handed on**, never before: until then no other process can
name it, so an execution that hands nothing on — most of them — never asks the store. The first
hand-off saves the chain (`saved_chain`), and from there each node is written through.

**Reads stay local.** The sender's nodes, the bounded context's level, the process and the global
are refreshed by their version at most once per `every`.

**A store that does not answer fails no call** (`outage`): a node whose place cannot be saved
stays in this process — nothing points at it, so a context handed on from it carries the nearest
saved node, and its values in the headers; a write through that is not answered stays local; a
sender's chain that cannot be read leaves the entrance with what the headers carried.

Only the standard library and the domain: the buses import this, nothing here imports a bus.
"""

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sincpro_framework.context.domain.execution import CHAIN_KEYS
from sincpro_framework.context.domain.level import ContextLevel
from sincpro_framework.context.domain.node import ContextNode, ContextSharing, Values
from sincpro_framework.context.domain.store import ContextStore
from sincpro_framework.context.infrastructure.outage import UNREACHED, outage_of
from sincpro_framework.context.infrastructure.shared import SharedValues

GLOBAL_KEY = "global"
PROCESS_EVERY = timedelta(seconds=1)
"""How often a replica reads again what another wrote on the process and the global levels."""
CHAIN_LIMIT = 64
"""Nodes read back from a sender's chain at most — a guard against a cycle in what was saved."""


def node_key(node_id: str) -> str:
    """Where a node's values are saved: `node_key("01J…")  ->  "node:01J…"` — its place in the
    chain beside them, under `"node:01J…:meta"`."""
    return f"node:{node_id}"


class WrittenThrough(Values):
    """A node of this execution: read and written in this process, and in the store too from the
    moment its context is handed on."""

    __slots__ = ("node_id", "_store", "_ttl", "_handed_on", "_saving")

    def __init__(
        self,
        store: ContextStore,
        node_id: str,
        ttl: timedelta,
        values: Mapping[Any, Any] | None = None,
    ) -> None:
        """Hold `values` in this process, for `store` to have them under `node_id` once handed on
        (`hand_on`). Only the keys that are text are saved (`named`); one under a type stays
        here."""
        super().__init__(values)
        self.node_id: str = node_id
        self._store = store
        self._ttl = ttl
        self._handed_on = False
        self._saving = threading.Lock()

    def _saved(self) -> None:
        """Save what this node says now under its key — the whole mapping, its TTL renewed —,
        once handed on. A store that does not answer leaves it here: the next write saves the
        whole mapping again.

        Context: one save at a time, each reading what the node says when its turn comes — two
        threads writing at once never leave the older mapping in the store."""
        if not self._handed_on:
            return
        with self._saving:
            outage_of(self._store).attempt(
                lambda: self._store.save(node_key(self.node_id), self.named(), self._ttl),
                "save a node of an execution",
            )

    def hand_on(self, place: Mapping[str, str]) -> bool:
        """Saved now — where it stands in the chain, then what it says — and on each write from
        now on. Whether the store has it.

            values = WrittenThrough(store, "01J9", timedelta(hours=1), {"tenant_id": "acme"})
            values.hand_on({"parent": "01J8", "level": "feature", "label": "IssueInvoice"})
                ->  True: "node:01J9:meta" = that place, "node:01J9" = {"tenant_id": "acme"}
            values.set("step", 1)
                ->  "node:01J9" = {"tenant_id": "acme", "step": 1}

        A store that does not take its place leaves the node in this process only (`False`).
        Context: marked before it is read, so what another thread writes meanwhile is saved by
        one of the two."""
        placed = outage_of(self._store).attempt(
            lambda: self._store.save(f"{node_key(self.node_id)}:meta", place, self._ttl),
            "save a node of an execution",
        )
        if placed is UNREACHED:
            return False
        self._handed_on = True
        if self.current:
            self._saved()
        return True

    def set(self, key: Any, value: Any) -> None:
        """Written locally, then saved in the store — a key under a type stays here, so writing
        one saves nothing."""
        super().set(key, value)
        if isinstance(key, str):
            self._saved()

    def update(self, values: Mapping[Any, Any]) -> None:
        """Written locally, then saved in the store when a key of text is among them."""
        super().update(values)
        if any(isinstance(key, str) for key in values):
            self._saved()

    def unset(self, key: Any) -> None:
        """Taken away locally, then saved in the store — a key under a type was never there."""
        super().unset(key)
        if isinstance(key, str):
            self._saved()

    def replace(self, values: Mapping[Any, Any]) -> None:
        """Replaced locally, then saved in the store."""
        super().replace(values)
        self._saved()


class ReadBack(SharedValues):
    """A node of another execution — the sender's — read from the store, never written here."""

    def _refused(self) -> None:
        """Every write here is a mistake: `TypeError`, saying where to write instead."""
        raise TypeError(
            "this node belongs to the execution that handed the context on: it is read here, "
            "never written — write your own, self.context[...] or use_context().set(...)"
        )

    def set(self, key: Any, value: Any) -> None:
        """Refused: the sender's node is read here, never written."""
        self._refused()

    def update(self, values: Mapping[Any, Any]) -> None:
        """Refused: the sender's node is read here, never written."""
        self._refused()

    def unset(self, key: Any) -> None:
        """Refused: the sender's node is read here, never written."""
        self._refused()

    def replace(self, values: Mapping[Any, Any]) -> None:
        """Refused: the sender's node is read here, never written."""
        self._refused()


@dataclass(frozen=True)
class SharedContext:
    """How a bus shares its context: the store, how long a node lives, how often what others
    wrote is read again."""

    store: ContextStore
    ttl: timedelta
    every: timedelta

    def share(self, node: ContextNode, node_id: str) -> ContextNode:
        """`node`, saved in the store under `node_id` once its context is handed on — the same
        node object, its values a `WrittenThrough`. Nothing is written yet."""
        node.values = WrittenThrough(self.store, node_id, self.ttl, node.values.current)
        return node

    def chain_from(self, node_id: str, top: ContextNode) -> ContextNode:
        """The nodes the store holds from `node_id` up — read back, never written — hung under
        `top`; `top` itself when the store holds none of them.

        1. Each node's meta, up its `parent`, until none is saved or the chain repeats.
        2. Final: the nodes rebuilt outermost first, each one's values read back from the store.

            sharing.chain_from("01J9", root)     # saved: 01J9 → 01J8 (its parent) → none
                ->  feature "01J9"  under  application "01J8"  under  root, both `ReadBack`
            sharing.chain_from("gone", root)     ->  root

        At most `CHAIN_LIMIT` (64) nodes are read; a level the meta lacks is `ContextLevel.SCOPE`.
        A store that does not answer ends the chain where it stopped: the entrance reads the rest
        from what the headers carried.
        """
        found: list[tuple[str, Mapping[str, Any]]] = []
        seen: set[str] = set()
        following = node_id
        outage = outage_of(self.store)
        while following and following not in seen and len(found) < CHAIN_LIMIT:
            key = f"{node_key(following)}:meta"
            meta = outage.attempt(lambda: self.store.load(key), "read a sender's chain")
            if meta is UNREACHED or meta is None:
                break
            found.append((following, meta))
            seen.add(following)
            following = str(meta.get("parent") or "")
        node = top
        for one, meta in reversed(found):
            node = ContextNode(
                ContextLevel(meta.get("level", ContextLevel.SCOPE.value)),
                node,
                ReadBack(self.store, node_key(one), self.every),
                label=str(meta.get("label", "")),
            )
            node.key = one
        return node

    def entrance(
        self, values: Mapping[Any, Any], handed: str | None, top: ContextNode
    ) -> tuple[ContextNode, dict[Any, Any]]:
        """Where an entrance of a bus that shares opens: under the sender's chain when a node was
        handed on — and what of `values` it still says itself: the store is the source of what
        the sender's chain says, the identity always travels with the call.

        1. Nothing handed on: the entrance opens under `top`, saying all of `values`.
        2. The sender's chain is read back from the store and hung under `top`.
        3. Every key a node of that chain says is the store's to answer — read fresh from
           there.
        Final: the chain's innermost node, and of `values` only the identity (`CHAIN_KEYS`)
        and the keys the chain does not say.

            entrance({"tenant_id": "acme", "correlation_id": "c1"}, "01J…", root)
            ->  (sender's feature node, {"correlation_id": "c1"})    the chain says tenant_id
        """
        if not handed:
            return top, dict(values)
        parent = self.chain_from(handed, top)
        said: set[Any] = set()
        for node in parent.chain():
            if node is top:
                break
            said.update(node.values.current)
        own = {
            key: value
            for key, value in values.items()
            if key in CHAIN_KEYS or key not in said
        }
        return parent, own


def sharing_of(node: ContextNode | None) -> ContextSharing | None:
    """How the nearest bus above `node` shares its context — `None` when it does not.

        sharing_of(feature_node_of_billing)   ->  SharedContext(store=KeyValueContexts(...),
                                                    ttl=..., every=...)
        sharing_of(root)                      ->  None      # no bus above the process
        sharing_of(None)                      ->  None

    Read off each node's bus up the chain — its `shared_context`, the first one set."""
    if node is None:
        return None
    for one in node.chain():
        if one.owner is not None and one.owner.shared_context is not None:
            return one.owner.shared_context
    return None


def saved_chain(node: ContextNode) -> str | None:
    """The chain of `node` saved, each node in the store of the bus that shares it — answering
    the id a receiver reads it from: the nearest one saved.

        saved_chain(feature_node)   ->  "01J9"   its entrance and itself saved now
        saved_chain(feature_node)   ->  "01J9"   the second time: nothing left to save
        saved_chain(feature_node)   ->  None     no bus above it shares, or its store is down

    1. From the outermost in, so each says which saved node stands above it.
    2. Its `key` is set last, once the store has it: nothing hands on an id the store lacks.
    Final: the last one saved. Two threads handing it on at once write the same twice."""
    nearest: str | None = None
    for one in reversed(list(node.chain())):
        values = one.values
        if one.key is None and isinstance(values, WrittenThrough):
            place = {"parent": nearest or "", "level": one.level.value, "label": one.label}
            if values.hand_on(place):
                one.key = values.node_id
        nearest = one.key or nearest
    return nearest


def joined(root: ContextNode, store: ContextStore, every: timedelta, service: str) -> None:
    """The process `root` joins the process's store (`store_context_in`): its own values saved
    for this service's replicas, the global node above it shared by every service that set the
    store. What is joined already stays as it is.

        joined(ROOT, contexts, timedelta(seconds=1), "sincpro-odoo")
            ->  ROOT reads and writes "process:sincpro-odoo", its parent the global "global"

    Context: a process has one process level and one global, so they live on the process's
    store — never on a bounded context's, which holds that context's own level and its
    executions (`billing.store_context_in`). One set by hand (`root.share`) is left in place.
    """
    if not isinstance(root.values, SharedValues):
        root.values = SharedValues(
            store, f"process:{service}", every, seed=root.values.current
        )
    if root.parent is None:
        root.parent = ContextNode(
            ContextLevel.GLOBAL,
            None,
            SharedValues(store, GLOBAL_KEY, every),
            label="global",
        )
