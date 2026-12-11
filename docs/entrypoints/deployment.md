# Deploying a public surface

A deployment can serve HTTP, MCP and the browser application through one product host or
separate hosts chosen for their trust and operational boundaries. The gateway has configurable
prefixes and mounting. An example layout is `/api/rest/v1` for REST, `/api/mcp` for MCP
and the remaining paths for the frontend. Expose files and changes only where their access
model is configured.

| Deployment choice | Verify |
|---|---|
| Route through ingress | The ingress preserves the path expected by the mounted gateway and supports the relevant streaming behavior. |
| Publish a gateway surface | The gateway manifest, access policy and discovery URL reflect the intended deployment. |
| Mount several protocols | Each uses its own credential and failure model, even when it shares a host. |
| Run several replicas | Stores, notice channels and broker subscriptions match the desired shared-state topology. |
| Operate health and metrics | The health and monitoring routes reach their intended operators. |

[Readiness](readiness.md) · [Remote context boundaries](remote-contexts.md) ·
[Contracts](contracts.md)
