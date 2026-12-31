"""FastMCP binding: a use case → typed function FastMCP can register as a tool, and the
servers that register them — FastMCP is imported only when a server is built (`[mcp]` extra).
"""

import dataclasses
import inspect
from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import BaseModel, Field

from sincpro_framework.aio.async_threads import on_async_thread
from sincpro_framework.context import EntrypointKind
from sincpro_framework.entrypoints.adapters.mcp import exceptions
from sincpro_framework.entrypoints.adapters.mcp.auth import (
    acting_for_tool_call,
    token_verifier,
)
from sincpro_framework.entrypoints.adapters.mcp.wire import McpTool, catalog_hints
from sincpro_framework.entrypoints.domain.packed import PackedFeatureOrAppService
from sincpro_framework.exceptions import FailureKind
from sincpro_framework.introspection import metamodel_of
from sincpro_framework.observability import process
from sincpro_framework.plugins.tenancy import Tenancy
from sincpro_framework.problem import Problem, problem_of
from sincpro_framework.sincpro_logger import logger

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.plugins.auth import AccessControl

EMPTY = inspect.Parameter.empty


def _dto_parameters(
    dto_type: Any,
) -> Iterator[tuple[str, Any, Any, Callable[..., Any] | None]]:
    """`(name, annotation, default, default_factory)` per field of a Command.

    A Command is a DataTransferObject almost always, and a dataclass when a
    context maps its domain imperatively — the bus's `TypeDTO` admits both, so
    the tool signature is built from whichever this one is.
    """
    if isinstance(dto_type, type) and issubclass(dto_type, BaseModel):
        for name, field_info in dto_type.model_fields.items():
            default = EMPTY if field_info.is_required() else field_info.default
            yield name, field_info.annotation, default, field_info.default_factory
        return
    if not dataclasses.is_dataclass(dto_type):
        return
    for field in dataclasses.fields(dto_type):
        factory = (
            field.default_factory
            if field.default_factory is not dataclasses.MISSING
            else None
        )
        default = field.default if field.default is not dataclasses.MISSING else EMPTY
        yield field.name, field.type, default, factory


def told_to_the_model(problem: Problem) -> str:
    """A failure as the text a model reads: what happened, what it may read of it, what to do next
    and the trace to name when it reports it — the `Problem` whole is the result's structured
    content.

        told_to_the_model(problem_of(InvoiceNotFound("invoice F-9 does not exist")))
        ->  "Not found (INVOICE_NOT_FOUND): invoice F-9 does not exist
             Next step: do_not_retry — What the request names does not exist: …"
    """
    lines = [
        f"{problem.title} ({problem.reason})"
        + (f": {problem.detail}" if problem.detail else "")
    ]
    lines += [f"- {one.pointer}: {one.detail}" for one in problem.errors]
    lines.append(f"Next step: {problem.next_step.value} — {problem.guidance}")
    if problem.retry_after is not None:
        lines.append(f"Retry after {problem.retry_after.total_seconds():g} seconds.")
    if problem.trace_id is not None:
        lines.append(f"Trace: {problem.trace_id}")
    return "\n".join(lines)


def tool_error(error: Exception) -> Any:
    """A failure of a tool call as an MCP tool error (`isError`): the text a model reads
    (`told_to_the_model`) and the `Problem` every wire tells as structured content — what a
    client switches on (`kind`, `reason`, `next_step`), never the text. A crash nobody reported
    is logged here; nothing of it is told.

        tool_error(InvoiceNotFound("invoice F-9 does not exist"))
        ->  ToolResult(is_error=True, content="Not found (INVOICE_NOT_FOUND): …",
                       structured_content={"kind": "not_found", "next_step": "do_not_retry", …})
    """
    from fastmcp.tools import ToolResult  # pyright: ignore[reportMissingImports]

    problem = problem_of(error)
    if problem.kind == FailureKind.INTERNAL and not process.was_reported(error):
        logger.exception("MCP tool call failed")
    return ToolResult(
        content=told_to_the_model(problem),
        structured_content=problem.model_dump(mode="json", exclude_none=True),
        is_error=True,
    )


def tool_function(
    dto: Any,
    name: str,
    description: str,
    run: Callable[[dict[str, Any]], Any],
    bounded_context: "BoundedContext | None" = None,
    on_failure: Callable[[Exception], Any] = tool_error,
) -> Callable[..., Any]:
    """Build a typed function FastMCP inspects to generate the MCP schema.

        fn = tool_function(CommandIssueInvoice, "issue_invoice", "Issue an invoice.",
                           operation.run, billing)
        inspect.signature(fn)       ->  (*, amount: int, customer_id: str) -> dict[str, Any]
        await fn(amount=10, customer_id="C-1")             ->  {"invoice_id": "F-1", ...}

    1. Forward keyword arguments to `run` — the bus, DTO validation inside — on the framework's
       workers, acting as whoever called, authenticated by `bounded_context`'s `AccessControl`
       when a bus is given; a failure is what `on_failure` makes of it — by default a tool error
       carrying its `Problem` (`tool_error`). A tool call the agent cancels sets the call's
       `self.context.cancelled`.
    2. Stamp a keyword-only signature from the Command's fields so FastMCP sees
       Pydantic types (Value Objects, Field descriptions) instead of a nested
       wrapper object.
        2.1 Required fields have no default.
        2.2 A default_factory travels as Annotated metadata, never as a value: a
            concrete default would freeze uuid4/datetime.now at import time.
        2.3 Any other optional field preserves its declared default.
    3. Stamp name and docstring (FastMCP infers tool name / description).
    4. Final: a function for mcp.tool(fn, name=..., description=...).
    """

    def called(kwargs: dict[str, Any]) -> Any:
        """One tool call on a worker: the arguments as the payload `run` validates, run as
        whoever called and — given a bus — inside its context opened as an MCP entrypoint."""
        try:
            with acting_for_tool_call(bounded_context):
                if bounded_context is None:
                    return run(kwargs)
                with bounded_context.context(kind=EntrypointKind.MCP):
                    return run(kwargs)
        except Exception as error:
            return on_failure(error)

    async def tool_fn(**kwargs: Any) -> dict[str, Any]:
        """One tool call, off the event loop on the bus's async threads.

        await tool_fn(amount=10, customer_id="C-1")  ->  {"invoice_id": "F-1", ...}
        """
        return await on_async_thread(bounded_context, called, kwargs)

    parameters: list[inspect.Parameter] = []
    annotations: dict[str, Any] = {"return": dict[str, Any]}
    for field_name, annotation, default, default_factory in _dto_parameters(dto):
        if default_factory is not None:
            annotation = Annotated[annotation, Field(default_factory=default_factory)]
            default = EMPTY
        annotations[field_name] = annotation
        parameters.append(
            inspect.Parameter(
                field_name,
                inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=annotation,
            )
        )
    tool_fn.__name__ = name
    tool_fn.__doc__ = description
    tool_fn.__annotations__ = annotations
    setattr(tool_fn, "__signature__", inspect.Signature(parameters))
    return tool_fn


def fastmcp_callable(
    operation: PackedFeatureOrAppService, bounded_context: "BoundedContext | None" = None
) -> Callable[..., Any]:
    """A catalog entry as a function FastMCP registers — `tool_function` over its DTO, name,
    description and bound run."""
    return tool_function(
        operation.dto, operation.name, operation.description, operation.run, bounded_context
    )


def publish_metamodel(
    mcp: Any, name: str, bounded_context: "BoundedContext", operations: list[str]
) -> None:
    """The bounded context's models, as a resource an agent reads before it filters or writes:
    `metamodel://<name>` answers `metamodel_of(billing)` — each model's contract, the operations
    that belong to it, the version —, read when asked, so a model that changed answers the new
    one. Only the models the tools exposed here reach are in it.

        publish_metamodel(server, "billing", billing, ["QueryGetInvoice", …])
        ->  resource metamodel://billing
    """

    def metamodel() -> dict[str, Any]:
        """The models of the bounded context, each as its published contract."""
        return metamodel_of(bounded_context, operations)

    mcp.resource(
        f"metamodel://{name}",
        name=f"{name} models",
        description=(
            f"The models of {name}: each entity as its contract (JSON Schema with x-sincpro — "
            "its fields, operators, relations, hints and formulas), the operations that belong "
            "to each, and the version. Read it before writing a criteria or a command."
        ),
        mime_type="application/json",
    )(metamodel)


def catalog_server(
    name: str,
    operations: Iterable[PackedFeatureOrAppService],
    bounded_context: "BoundedContext",
    auth: "AccessControl[Any] | None" = None,
    base_url: str | None = None,
) -> Any:
    """A FastMCP server with every catalog entry of `operations` a tool named by its DTO.

        catalog_server("billing", catalog.get_scalar_use_cases(filter_binaries_schema=True),
                       billing)
        ->  FastMCP("billing") with tools "CommandIssueInvoice", "QueryInvoice", ...

    1. Import FastMCP or raise with the extra-install hint.
    2. Register each entry with mcp.tool(fn, name=..., description=..., tags=layer,
       annotations=...) — the hints derived as the declared surface derives them, a declared
       `@mcp` shaping only its hints; each call acts as whoever called, when `bounded_context`
       is guarded.
    3. The models those tools reach as the resource `metamodel://<name>` (`publish_metamodel`).
    Final: the server — with `auth`, FastMCP verifies bearer tokens itself, and with
    `base_url` publishes the resource metadata.
    """
    try:
        from fastmcp import FastMCP  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise ImportError(exceptions.FASTMCP_MISSING) from error

    verifier = token_verifier(auth, base_url) if auth is not None else None
    mcp = FastMCP(name, auth=verifier)
    listed = list(operations)
    publish_metamodel(mcp, name, bounded_context, [one.name for one in listed])
    tenancy = Tenancy.of(bounded_context)
    for operation in listed:
        decided = (
            None if tenancy is None else tenancy.decision_of(bounded_context, operation.dto)
        )
        mcp.tool(
            fastmcp_callable(operation, bounded_context),
            name=operation.name,
            description=operation.description,
            tags={operation.layer, *(one.__name__ for one in operation.entities)},
            annotations=catalog_hints(operation),
            meta=None if decided is None else {"x-sincpro-tenancy": decided},
        )
    return mcp


def surface_server(
    name: str,
    tools: Iterable[McpTool],
    auth: "AccessControl[Any] | None" = None,
    base_url: str | None = None,
) -> Any:
    """A FastMCP server with every tool of a validated surface — returned, not run.

        surface_server("sincpro-mcp", gateway.tools())
        ->  FastMCP("sincpro-mcp"), tool "issue_invoice"

    1. Import FastMCP or raise with the extra-install hint.
    2. Each tool registered as a typed function over its Command, with its name, title,
       description (deprecation first), tags (its layer and the entities it concerns) and hints; each call acts as whoever
       called, through its own bus.
    3. The models each bounded context's tools reach as its resource `metamodel://<alias>`.
    Final: the server — with `auth`, FastMCP verifies bearer tokens itself, and with
    `base_url` publishes the resource metadata.
    """
    try:
        from fastmcp import FastMCP  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise ImportError(exceptions.FASTMCP_MISSING) from error

    verifier = token_verifier(auth, base_url) if auth is not None else None
    mcp = FastMCP(name, auth=verifier)
    listed = list(tools)
    exposed: dict[str, tuple[Any, list[str]]] = {}
    for tool in listed:
        held = exposed.setdefault(tool.operation.alias, (tool.operation.bounded_context, []))
        held[1].append(tool.operation.command.__name__)
    for alias, (bounded_context, names) in exposed.items():
        publish_metamodel(mcp, alias, bounded_context, names)
    for tool in listed:
        operation = tool.operation
        mcp.tool(
            tool_function(
                operation.command,
                tool.name,
                tool.description,
                operation.run,
                operation.bounded_context,
            ),
            name=tool.name,
            title=tool.title,
            description=tool.description,
            tags={str(operation.layer), *(one.__name__ for one in operation.entities)},
            annotations=tool.annotations,
            meta=(
                None
                if operation.tenancy is None
                else {"x-sincpro-tenancy": operation.tenancy}
            ),
        )
    return mcp
