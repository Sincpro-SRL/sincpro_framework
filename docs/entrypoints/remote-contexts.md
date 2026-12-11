# Remote bounded contexts

A context can be composed as an operation target hosted by another service. The calling
project keeps the domain-facing operation identity. The remote service publishes an
execution endpoint, hosts its registered handlers and owns its state. Configure forwarding
only for the context the remote host owns.

## What changes when the owner moves?

A local exception arrives on the same call stack. A remote call can time out after the other
service has already committed. Keeping the operation identity stable helps the caller address
the same capability, but the move changes how it can learn the outcome. Decide what a caller
may retry before switching to forwarding.

<a id="remote-failure"></a>

## Crossing the boundary

A network call can fail before reaching the server, fail during execution, or lose its
reply after the server committed. Those outcomes have different recovery requirements.
Give writes an idempotency or lookup contract and propagate an execution identity for
diagnosis. A repository unit of work cannot extend across the transport.

A transport can carry context values, IDs or both. With a compatible sharing store the
receiver can recover its chain. With a separate store it may receive a snapshot. The remote execution transport can carry typed flow
values. Review which values the context contains before enabling the transport across a
trust boundary. Apply authorization at the receiver according to the remote contract. See
[context propagation](../core/context.md#propagation).

## Configure the owner

Register the context in the calling project and set its `context_map` or explicit
`hosted_by(...)` address. Run `serve(...)` or the corresponding open-host routes in the
deployment that owns the context. The project can then call the same DTO through the context
reference. Keep the client and host's contract definitions compatible.

Handle `ContextUnavailable` as failure to reach the owner. A
`ContextOutcomeUnknown` or `ContextTimeout` requires determining whether the owner executed
the operation before repeating its effect. A circuit breaker can bound repeated transport
failures. It does not recover the outcome of an accepted call.

[Hosting and forwarding implementation](../../sincpro_framework/remote_execution/) ·
[Cross-boundary scope tests](../../tests/context/test_across_boundaries.py)
