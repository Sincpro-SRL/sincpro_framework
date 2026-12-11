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

<a id="stage-a-deployment"></a>

## Stage a deployment

1. **Bind and discover.** Configure the context group prefix seen by the client and the
   discovery URL served by the gateway. Mount the app at the intended path, then inspect
   the published contract through the same ingress the client will use.
2. **Configure state.** Choose a domain database and run the registered migrations.
   Configure the shared stores for the capabilities that need cross-replica coordination.
   In particular, a shared database for domain rows does not make working drafts or
   notice channels shared.
3. **Establish an access boundary.** Wire the identity provider into the operation's
   context and test allowed and denied calls through the public entrypoint. Keep health and
   metrics accessible to the operators and probes that need them.
4. **Exercise recovery.** Route a read or update to a different replica. For writes,
   interrupt the response and recover the result using the operation's documented
   identity or read path. Verify behavior as each configured provider goes unavailable.
5. **Release the contract.** Retain the contract produced by the deployed configuration.
   Test old clients before making an incompatible route or DTO change and coordinate that
   migration with the rollout.

For example, when mounting Billing at `/api/rest/v1/billing`, the FastAPI gateway can
set that group's `prefix` explicitly. Verify the external URL and its generated binding
instead of deriving them from how the app is mounted locally. Use the
[deployment verification scenarios](../application_components/operate.md) as acceptance tests.

[Readiness](readiness.md) · [Remote context boundaries](remote-contexts.md) ·
[Contracts](contracts.md)
