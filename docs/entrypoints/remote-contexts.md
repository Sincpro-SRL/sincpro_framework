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

## Trace and authorize a call to another host

```mermaid
sequenceDiagram
    participant C as Calling Feature
    participant R as Remote bus
    participant H as Owning host
    C->>R: Typed operation and context
    R->>H: Forward request to configured address
    H-->>R: Response or remote failure
    R-->>C: Return or raise
```

Use `grpcs://` for a TLS gRPC address. The forwarding call emits its own span with
`sincpro.layer="remote"` and `sincpro.hosted_at`. To inspect placement from the composition
root run `python -m sincpro_framework.entrypoints map my_service.http:everything`, replacing
the target with your module and exported composition.

For calls made as the system, `ServiceTokenProvider` defaults to `SystemCalls.STAY`.
The peer receives no system token. With `SystemCalls.CROSS` the issuer vouches for system
authority and carries the reason to the peer. Make that choice at the service trust boundary.
[Hosted-context contract](../../tests/remote_execution/test_hosted_context_contract.py)

## Move Billing out of a modular monolith

Place the remote owner in the caller's framework configuration:

```yaml
context_map:
  - context: billing
    at: grpc://billing-service:50051?timeout=5
```

In the Billing process, call `billing.serve("0.0.0.0:50051")` at the blocking host
entrypoint. The plain gRPC address in this example is for a controlled local network.
On the calling side, invoke the same registered command and response types through
`billing(command, ResponseType)`. A reference reads the registrations for the contract
without resolving the remote owner's runtime dependencies locally.

Before switching traffic, subclass `HostedContextContract` and supply `make_context`,
successful `calls` and expected `refusals`. Run the framework example with
`pytest -q tests/remote_execution/test_hosted_context_contract.py`. It checks that a
Billing call returns the same typed result across the boundary, including bytes, and
that errors survive the trip. An unreachable host introduces a transport failure even
when the same command succeeds locally.
