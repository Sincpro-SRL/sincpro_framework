"""Where a node of the context sits, what kind of entrance opened a flow, and who set a value."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ContextLevel(StrEnum):
    """A node's place in the tree — the layers of the architecture, outermost first."""

    GLOBAL = "global"
    """Above every process: what every service that set the same process store shares — it
    exists only once the process set one (`store_context_in(store)`)."""
    ROOT = "root"
    """The process: its defaults, its flags, what any execution of it may read."""
    BUS = "bus"
    """What a bounded context publishes for every execution of its own (`global_scope=True`) —
    shared by its pods through its own store (`billing.store_context_in(store)`)."""
    ENTRYPOINT = "entrypoint"
    """What the entrance knew: who, for which tenant, in which language, from which flow."""
    APPLICATION = "application"
    """One execution of an ApplicationService."""
    FEATURE = "feature"
    """One execution of a Feature."""
    HOOK = "hook"
    """One run of a repository's hook."""
    SCOPE = "scope"
    """A block that changed something for what it calls."""


SCOPES = frozenset({ContextLevel.ENTRYPOINT, ContextLevel.SCOPE})
"""The nodes a write to the context as a mapping lands on — the scope of a call."""

OWNED_LEVELS = frozenset({ContextLevel.GLOBAL, ContextLevel.ROOT, ContextLevel.BUS})
"""The levels that belong to someone — the organization, the service, a bounded context: each
is read where it lives, on its owner's store, and never crosses a process. What crosses is the
flow, from the entrypoint down (`ContextNode.flow`)."""


class EntrypointKind(StrEnum):
    """Which entrance opened a flow."""

    DIRECT = "direct"
    """`billing(dto)` called by code: a script, a test, a caller with no transport."""
    REST = "rest"
    RPC = "rpc"
    GRPC = "grpc"
    MCP = "mcp"
    QUEUE = "queue"
    CRON = "cron"
    REMOTE = "remote"
    """Another service running the same code (`remote_execution`)."""


@dataclass(frozen=True)
class Origin:
    """The node a value came from."""

    level: ContextLevel
    label: str
    """The bus, the use case or the hook — what the node is named after."""
    execution_id: str | None
    """The execution it belongs to; `None` above every execution."""


CALLER_ENTRYPOINTS = frozenset(EntrypointKind) - {EntrypointKind.DIRECT, EntrypointKind.CRON}
"""The entrances whose flow opens with what a caller sent — `baggage`, `sincpro-context`, a
message's envelope —, not with what the code said."""


def said_by_caller(context: Any, key: Any) -> bool:
    """Whether the value of `key` is the caller's own — set by the entrypoint a wire opened, not
    by code, a provider or a scope.

    Context: what a caller writes is judged; what the code writes is the code's decision."""
    origin = context.origin(key)
    return (
        origin is not None
        and origin.level == ContextLevel.ENTRYPOINT
        and context.kind in CALLER_ENTRYPOINTS
    )
