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
