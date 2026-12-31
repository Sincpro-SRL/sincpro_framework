"""`BusContextMixin`: what a `BoundedContext` mixes in to hold the context — its published node,
its schema, its providers, the store it shares, and `billing.context(...)` with the
registrations that configure them."""

from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Unpack, cast

from pydantic import TypeAdapter

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.common.scoping import ScopedValue
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.context.domain.keys import CONTEXT_NODE
from sincpro_framework.context.domain.level import SCOPES, ContextLevel, EntrypointKind
from sincpro_framework.context.domain.node import ContextNode, Values
from sincpro_framework.context.domain.providers import (
    ContextProvider,
    ContextProviderFunction,
)
from sincpro_framework.context.domain.store import ContextStore, StoreSection, StoreSections
from sincpro_framework.context.entrypoint.bus import FrameworkContext
from sincpro_framework.context.entrypoint.facade import Context
from sincpro_framework.context.entrypoint.resolution import stores_by_section
from sincpro_framework.context.infrastructure.distributed import (
    PROCESS_EVERY,
    SharedContext,
    joined,
)
from sincpro_framework.context.infrastructure.shared import SharedValues
from sincpro_framework.context.infrastructure.tree import ROOT, current, entered
from sincpro_framework.data_layer.store import KeyValueStore, NoticeChannel

if TYPE_CHECKING:
    from sincpro_framework.bus import FrameworkBus


class BusContextMixin:
    """What a `BoundedContext` adds to hold the context: its published node, its schema, its
    providers."""

    bus: "FrameworkBus | None"
    hidden_in_logs: frozenset[str]
    """The context keys this bus hides from every signal — `BoundedContext(hide_in_logs=...)`."""
    _registrations: list[Callable[[Any], Any]]

    if TYPE_CHECKING:

        @property
        def name(self) -> str:
            """The bus's name — declared for the type checker; `BoundedContext` defines it."""
            ...

    def _init_context_storage(self) -> None:
        """The context state a bus starts with: nothing published, no schema, no providers, no
        shared store — called once when the `BoundedContext` is built."""
        self._published = Values()
        """What this bus publishes for every execution of its own — its `ContextLevel.BUS` node's values."""
        self._context_schema: TypeAdapter[Any] | None = None
        self._context_providers: list[ContextProvider] = []
        self.shared_context: SharedContext | None = None
        """The store this bus shares its context through — `billing.store_context_in(store)`."""

    def _entered_here(self) -> bool:
        """Whether the node in play stands in a scope of this bus already."""
        return any(node.owner is self and node.level in SCOPES for node in current().chain())

    def _bus_node(self, parent: ContextNode) -> ContextNode:
        """This bus's own node under `parent` — holding the bus's published values, shared, so
        a `global_scope=True` write reaches every execution of the bus live."""
        return ContextNode(ContextLevel.BUS, parent, self._published, self.name, owner=self)

    def _scope(
        self, values: Mapping[Any, Any], kind: EntrypointKind | None = None
    ) -> ScopedValue[ContextNode]:
        """A scope of this bus under the node in play — under its own node the first time.

        1. The bus's node above it, the first time a call reaches this bus.
        2. An entrance of a bus that shares its context opens under the chain the sender handed
           on (`sincpro.context_node`), read back from the store.
        3. Final: the node, shared through the store when this bus shares its context.
        """
        parent = current()
        if not self._entered_here():
            parent = self._bus_node(parent)
        level, kind = parent.child_level(kind)
        handed = None
        if CONTEXT_NODE in values:
            handed = values[CONTEXT_NODE]
            values = {key: value for key, value in values.items() if key != CONTEXT_NODE}
        sharing = self.shared_context
        if level is ContextLevel.ENTRYPOINT and sharing is not None:
            parent, values = sharing.entrance(values, handed, parent)
        node = ContextNode(level, parent, values, self.name, owner=self, kind=kind)
        if sharing is not None:
            sharing.share(node, new_entity_id())
        return entered(node)

    def _get_context(self) -> Context:
        """The context as this bus sees it from where it is read."""
        node = current()
        if not self._entered_here():
            node = self._bus_node(node)
        return Context(node, owner=self)

    def current_context(self) -> Context:
        """The context in play, as this bus sees it — the object `self.context` is in a handler,
        read-only, from anywhere:

            Database(url, actor=lambda: billing.current_context().get("user_id"))

        A callable stored once at wiring time answers for every later request: it is read when
        it is asked. Writing is `billing.context(...)`'s, `self.context`'s and `use_context()`'s.
        """
        context = self._get_context()
        return Context(context._node, self, writable=False)

    def _set_context(self, context: Mapping[Any, Any]) -> None:
        """`self.context = {...}`: the scope of the call says exactly `context`."""
        self._get_context().replace(context)

    def _coerced(self, values: Mapping[Any, Any]) -> dict[Any, Any]:
        """`values` with the keys the bus's schema names validated and typed; the rest as given."""
        if self._context_schema is None:
            return dict(values)
        named = {key: value for key, value in values.items() if isinstance(key, str)}
        typed = self._context_schema.validate_python(named)
        return {**values, **(typed if isinstance(typed, Mapping) else typed.__dict__)}

    def _bind_context_to_handlers(self, bus: "FrameworkBus") -> None:
        """Each handler of `bounded_context` — the generation being built — reads its context
        from this one."""
        for feature in bus.feature_bus.feature_registry.values():
            feature.bind_to_framework(self)
        for app_service in bus.app_service_bus.app_service_registry.values():
            app_service.bind_to_framework(self)

    def context(
        self,
        context_to_set: Mapping[Any, Any] | None = None,
        global_scope: bool = False,
        kind: EntrypointKind | None = None,
    ) -> FrameworkContext:
        """A scope of this bus for a `with` block: every execution inside reads its values,
        nothing outside does.

        Context: what a use case needs and is not part of its Command — who calls
        (`tenant_id`, `user_id`), a language, a correlation id, credentials of a tenant — is
        said once, around the calls, and read anywhere below with `self.context` or
        `use_context()`. Isolated per thread and task: two requests never see each other's.

            with billing.context({"tenant_id": "acme", "user_id": "ana"}):
                billing(CommandIssueInvoice(total=100))     # the Feature reads tenant_id

            with billing.context({"lang": "es"}, global_scope=True):
                ...                                         # every execution of billing reads it

            with billing.context({"tenant_id": "acme"}, kind=EntrypointKind.QUEUE):
                ...                                         # an entrance of its own says which

        - `global_scope=True` writes this bus's own node — every execution of this bus reads
          it, running ones included — and the block's end puts back what was there.
        - `kind` names the entrance that opened the flow (`REST`, `QUEUE`, `CRON`, …);
          `DIRECT` when unsaid. Only the first scope of a flow is an entrypoint; a scope
          inside another is its child.

        Final: the scope, a context manager that answers this bus.
        """
        return FrameworkContext(cast(Any, self), context_to_set, global_scope, kind)

    def context_provider(
        self, needs: Sequence[str] = (), gives: Sequence[str] = ()
    ) -> Callable[[ContextProviderFunction], ContextProviderFunction]:
        """Register the decorated function as what gives `gives` from `needs` — run when an
        execution of this bus opens, has every key it needs and lacks one it gives.

            @siat_soap_sdk.context_provider(needs=["nit_id"], gives=["TOKEN", "SIAT_ENV"])
            def siat_credentials(context): ...

        Its answer is written on that execution's node: what it runs finds it there.
        """

        def register(function: ContextProviderFunction) -> ContextProviderFunction:
            """Record the provider on this bus, and the same registration for every bus
            generation built from it; answer the function unchanged."""
            self._context_providers.append(
                ContextProvider(function, tuple(needs), tuple(gives))
            )
            self._registrations.append(
                lambda bounded_context: bounded_context.context_provider(needs, gives)(
                    function
                )
            )
            return function

        return register

    def context_schema(self, schema: type) -> None:
        """Validate and type what a scope of this bus is opened with against `schema` — the
        `TypedDict` or DTO a project declares its context with:

            siat_soap_sdk.context_schema(SIATContext)     SIAT_ENV=2 arrives a SIATEnvironment

        The keys the schema names are validated; any other key passes as it was given."""
        self._context_schema = TypeAdapter(schema)
        self._registrations.append(
            lambda bounded_context: bounded_context.context_schema(schema)
        )

    def store_context_in(
        self,
        store: KeyValueStore | ContextStore,
        ttl: timedelta = timedelta(hours=24),
        every: timedelta = timedelta(seconds=1),
        notice_channel: NoticeChannel | None = None,
        **sections: Unpack[StoreSections],
    ) -> None:
        """Share this bounded context's context through `store` — and save there what it saves
        beside it: drafts, pipeline runs, leases, `billing.cache`, `billing.idempotency`
        (`billing.store()`).

            billing.store_context_in(KeyValueContexts(RedisKeyValue(billing_redis)))
            billing.store_context_in(own_store, cache=MemcachedKeyValue(memcached))

        The API does not change: `self.context`, `use_context()`, `billing.context(...)` read and
        write as always. What lives in `store`:

        - this bounded context's own level (`ContextLevel.BUS`, under `bus:<name>`) — what
          `global_scope=True` and `use_context().bus.set(...)` write, read by every pod of it;
        - the nodes of an execution that hands its context on — to a context another service
          hosts, on a message —, for `ttl`: a bus of another service that set the same store
          reads the chain it was handed on. One that hands nothing on writes nothing.

        What others wrote is read again at most once per `every`. The process and the global
        levels are the process's (`store_context_in(...)`), never a bounded context's: a
        context with a Redis of its own keeps everything of its own there and nothing else.

        `sections` puts a section of this bounded context on a store of its own
        (`StoreSection`: `cache`, `drafts`, `interactions`, `notices`, …) — a `KeyValueStore` or
        a `ContextStore`; every section not named stays on `store`, never on the process's.

        `notice_channel` is the channel its change notices wake the waiting with
        (`RedisNoticeChannel`, `PostgresNoticeChannel`) — else the process's
        (`store_context_in(..., notice_channel=)`), else this process's memory.
        """
        if not isinstance(store, ContextStore):
            store = KeyValueContexts(store)
        if not (isinstance(self._published, SharedValues) and self._published.store is store):
            self._published = SharedValues(
                store, f"bus:{self.name}", every, seed=self._published.current
            )
        self._published.set(ContextStore, store)
        self._published.set(StoreSection, stores_by_section(sections))
        if notice_channel is not None:
            self._published.set(NoticeChannel, notice_channel)
        self.shared_context = SharedContext(store, ttl, every)
        self._registrations.append(
            lambda bounded_context: bounded_context.store_context_in(
                store, ttl, every, notice_channel, **sections
            )
        )

    def _process_joined(self, service: str) -> None:
        """The process level and the global shared through the process's store, once one is set
        (`store_context_in(...)`) — named after `service`, resolved by now: a generation is
        built at the first execution, after the project handed its release over. Every build
        asks; what is joined already stays."""
        store = ROOT.values.current.get(ContextStore)
        if isinstance(store, ContextStore):
            joined(ROOT, store, PROCESS_EVERY, service)
