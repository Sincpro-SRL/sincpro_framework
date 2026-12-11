# Sincpro Framework

Sincpro Framework runs typed application operations inside bounded contexts. Build and test an
operation locally, then compose it with persistence, authorization, a delivery mechanism and an
entrypoint as the service needs them.

Start with [application architecture](core/application-architecture.md) to place business rules, adapters, contexts and databases.

## Read the architecture

| Area | Its question | Start here |
|---|---|---|
| **Core** | Who owns a rule, and what happens when a typed operation executes? | [Core](core/README.md) |
| **Application components** | What stateful or reusable behavior can a service compose? | [Application components](application_components/README.md) |
| **Entrypoints** | How does an operation become an HTTP call, a tool, a message or scheduled work? | [Entrypoints](entrypoints/README.md) |

Persistence lives under Core because repository contracts, the domain model and Criteria form
the common vocabulary used by application components. SQLAlchemy and external stores are
implementations selected at composition time. A built-in application component can register a
family of operations. The gateway can then expose the operations the service has chosen to
publish. Each decision belongs to a different owner.

## Start from the work you own

| Reader | First task | What you should be able to verify |
|---|---|---|
| New framework user | [Build your first service](entrypoints/first-service.md) | Run one price lookup through Python and HTTP, then find its route in OpenAPI. |
| Domain engineer | [Implement the billing repository](core/persistence/guide.md) and trace [execution](core/execution.md) | Identify the operation that owns a business decision and the transaction that saves it. |
| Client or agent integrator | [Export the deployed contract](entrypoints/contracts.md#export) or [publish MCP tools](entrypoints/mcp.md) | Find the operation identity, input and binding that the chosen gateway actually exposes. |
| Service designer | [Choose a stateful component](application_components/README.md#choose-how-work-continues) and [select its store](core/context.md#store-selection) | Explain who owns the state, how long it lives and what a second replica can read. |
| Deployment engineer | [Check the composed service](application_components/operate.md) and [probe readiness](entrypoints/readiness.md) | Identify which configured dependency a failing check exercises. |
| Framework maintainer | [Maintain the owning specification](core/documentation.md) | Trace the changed promise to a test, its public entrypoint and the readers affected. |

## How the layers connect

```mermaid
flowchart LR
    Caller["HTTP, tool, message or timer"] --> Entry["Entrypoint"]
    Entry --> Bus["Core · UseFramework"]
    Bus --> Case["Feature or ApplicationService"]
    Scope["Core · execution context"] --> Case
    Case --> Model["Core · domain model"]
    Case --> Repo["Core · repository contract"]
    Repo --> DB["Configured database adapter"]
    Case --> Component["Application component"]
    Component --> Scope
    Component --> Provider["Configured capability provider"]
```

Read the arrows as runtime interactions. They do not prescribe Python package imports. The
composition root supplies implementations for the repository and capability ports. It also
chooses which operations the entrypoint publishes.

## Read a service from its composition root

1. Find the `UseFramework` instance and its dependency registrations. A domain module's
   composition identifies the repositories, adapters and optional application components in use.
2. Find the input DTO and its registered Feature or ApplicationService. Read the domain
   operation to learn the invariant and the use case to locate its transaction and access checks.
3. Find the gateway, worker or scheduler. Inspect the published catalog to learn which
   operations the deployment actually exposes and under which names.
4. For a stateful operation, locate its store and check its failure contract. Business rows,
   context state, draft versions and broker deliveries can live in different systems.

## Read the matching revision

Read the specification at the tag or commit corresponding to your installed package. Changes to a
capability update its page in the same PR. See [maintaining a specification](core/documentation.md)
for page ownership, stable anchors and review steps.
