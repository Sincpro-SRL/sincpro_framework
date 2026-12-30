# AWS adapters

The AWS adapters plug AWS services into ports the framework already has. Nothing in a Feature
changes when a deployment moves from Redis to DynamoDB or from Kafka to SQS: the adapter is chosen
in the composition root, behind the `[aws]` extra (boto3).

| Port | AWS adapter | Module |
|---|---|---|
| Queue broker | `SqsBroker` (long polling, SNS envelopes read) | `sincpro_framework.entrypoints.adapters.queue.sqs` |
| Lambda fed by SQS | `batch_handler(...)` with partial batch failures | `sincpro_framework.entrypoints.adapters.aws_lambda.sqs` |
| Key-value store (cache, idempotency, context, leases) | `DynamoKeyValue` | `sincpro_framework.data_layer.store.adapters.dynamodb` |
| Object storage | `S3CompatibleObjectStore` | `sincpro_framework.data_layer.object_storage` |
| Settings sources | `ParameterStore` (`$SSM:`), `SecretsManager` (`$SECRET:`) | `sincpro_framework.settings.adapters.aws` |
| Clients | `aws_client(service, given=None)` | `sincpro_framework.infrastructure.aws` |

## The problem: the cloud leaks into the domain

A billing service runs on Kubernetes with Redis and RabbitMQ, and a customer asks for an AWS-only
deployment. If the code calls `boto3` from Features, the move rewrites use cases; if it calls Redis
from Features, the same. A Lambda that processes an SQS batch and fails on one record makes SQS
retry the whole batch, so the two records that succeeded run again.

## The engineering concept

- **Ports and Adapters** ([Cockburn, Hexagonal Architecture](https://alistair.cockburn.us/hexagonal-architecture/)):
  the application talks to a port; each technology is an adapter behind it.
- **Partial batch response** ([AWS Lambda with SQS](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html)):
  a function reports only the failed records, so successful ones are not redelivered.
- **Visibility timeout and redrive** ([SQS dead-letter queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html)):
  a message not deleted becomes visible again; after `maxReceiveCount` it moves to the DLQ.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| boto3 in application code | Direct SDK calls | Fast to write; the cloud is now in every use case |
| Celery with an SQS transport | Tasks over SQS | Mature; Celery's own task model, not the domain's operations |
| AWS Lambda Powertools batch utility | Batch failure handling in the function | Correct partial failures; per-function wiring |
| Sincpro adapters | AWS behind existing ports | The same Features run on any adapter; AWS limits apply as documented |

## How Sincpro does it, and why

- **Same path as every broker.** `SqsBroker` is a `Broker`, so the queue gateway runs SQS deliveries
  through the same envelope, producer check, inbox, retries, dead letters and context as Kafka or
  RabbitMQ ([queue](../entrypoints/queue.md)). A channel name maps to a queue name
  (`billing.invoice.v1.issued` → `billing-invoice-v1-issued`), or to the queue `queues=` names.
- **Lambda answers per record.** `batch_handler` runs each record of the batch as one delivery and
  answers `batchItemFailures` with only the records the wire did not acknowledge. With
  `ReportBatchItemFailures` on the event source mapping, only those come back.
- **DynamoDB is a key-value store like any other.** `DynamoKeyValue` implements the store port (TTL
  on `expires_at`, conditional writes), so caches, idempotency records, context nodes and leases run
  on it unchanged. The table is the project's infrastructure.
- **Settings from AWS by sentinel.** `$SSM:/billing/prod/token` and
  `$SECRET:billing/prod/db#password` in the YAML read Parameter Store and Secrets Manager when the
  sources are passed to `build_config_obj`. A missing name answers `None` and the field falls back
  to its default, like an unset environment variable.
- **The project's client wins.** Every adapter takes a client; without one, `aws_client` builds
  boto3's default and refuses with the extra to install when boto3 is absent. Tests hand in a fake.

```mermaid
sequenceDiagram
    participant SQS
    participant L as Lambda batch_handler
    participant W as queue wire
    participant B as bus
    SQS->>L: batch of 3 records
    loop each record
        L->>W: delivery
        W->>B: run the operation
        B-->>W: ok / failure
    end
    L-->>SQS: batchItemFailures = [record 2]
    SQS->>SQS: record 2 visible again, redrive after maxReceiveCount
```

## Executable example

The queue a channel is read from, and a client handed in so boto3 is never imported:

```python
from sincpro_framework.infrastructure.aws import aws_client
from sincpro_framework.entrypoints.adapters.queue.sqs import queue_name

assert queue_name("billing.invoice.v1.issued") == "billing-invoice-v1-issued"


class FakeSqs:
    def send_message(self, QueueUrl: str, MessageBody: str) -> dict:
        return {"MessageId": "m-1"}


given = FakeSqs()
assert aws_client("sqs", given=given) is given
```

## Reference

| Name | What it does |
|---|---|
| `SqsBroker(client=None, wait=timedelta(seconds=20), batch=10, queues=None)` | SQS as a queue `Broker`, long polling until `stop()` |
| `queue_name(channel)` | The SQS queue name a channel is read from |
| `batch_handler(sqs, wire, subscriptions)` | A Lambda handler answering `batchItemFailures` (`batch_handler(sqs, gateway.queue_wire, gateway.build())`) |
| `DynamoKeyValue(table, client=None, prefix="")` | The key-value store on a DynamoDB table (`key` partition key, TTL on `expires_at`) |
| `ParameterStore()` / `SecretsManager()` | Settings sources for `$SSM:` and `$SECRET:` |
| `aws_client(service, given=None)` | The given client, or boto3's default |

## What it does not do

- It does not create AWS resources (queues, tables, buckets, IAM); infrastructure code does.
- SQS standard queues deliver at least once and without order; the inbox handles duplicates, and
  ordering needs FIFO queues configured by the project.
- A visibility timeout shorter than the handler's run lets SQS redeliver a message still running;
  set it above the queue wire's `time_limit`.
- Settings read from AWS are read once at build; a changed value needs a rebuild.

[SQS broker](../../sincpro_framework/entrypoints/adapters/queue/sqs.py) ·
[Lambda handler](../../sincpro_framework/entrypoints/adapters/aws_lambda/sqs.py) ·
[DynamoDB store](../../sincpro_framework/data_layer/store/adapters/dynamodb.py) ·
[AWS settings sources](../../sincpro_framework/settings/adapters/aws.py) ·
[SQS tests](../../tests/entrypoints/adapters/queue/test_sqs_broker.py) ·
[Lambda tests](../../tests/entrypoints/adapters/aws_lambda/test_sqs_handler.py) ·
[Brokers](brokers.md) · [Settings](../core/settings.md)
