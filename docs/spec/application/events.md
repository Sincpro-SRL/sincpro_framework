# Events and integration

Use the delivery mechanism that matches what must happen if the process or a dependency fails.
A single payment operation can produce a trace, a domain fact and a message to another
service. Each has a different owner and a different recovery contract.

| Signal | Owner | What to verify |
|---|---|---|
| Execution observation | Bus income or outcome listener | Which stage it describes and whether a listener failure affects the call. See [execution hooks](../core/execution.md#hooks-and-failure). |
| Domain fact | Domain operation and repository | What is recorded and whether state and recorded facts share a transaction. See [domain events](../../events/README.md). |
| Delivered message | Publisher, broker and consumer | When it is published, how settlement and retries work, and how the consumer handles duplicates. See [integration](../integration.md) and [queue gateway](../../entrypoints/queue.md). |
| Change notice | Application and notice channel | Which topic advances and which authorized read the receiving client refreshes. See [change stream](../../entrypoints/changes.md). |

For a required effect after commit, document the durable record, the point at which the message
becomes visible, and the recovery procedure if delivery fails. A transaction establishes
atomicity for the writes it owns. Broker settlement and consumer idempotency need their own
evidence. See the [repository publication implementation](../../../sincpro_framework/ddd/repositories/publication.py)
and [queue settlement tests](../../../tests/entrypoints/adapters/queue/test_queue_settlement.py).
