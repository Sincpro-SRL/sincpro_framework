"""What a wire reads once the gateway resolved its surface: the mode, a context's group, one
operation's facts, the resolved binding — and the `Wire` port a project's own transport
implements to get decorators, groups, precedence and validation for free.

Context: all of it is data of the application layer — the bus, the Command, the handler, their
schemas — so a wire translates it into its own concepts without the core knowing any of them.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any, ClassVar, Protocol, runtime_checkable

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.entrypoints.domain.bindings import Binding
from sincpro_framework.entrypoints.domain.layers import CallFn, Layer, RunFn
from sincpro_framework.introspection.entity_tags import only_reads
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class Exposure(StrEnum):
    """`DECLARED` publishes only the use cases with a binding for the gateway's wire — nothing
    is public by forgetting; `CATALOG` publishes every use case of every bus, and logs each one
    it publishes, so an automatic surface is never a surprise. `@internal` is on neither."""

    DECLARED = "declared"
    CATALOG = "catalog"


class Profile(StrEnum):
    """How `RestGateway` derives its routes: `RESOURCE`, the default, publishes only what
    a use case declares (`@rest...`, `Exposure.DECLARED`); `RPC` publishes every use case
    (`Exposure.CATALOG`) at `POST /{group}/{kebab(Dto)}` — RPC over HTTP, never REST."""

    RESOURCE = "resource"
    RPC = "rpc"


class Group(ImmutableDataTransferObject, extra="forbid"):
    """The conventions of one bounded context on a wire — `None` leaves the wire's default:
    REST a prefix, tags and a version segment; JSON-RPC a namespace; gRPC a package."""

    alias: str
    prefix: str | None = None
    tags: tuple[str, ...] = ()
    version: str | None = None
    namespace: str | None = None
    package: str | None = None


class Operation(ImmutableDataTransferObject):
    """One published use case, as facts a wire derives from: which context, which Command and
    handler, its kind and schemas, who may call it, and the bound `run` and `call` every wire
    goes through — the bus, never `execute`, so no guard or stage is skipped."""

    alias: str
    bounded_context: BoundedContext
    command: type
    handler: type
    layer: Layer
    description: str
    response: Any = None
    """What `execute` declares it answers — `None` when it answers nothing or declares
    nothing."""
    json_schema: dict[str, Any]
    response_json_schema: dict[str, Any] | None
    is_read_only: bool
    """A `ReadOnly` DTO (a `Query` is one) — what REST derives a `GET` for by default; whether
    it only reads is `reads`."""
    idempotent: bool
    """`@idempotency.once` declared: a retry is safe."""
    access: str
    """What it declared — `authenticated`, the requirements — or `open`: it declared nothing,
    or its bus has no `AccessControl`; anyone may call it."""
    tenancy: str | None = None
    """What tenancy does with it, in `tenancy.describe()`'s words — `isolated`, `across tenants:
    …`, `undeclared: isolated by the bus` —; `None` when its bus has no `Tenancy`."""
    run: RunFn
    call: CallFn
    """`run` inside the context, the trace and the identity a wire carried — what a wire calls."""
    entities: tuple[type, ...] = ()
    """The entities it concerns (`entity_tags`) — a wire adds their names to its tags."""

    @property
    def reads(self) -> bool:
        """Whether it writes nothing (`only_reads`): a `Query`, or a framework read of an entity
        — `Get`, `GetMany`, `LiteralSearch`, `PreviewEntity`. Every wire publishes it as a read
        — MCP read-only, JSON-RPC idempotent, the manifest's `query`, no `Idempotency-Key` —;
        how REST serves it by default is `is_read_only`'s: a framework read that is no
        `ReadOnly` keeps its `POST` unless a resource names its route."""
        return only_reads(self.command)


@dataclass(frozen=True)
class Resolved[B: Binding]:
    """One operation with its binding resolved by precedence — what a wire builds from.

    Context: a dataclass — it holds the running operation, is built in one place and never
    leaves the process: what an inventory reads is `ManifestEntry`."""

    operation: Operation
    group: Group
    binding: B


@runtime_checkable
class PublishesBoundedContexts(Protocol):
    """What a gateway says of itself to whoever maps an application: the buses it was given, and how a
    client reaches each use case it publishes."""

    def bounded_contexts(self) -> list[BoundedContext]:
        """Every bus it publishes, once each."""
        ...

    def addresses(self) -> dict[str, dict[str, Any]]:
        """How its wire reaches each use case, by the identity of the Command."""
        ...


class ManifestEntry(ImmutableDataTransferObject):
    """One operation of a surface, as an inventory reads it — JSON-safe, so a project snapshots
    `gateway.manifest()` in a test and every change to its public surface shows in the diff.
    """

    wire: str
    bounded_context: str
    """The name of its bounded context — what the identity of its Command starts with."""
    alias: str
    """The name the gateway publishes that bounded context under."""
    command: str
    """The Command, by its identity (`registered_name`) — `billing.CommandIssueInvoice`."""
    name: str
    """What the wire calls it — the wire's own name, or the Command's when the wire says none."""
    kind: str
    """`feature` or `app_service`, then `query` or `command`: `features.query`."""
    method: str | None
    """The binding's method when it has one — REST's verb, gRPC's method."""
    access: str
    """What it declared, or `open`."""
    tenancy: str | None = None
    """What tenancy does with it — `None` when its bus has no `Tenancy`."""
    deprecated: bool
    sunset: date | None
    replacement: str | None
    binding: dict[str, Any]
    """The resolved binding's own fields, JSON-safe."""


class Wire[B: Binding](ABC):
    """A transport the framework publishes on — a project implements one for its CLI, its
    webhook receiver, its queue consumer.

    Context: the gateway resolves the surface (internal, include/exclude, override/bind,
    decorator, group, derived — in that order) and validates what no wire can get wrong;
    the wire derives its defaults, adds its own clashes and builds what it serves."""

    binding: type[B]
    """Its binding DTO — its `wire` is the name the registry stores its bindings under."""

    carries_bytes: ClassVar[bool] = False
    """Whether its payload holds raw bytes (protobuf `bytes`, a binary body). `False`: a use case
    whose DTO has a `bytes` field is left off this wire, and a binding naming it is refused."""

    @abstractmethod
    def derive(self, operation: Operation, group: Group) -> B:
        """The binding this wire gives an operation by itself — its group's conventions and
        what the facts prove; a declared field overrides it, a declared collection adds."""

    def derive_declared(
        self, operation: Operation, group: Group, declared: Mapping[str, Any]
    ) -> B:
        """What this wire derives knowing what was declared — `derive` unless a declaration
        changes what is derived: a REST resource's base gives each operation its route under
        it. A declared field still overrides what this answers."""
        return self.derive(operation, group)

    def name_of(self, resolved: Resolved[B]) -> str:
        """What the wire calls the operation — its manifest name. The Command's by default."""
        return resolved.operation.command.__name__

    def reached_by(self, resolved: Resolved[B]) -> dict[str, Any]:
        """How a client reaches the operation over this wire — what a client contract lists
        under the wire's bindings. Its name by default; a wire says what its client needs:

            {"name": "CommandIssueInvoice"}                              a project's own wire
            {"method": "PUT", "path": "/v1/invoices/{id}", "path_fields": ["id"]}    REST
        """
        return {"name": self.name_of(resolved)}

    @abstractmethod
    def validate(self, surface: Sequence[Resolved[B]]) -> list[str]:
        """What this wire refuses in the surface — two operations answering one name."""

    @abstractmethod
    def build(self, surface: Sequence[Resolved[B]]) -> Any:
        """What it serves — routes, a server, a command table — returned, never started."""
