# Sincpro Framework

Sincpro Framework runs typed application operations inside bounded contexts. Build and test an
operation locally, then compose it with persistence, authorization, a delivery mechanism and an
entrypoint as the service needs them.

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

## Choose a starting point

| I need to… | Read |
|---|---|
| Implement and expose my first operation | [Build a service from one use case](entrypoints/first-service.md) |
| Understand what the bus does with a call | [Execution lifecycle](core/execution.md) |
| Store and query business records | [Build a billing repository](core/persistence/guide.md) |
| Keep working state across requests and replicas | [Invoice draft walkthrough](application_components/drafts.md#request-to-activation) |
| Diagnose a service behind HTTP, MCP or a broker | [Entrypoints](entrypoints/README.md) and [integration checks](application_components/operate.md) |
| Change a framework capability and update its documentation | [Maintain an engineering specification](core/documentation.md) |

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
