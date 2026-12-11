# AWS adapters

AWS adapters let a deployment select AWS services for existing framework ports. Pick them
by responsibility. DynamoDB can back key–value state, SNS/SQS/EventBridge can participate in
message delivery, and AWS configuration services can supply settings and secrets. A hosting
configuration determines how the pieces are combined.

Each adapter has a provider-specific contract. Confirm permissions, partitioning, expiry,
polling, retry, settlement and regional requirements against the actual infrastructure and
the application's recovery needs.

## Follow one command through SQS

A caller enqueues a command. The consumer receives a delivery and dispatches the operation.
On success the SQS adapter deletes the message. On a failed attempt the message can become
visible again. A delayed retry uses queue visibility so the consumer can process other
work during the wait. Redrive depends on the queue configuration. This distinction matters
when a handler commits a business change and its acknowledgement never reaches the queue:
the next delivery can encounter a change that has already happened.

For a write, decide what identifies the business attempt across deliveries and how the
handler recovers its outcome. See [idempotency](reliability/cache-idempotency.md).
For fan-out, SNS can deliver a published event to subscribed queues; EventBridge can route
it by rule. The producer's publish operation and each receiving queue's settlement are
separate observations.

Lambda introduces a batch boundary. If a batch contains two successful records and one
unsuccessful record, the adapter reports the records that still need delivery. An operator
investigating retries should inspect the individual message outcomes as well as the invocation.

[SQS adapter](../../sincpro_framework/entrypoints/adapters/queue/sqs.py) ·
[Delivery and redrive tests](../../tests/entrypoints/adapters/queue/test_sqs_broker.py) ·
[Lambda batch response tests](../../tests/entrypoints/adapters/aws_lambda/test_sqs_handler.py)

[Settings](../core/settings.md) · [Brokers](brokers.md) · [Queue](../entrypoints/queue.md) ·
[Common AWS services](../../sincpro_framework/common/aws/)
