# Identity, sessions and tenants

A request can carry a credential, a session identifier and a tenant selection. Each answers a
different question. A service chooses how credentials establish identity, whether the identity
can execute an operation, and which business records the operation may see.

| Concern | Responsibility | Reference |
|---|---|---|
| Authenticate an inbound call | Resolve the caller from the credential through the configured server provider | [Inbound authentication](../../auth/server.md) |
| Authorize an operation | Apply its declared access policy and any use-case rules | [Auth contract](../../auth/README.md) |
| Call an external service | Obtain and present a credential through the configured client, which may use OAuth flows | [Outbound authentication](../../auth/client.md) |
| Keep state across requests | Open, read, refresh or close a session under its configured policy | [Session lifetime and storage](../../core/sessions.md) |
| Select and isolate tenants | Establish the allowed selection and apply the operation's declared tenant policy and data scope | [Tenancy](../../tenancy/README.md), [generic data filters](../../persistence/data-filters.md) |

For a tenant-scoped write, follow the chain from the entrypoint's authentication provider to
operation authorization, context selection, and the repository's query or update scope. Record
the actual policy at each boundary. Tenant values in the [execution context](../core/execution-context.md#scope)
also participate in ownership for capabilities such as [drafts](drafts.md#ownership).
