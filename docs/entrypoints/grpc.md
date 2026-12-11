# gRPC

The gRPC gateway maps selected bus operations to unary service methods. Reflection describes
the exposed methods. The selected bindings and payload schema determine what a client can
invoke. The adapter owns status encoding and the host controls authentication and metadata.

Check the advertised surface and rich error behavior with a real client for the published
gateway. A caller deadline can expire while a write is still running. For effects that must
be retried safely, preserve a stable request identity and define result recovery.

[gRPC tests](../../tests/entrypoints/adapters/grpc/) · [Async execution](../core/async.md) ·
[Public contracts](contracts.md)
