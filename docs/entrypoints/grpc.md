# gRPC

The gRPC gateway maps selected bus operations to unary service methods. Reflection describes
the exposed methods. The selected bindings and payload schema determine what a client can
invoke. The adapter owns status encoding and the host controls authentication and metadata.

## What a client learns from reflection

Reflection can tell a client which methods and message shapes the deployed service exposes. A well-formed request can still fail an application rule. Test both method discovery and a refusal through the deployed gateway when integrating a new client.

Check the advertised surface and rich error behavior with a real client for the published
gateway. A caller deadline can expire while a write is still running. For effects that must
be retried safely, preserve a stable request identity and define result recovery.

[gRPC tests](../../tests/entrypoints/adapters/grpc/) · [Async execution](../core/async.md) ·
[Public contracts](contracts.md)
