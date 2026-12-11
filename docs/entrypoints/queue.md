# Queue entrypoint

`QueueGateway` connects a broker consumer to a collection of bounded contexts. A registered
domain-event handler can be subscribed. An inbound command needs an explicit channel binding
such as `@queue.consumes`. Inspect the gateway manifest and AsyncAPI output for the configured
surface.

<a id="settlement"></a>

## Settlement

| Outcome | How to reason about it |
|---|---|
| Handler completes | The consumer can acknowledge the delivery. |
| Transient failure or conflict | Apply the configured retry, attempt and time policy. |
| Permanent refusal or malformed message | Apply the configured dead-letter and settlement path. |
| Duplicate | The configured inbox can retain a claim or completed result. Without it, a redelivery can run the handler again. |
| Dead-letter transfer fails | The broker can retain the original delivery for recovery. Check the adapter's behavior. |

Producer policy, credential verification and message context precede handler execution.
Verify redelivery against the provider used by the deployment. A broker acknowledgement
and a business commit are separate facts. If a handler writes and loses its response before
settlement, deduplicate using stable message identity and a store that meets the recovery
contract.

[Gateway implementation](../../sincpro_framework/entrypoints/entrypoint/queue.py) ·
[Settlement and inbox tests](../../tests/entrypoints/adapters/queue/test_queue_settlement.py) ·
[Events and publisher contracts](../application_components/events.md)

## Identify and complete a delivery

CloudEvents binary mode carries event attributes in headers and application data in the
body. The inbox key includes the binding, producer source and event ID. Reuse the same
identity for redelivery. An identifier supplied by a producer only has meaning within
the configured trust boundary. [CloudEvents specification](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/spec.md)

```mermaid
flowchart LR
    Receive --> Claim
    Claim -->|completed| Ack
    Claim -->|busy| Retry
    Claim -->|won| Run
    Run --> Complete --> Ack
```

With `InboxCompletion.AFTER_THE_RUN` (default), completing the inbox entry uses a separate
commit. If the worker stops after the business commit, a later delivery can run again.
Select `InboxCompletion.WITH_THE_RUN` with database idempotency records on the use case's
database to commit the joined write and its completion together. A unit requesting
incompatible options is refused. An external HTTP effect still needs its own retry identity.
[Queue contract tests](../../tests/event_driven/test_queue_contract.py)

## Bind the consumer

At the service composition root, construct `QueueGateway(broker, [billing])` and call
`build()` before starting the broker application. On a command handler use
`@queue.consumes("billing.invoices.issue", producers=("urn:svc:sales",), max_attempts=5)`
under the bus registration decorator. This binds the channel to one command handler.
A context registering a handler for a domain event declares that it hears the fact;
separate consumer groups let several contexts react to the same event.

For a reproducible exercise, run
`pytest -q tests/entrypoints/adapters/queue/test_queue_settlement.py -k "inbox or redelivered"`.
Compare a repeated delivery with an inbox to the same scenario without one. Then run
`pytest -q tests/event_driven/test_queue_contract.py` to compare flow and execution
identity through an in-process queue and a RabbitMQ test broker.
