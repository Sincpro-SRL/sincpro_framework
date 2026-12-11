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

## Call a local server through its client

Install the `grpc` extra. This local example publishes a one-operation catalog on an
ephemeral loopback port, inspects its catalog and checks a successful and an invalid call.

```python
import grpc
from sincpro_framework.entrypoints import GrpcGateway
from sincpro_framework.entrypoints.adapters.grpc.client import GrpcClient
from sincpro_framework.entrypoints.domain.surface import Exposure

from sincpro_framework import DataTransferObject, Feature, UseFramework

billing = UseFramework("billing", log_after_execution=False)


class LookupInvoice(DataTransferObject):
    number: str


class InvoiceAnswer(DataTransferObject):
    number: str


@billing.feature(LookupInvoice)
class Lookup(Feature):
    def execute(self, dto: LookupInvoice) -> InvoiceAnswer:
        return InvoiceAnswer(number=dto.number)


gateway = GrpcGateway({"billing": billing}, exposure=Exposure.CATALOG)
server = gateway.server(max_workers=2)
port = server.add_insecure_port("127.0.0.1:0")
server.start()
try:
    with GrpcClient(f"127.0.0.1:{port}") as client:
        assert client.describe()
        [method] = gateway.methods()
        assert client.call(method, {"number": "INV-14"}) == {"number": "INV-14"}
        try:
            client.call(method, {})
        except grpc.RpcError as error:
            assert error.code() == grpc.StatusCode.INVALID_ARGUMENT
        else:
            raise AssertionError("A missing invoice number must fail validation")
finally:
    server.stop(None).wait()
```

The wire carries field names in Protobuf Struct. Python DTO declarations do not allocate
stable protobuf field numbers. Inferring numbers from declaration order would break an
existing client when a field moves. Describe supplies the DTO schema. Struct transports
numbers as doubles and cannot represent arbitrary bytes. Choose a compatible operation
shape before exposing it.
