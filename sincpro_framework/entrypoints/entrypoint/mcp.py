"""MCP entrypoint: the declared surface (`McpGateway`) and the catalog of one bus
(`Entrypoint`), both on FastMCP (`adapters.mcp.mcp`) — the tools' names and hints come
from the wire (`adapters.mcp.wire`), every call goes through the bus.

    McpGateway([billing, sales]).run()             # the @mcp()-declared tools, stdio
    McpGateway([billing]).run(transport="http")    # MCP Streamable HTTP at /mcp
    Entrypoint(billing).server()                   # the whole catalog, no declaration

Importing it needs no `[mcp]` extra: FastMCP is imported only when a server is built.
"""

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, ClassVar, Self

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.entrypoints.adapters.mcp import mcp
from sincpro_framework.entrypoints.adapters.mcp.wire import McpTool, McpWire
from sincpro_framework.entrypoints.domain.packed import PackedFeatureOrAppService
from sincpro_framework.entrypoints.domain.surface import Exposure
from sincpro_framework.entrypoints.entrypoint.gateway import (
    DEFAULT_LAYERS,
    BoundedContexts,
    Gateway,
)
from sincpro_framework.entrypoints.services.catalog import Catalog

if TYPE_CHECKING:
    from sincpro_framework.plugins.auth import AccessControl


class Entrypoint:
    """MCP facade over one bounded context: every JSON-safe use case a tool
    named by its DTO class, with no declaration needed. The declared surface, over one bus
    or several, is `McpGateway`."""

    def __init__(self, bounded_context: BoundedContext):
        """A catalog over the bus — every use case, until `include` / `exclude` narrow it."""
        self.catalog: Catalog = Catalog(bounded_context)

    @property
    def name(self) -> str:
        """The bus's name — the server's name when `server()` is given none."""
        return self.catalog.bounded_context.name

    def include(self, *dtos: type | str) -> Self:
        """Publish only these use cases — by Command class or its name.

        Entrypoint(billing).include(CommandIssueInvoice, "QueryInvoice").run()
        """
        self.catalog.include(*dtos)
        return self

    def exclude(self, *dtos: type | str) -> Self:
        """Leave these use cases out — by Command class or its name."""
        self.catalog.exclude(*dtos)
        return self

    def wrap(self, dto: type | str, wrapper: Callable[..., Any]) -> Self:
        """Decorate one use case's run — the tool calls `wrapper(run)` instead of `run`."""
        self.catalog.wrap(dto, wrapper)
        return self

    def tools(self) -> list[PackedFeatureOrAppService]:
        """Every use case the catalog publishes, binary ones included — `server()` registers
        only the JSON-safe ones of these."""
        return self.catalog.get_scalar_use_cases()

    def to_callables(self) -> dict[str, Callable[[dict[str, Any]], dict[str, Any]]]:
        """`{tool name: run}` — the catalog as plain dict-in/dict-out functions, for a host
        that is not FastMCP or for a test.

            Entrypoint(billing).to_callables()["CommandIssueInvoice"]({"amount": 10})
            ->  {"invoice_id": "F-1", ...}
        """
        return {
            operation.name: operation.run for operation in self.catalog.get_scalar_use_cases()
        }

    def server(
        self,
        name: str | None = None,
        auth: "AccessControl[Any] | None" = None,
        base_url: str | None = None,
    ) -> Any:
        """Publish JSON-safe Features/ApplicationServices on a FastMCP server.

            Entrypoint(billing).server()
            ->  FastMCP("billing") with tools "CommandIssueInvoice", "QueryInvoice", ...
            Entrypoint(billing).server(auth=billing_access, base_url="https://mcp.acme.bo")
            ->  the same, refusing a missing or failing bearer with 401

        Its JSON-safe use cases — catalog.get_scalar_use_cases(filter_binaries_schema=True) —
        registered as tools (`mcp.catalog_server`): a FastMCP instance ready to run (stdio by
        default) — with `auth`, FastMCP verifies bearer tokens itself, and with `base_url`
        publishes the resource metadata.
        """
        return mcp.catalog_server(
            name or self.name,
            self.catalog.get_scalar_use_cases(filter_binaries_schema=True),
            self.catalog.bounded_context,
            auth,
            base_url,
        )

    def run(self, name: str | None = None, **kwargs: Any) -> None:
        """Start the MCP host. Same catalog; transport is the only difference.

        Omit transport → stdio (Cursor, Claude Desktop, CLI).
        transport='http' → MCP Streamable HTTP at /mcp — not a REST/OpenAPI API.
        Extra kwargs go to FastMCP.run (host, port, path, ...).
        """
        self.server(name=name).run(**kwargs)


class McpGateway(Gateway):
    """MCP over one or more bounded contexts — the declared surface, each use case a tool.

        McpGateway([billing, sales]).server()                         # what is bound: @mcp()
        McpGateway([billing, sales], exposure=Exposure.CATALOG).server()   # every use case

    Context: `Exposure.DECLARED` (the default) publishes only the use cases bound with `@mcp`
    or `bind(Command, McpBinding(...))`; `Exposure.CATALOG` publishes every one and logs each.
    A tool is named by its DTO (`issue_invoice`), prefixed by its group only when two contexts
    answer the same name; its hints are derived (`McpWire`). Each call acts as whoever called,
    authenticated and authorized by its bus's `AccessControl` — a hint never authorizes.
    `auth=` adds FastMCP's own bearer check; `port=` a `McpWire` of the project's.
    """

    wire: ClassVar[str | None] = "mcp"

    def __init__(
        self,
        bounded_contexts: BoundedContexts | None = None,
        layers: Iterable[str] = DEFAULT_LAYERS,
        title: str = "sincpro-mcp",
        version: str = "1.0.0",
        exposure: Exposure = Exposure.DECLARED,
        port: McpWire | None = None,
    ):
        """The gateway's arguments (`Gateway`), with `McpWire` as the port when none is
        given."""
        super().__init__(
            bounded_contexts,
            layers,
            title,
            version,
            exposure=exposure,
            port=port or McpWire(),
        )

    def tools(self) -> list[McpTool]:
        """The validated surface as tools — refused with `ProgrammingError`, every reason at
        once, when it does not hold."""
        return self.build()

    def tool_names(self) -> list[str]:
        """The settled name of every tool, prefixed where two contexts clash.

            McpGateway([billing, ventas]).tool_names()
            ->  ["issue_invoice", "billing_invoice", "ventas_invoice"]

        A name only one context has stays unprefixed.
        """
        return [tool.name for tool in self.tools()]

    def server(
        self,
        name: str | None = None,
        auth: "AccessControl[Any] | None" = None,
        base_url: str | None = None,
    ) -> Any:
        """A FastMCP server with every tool of the surface — returned, not run, so the project
        adds its middleware, prompts or resources to it.

            McpGateway([billing]).server()  ->  FastMCP("sincpro-mcp"), tool "issue_invoice"
            McpGateway([billing]).server("billing-tools").run(transport="http")

        1. The validated surface (`tools`) — refused before a server exists when it does not
           hold.
        Final: each tool registered on a FastMCP server (`mcp.surface_server`) — with `auth`,
        FastMCP verifies bearer tokens itself, and with `base_url` publishes the resource
        metadata.
        """
        return mcp.surface_server(name or self._title, self.tools(), auth, base_url)

    def run(self, name: str | None = None, **kwargs: Any) -> None:
        """Build the server and run it — stdio by default; `transport="http"` serves MCP
        Streamable HTTP at /mcp. Extra kwargs go to `FastMCP.run` (host, port, path, ...)."""
        self.server(name=name).run(**kwargs)
