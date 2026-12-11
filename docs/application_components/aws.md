# AWS adapters

AWS adapters let a deployment select AWS services for existing framework ports. Pick them
by responsibility. DynamoDB can back key–value state, SNS/SQS/EventBridge can participate in
message delivery, and AWS configuration services can supply settings and secrets. A hosting
configuration determines how the pieces are combined.

Each adapter has a provider-specific contract. Confirm permissions, partitioning, expiry,
polling, retry, settlement and regional requirements against the actual infrastructure and
the application's recovery needs.

[Settings](../core/settings.md) · [Brokers](brokers.md) · [Queue](../entrypoints/queue.md) ·
[Common AWS services](../../sincpro_framework/common/aws/)
