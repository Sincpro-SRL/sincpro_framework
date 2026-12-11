# Execution lifecycle

The bus is the runtime boundary of a bounded context. It builds a dispatch surface from
registered DTOs, handlers and dependencies. Callers supply an input DTO. Composition provides
the handler's adapters. The runtime supplies execution identity and control hooks.

<a id="dispatch"></a>

## Dispatch

1. A direct call or entrypoint establishes a flow. `UseFramework` selects its local bus or
   delegates to the configured remote owner. Registrations feed the next built generation.
2. The framework routes by DTO class to a Feature or an ApplicationService. It opens an
   execution scope and derives required context values before running the use case.
3. The runtime records its start when observed and runs the interceptors around the handler.
   An interceptor may refuse, alter or answer the call according to its own contract.
4. The handler returns or raises. Scoped error handlers decide whether to answer or propagate
   a failure. The outer bus observes the final result of the application call.

An ApplicationService can invoke the Feature bus. Each nested Feature has its own
`execution_id`, names its cause and keeps the flow correlation. The Feature abstraction
does not open a database transaction. Its use of a repository determines the write boundary.

## Controls and observations

| Element | Effect on the caller | Use it for |
|---|---|---|
| Context requirements and providers | Missing required input can refuse execution | Establish prerequisites |
| Interceptors | May wrap or replace normal execution | Policies, timing, caching or coordination |
| Error handlers | May answer or propagate a failure | Convert expected failures at the chosen scope |
| Income and outcome listeners | Observe the execution | Operational signals and instrumentation |
| Repository publication | Coordinates selected persisted facts with commit | Integration when committed changes must be delivered |

Higher-level transaction and delivery behavior lives with those components. A process-local
execution observation is a different signal from a persisted domain event.

[Bus implementation](../../sincpro_framework/bus.py) ·
[Execution identity tests](../../tests/context/test_executions.py) ·
[Failure specification](failures.md) · [Entrypoint boundary](../entrypoints/README.md)
