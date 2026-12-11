# MCP

The MCP gateway publishes selected operations as tools. The tool schema, description and
operation identity explain what an agent can call. Model resources supply schema information
where relevant. The gateway maps invocation to the same typed use cases that the Python
service composes.

## A tool is a client contract

An agent chooses an operation from its advertised name, description and input schema. A vague
description makes it difficult to distinguish previewing a change from committing it. Describe
that distinction at publication and enforce it in the handler. Test discovery and invocation
with an identity representative of the intended agent.

Choose the published surface for the application and verify it with `tools/list`. Expose
operation descriptions that state side effects, permission requirements and relevant
preconditions. A tool description aids agent decisions. Runtime authorization guards
execution independently of the description.

Install the `mcp` extra and compose `McpGateway([billing])` with your selected context and
exposure rules. Decide whether the integration uses stdio or the configured HTTP server.
For multiple contexts, verify tool names, schema load and accidental exposure in the
actual `tools/list` response.

For an HTTP MCP deployment, verify mount path, protocol compatibility, credential handling,
streaming behavior and tool errors with the client used by the integration. Prefer a narrow
set of operations with clear results and actionable refusal responses.

[MCP adapter](../../sincpro_framework/entrypoints/adapters/mcp/) ·
[MCP protocol tests](../../tests/entrypoints/adapters/mcp/) · [Public contracts](contracts.md)

## Publish and invoke one tool

Install the framework's `mcp` extra. Save the following as `invoice_mcp.py`.
The client connects directly to the same FastMCP server that a stdio host serves.

```python
import asyncio
from fastmcp import Client
from sincpro_framework.entrypoints import McpGateway
from sincpro_framework.entrypoints.entrypoint.decorators import mcp

from sincpro_framework import DataTransferObject, Feature, UseFramework

billing = UseFramework("billing", log_after_execution=False)


class LookupInvoice(DataTransferObject):
    number: str


class InvoiceAnswer(DataTransferObject):
    number: str


@billing.feature(LookupInvoice)
@mcp()
class Lookup(Feature):
    """Read the invoice number supplied by the caller."""
    def execute(self, dto: LookupInvoice) -> InvoiceAnswer:
        return InvoiceAnswer(number=dto.number)


server = McpGateway([billing]).server()


async def verify():
    async with Client(server) as client:
        [tool] = await client.list_tools()
        answer = await client.call_tool(tool.name, {"number": "INV-14"})
        assert answer.structured_content == {"number": "INV-14"}
        refused = await client.call_tool(tool.name, {}, raise_on_error=False)
        assert refused.is_error


asyncio.run(verify())
```

Run `python invoice_mcp.py` to exercise discovery, invocation and invalid input. To serve
that module over stdio, replace the final verification call with `server.run()` and configure
the MCP client to launch it with the same interpreter. Declared exposure makes registration
and publication distinct: another Feature can use this bus without appearing in the tool list.
