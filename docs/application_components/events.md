# Domain events and integration delivery

A domain event says that a business fact occurred. An execution signal says how a handler
ran. A notice says that a client should reread a view. A broker delivery represents an
attempt to hand a message to a receiver. Keeping those lifecycles distinct makes failure
and recovery explicit.

<a id="record-and-publish"></a>

## Record and publish

1. The aggregate records a fact while carrying out an operation. The event can carry
   its identity and a correlation and cause from the execution.
2. The configured repository and event mapping determine which facts are persisted and
   whether they share the aggregate's unit of work.
3. `PublishOnCommit` hands selected facts to its publisher after the transaction succeeds.
   Rollback drops the registered handoff. This preserves the commit boundary.
4. When the associated events are persisted, a scheduled call to `redeliver` can reread
   unstamped eligible events and publish them again. A process can stop after handing a
   message off and before recording success. The consumer must handle that duplicate.

When state is persisted beside an event table, a query reads the current model. In an
event-sourced design, the event stream is the source from which the aggregate is restored.
Choose how each model is stored and tested with [persistence](../core/persistence/README.md).

<a id="select-delivery"></a>

## Select the delivery mechanism

| Mechanism | What you can rely on |
|---|---|
| Execution income or outcome | Observation at a stage of a call. This is process-local signaling, without durable delivery. |
| In-process sync or background queue | Execution or deferred handoff under that process's lifecycle. Restart recovery depends on configured persistence. |
| Persisted facts with post-commit publication and redelivery | The store can retain a record for retry. Publication and its acknowledgement can still be separated by a failure. |
| Durable broker and queue gateway | Delivery and settlement depend on the broker; idempotency or an inbox handles supported repeated arrivals. |
| Change notice | The client has a topic to reread. A notice alone is not a new copy of the business record. |

Publish the event types other services are intended to depend on. Preserve their identity
and treat payload changes as contract changes. Verify process loss before publication, loss of
acknowledgement after an accepted message, duplicate handling and broker recovery separately.

## Recover a missed or repeated handoff

Trace one event using the persisted fact ID and the consumer's delivery identity. Check the
repository transaction first. If the transaction rolled back, establish whether the event row
was persisted before looking at the broker. If it committed, determine whether the publication
is outstanding, accepted by the broker, or accepted without the local success stamp.

When replaying a persisted fact, keep its event identity stable. At the consumer, distinguish
an already applied event from an outstanding attempt. Verify that an inbox or idempotency
record shares the durability and recovery guarantees required by the business effect. A
deduplicated invocation by itself does not prove a second external system applied only one
effect.

[Publication and recovery implementation](../../sincpro_framework/ddd/repositories/publication.py) ·
[Queue settlement tests](../../tests/entrypoints/adapters/queue/test_queue_settlement.py) ·
[Brokers](brokers.md) · [Queue surface](../entrypoints/queue.md)

## Recover a missed publication

An operator investigating a backlog can call `PublishOnCommit.redeliver(repository, event_class, older_than=..., limit=...)`. It selects unstamped events older than the cutoff and returns the number handed to the publisher. The count describes publication, not downstream processing. See the [implementation](../../sincpro_framework/ddd/repositories/publication.py) and [publication tests](../../tests/ddd/repositories/test_publish_on_commit.py).

## Coordinate multiple recovery workers

```mermaid
sequenceDiagram
    participant DB as Repository
    participant W as Publication worker
    participant B as Broker
    DB->>W: Committed event eligible for handoff
    W->>B: Publish with stable event identity
    B-->>W: Accepted
    W->>DB: Stamp delivery outcome
```

A failure after acceptance but before the success stamp leaves a duplicate-delivery
window. The transactional outbox pattern keeps a durable publishing obligation with the
business write when both use the same transaction. The relay and broker still finish
separately. On transactional repositories, redelivery requests row locks with skip-locked
selection; concurrent workers can claim different rows. The worker records `handed_at`
and skips recent handoffs inside the age window. Set `max_attempts` to park exhausted
events for investigation. Preserve the event ID when resubmitting.
[Recovery tests](../../tests/ddd/repositories/test_publish_on_commit.py)

## Proposed work

The proposal would expose inspection and resubmission of stuck publications through the bus. [Issue #211](https://github.com/Sincpro-SRL/sincpro_framework/issues/211)
