# JSON-RPC

The JSON-RPC entrypoint publishes selected bus operations as named methods. Use the
configured OpenRPC output to discover the advertised request and result shapes. The
gateway owns JSON-RPC envelopes and error translation, while the use case keeps the same
DTO and execution policies as other callers.

## Choosing a method identity

A JSON-RPC client asks for a named operation. That name becomes a dependency of clients even when the implementing class is renamed. Compare the published catalog when refactoring handlers and exercise the response through the wire to check both dispatch and error encoding.

Install the `rpc` extra. Compose `RpcGateway({"billing": billing})` over the registered
context. Bind operations using `@rpc()` or gateway composition. The default declared
surface publishes bound methods. By default a method name is derived from the namespace
and operation, for example `billing.issue_invoice`. Inspect `rpc.discover` or the OpenRPC
document for the deployed method and parameter names.

Verify method naming and collisions in multi-context configurations. Test invalid envelopes
separately from invalid application input, and exercise notifications and batches according to
the gateway's supported profiles. A JSON-RPC notification provides no response to recover a
business result. Choose the operation's idempotency or query path accordingly.

[JSON-RPC tests](../../tests/entrypoints/adapters/rpc/) · [Public contracts](contracts.md)
