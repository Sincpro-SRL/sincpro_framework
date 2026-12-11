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
