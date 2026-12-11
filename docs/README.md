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

Start with a [working operation](core/features.md), follow the [execution lifecycle](core/execution.md)
and publish it through [FastAPI](entrypoints/fastapi.md). For a multi-request workflow, follow
[an invoice draft across replicas](application_components/drafts.md#request-to-activation).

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

## Maintain the specification

Read these pages at the tag or commit corresponding to the installed package. Each capability
has a canonical page. Its stable section anchors are addresses for the contract, not
identifiers for proposals. Change the specification in the same PR as the behavior. If an
upgrade requires action, record the supported versions and the migration steps. Use Git
history to inspect previous designs.

Describe the responsibility, lifecycle, composition, failure modes and evidence. Name the
provider and configuration required for any guarantee that varies by deployment. Examples
explain how to use the API. Source and tests establish what the implementation does at this
revision. The OpenWiki index is generated separately from repository evidence.
