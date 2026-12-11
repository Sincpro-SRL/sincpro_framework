# Sincpro Framework documentation

Sincpro Framework runs typed use cases inside bounded contexts. A service supplies its domain
rules and chooses its entrypoints, stores and application capabilities. A Feature can run directly
in a test, inside a larger service or behind a gateway.

| If you need to | Start here |
|---|---|
| Understand a Sincpro service in one sitting | [Framework handbook](handbook/README.md) |
| Check a behavior, boundary or guarantee | [Specifications](spec/README.md) |
| Find a component or configure an adapter | [Capability and API reference](reference.md) |
| Follow an operation from HTTP to its state | [REST Features with drafts](handbook/rest-draft.md) |
| Operate or upgrade a service | [Hosting](entrypoints/hosting.md), [readiness](entrypoints/readiness.md), [migrations](migrations/README.md), [event migration notes](events/upgrading.md) |

## Reading by responsibility

1. [Core](spec/core/README.md) defines the domain vocabulary and the execution model: use cases,
   buses, context, dependencies, interceptors and failures.
2. [Persistence](spec/persistence.md) defines how domain state is mapped, read and written.
3. [Application capabilities](spec/application/README.md) compose behavior such as authorization,
   sessions, drafts, interactions and event delivery with the core.
4. [Entrypoints](spec/entrypoints/README.md) join the application to a transport or external trigger.

The [architecture reference](architecture/ARCHITECTURE.md) describes the implementation layout.
The [generated evidence index](../openwiki/index.md) points to code and tests. The public catalog of a
running service is available through its gateway and the [client contract export](entrypoints/integration.md).

This tree describes its checked-out revision. Use the release tag that matches the installed
package when checking a released behavior. See [maintaining specifications](spec/README.md#maintenance)
for documentation changes.

<a id="by-problem"></a>
<a id="by-layer"></a>

See the capability reference [by problem](reference.md#by-problem) or [by layer](reference.md#by-layer).
