"""CloudEvents 1.0 in binary mode: the envelope rides in the protocol headers, the body stays the
payload as it is.

    headers = Envelope.headers_for(event, source="urn:svc:sales")     # a producer stamps them
    await broker.publish(event.as_json().encode(), "billing.invoices", headers=headers)

    envelope = Envelope.of(message.headers)                          # the gateway reads them

Context: headers are written with the `ce_` prefix — the Kafka binding's, and a plain header name
FastStream carries unchanged on Kafka, RabbitMQ, Redis and NATS. Reading also accepts `ce-` (the
HTTP binding) and `cloudEvents:` / `cloudEvents_` (the AMQP binding), so a producer that follows
its own broker's binding is understood. A message without an envelope still works: its type is the
`sincpro-event` header, its id the event's own.

It is what travels with a message on every broker — the one place that says it: a queue that
publishes (`FastStreamQueue`, the Amazon queues) stamps `Envelope.headers_for`, the queue wire
reads `Envelope.of`.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import uuid4

from sincpro_framework.common.naming import registered_name
from sincpro_framework.context import (
    ContextKey,
    context_executions,
    context_propagation,
    context_scopes,
)
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.observability import trace_carrier
from sincpro_framework.sincpro_abstractions import (
    DataTransferObject,
    ImmutableDataTransferObject,
)

EVENT_HEADER = "sincpro-event"
"""The event's wire name, so a channel several events share still routes each to its class."""
HEADERS_ATTRIBUTE = "sincpro-headers"
"""The one message attribute the headers travel in on Amazon SNS and SQS, as JSON — written by the
Amazon queues, read by the SQS wire."""
SPEC_VERSION = "1.0"
WRITTEN_PREFIX = "ce_"
READ_PREFIXES = ("ce_", "ce-", "cloudEvents:", "cloudEvents_")
ATTEMPTS_HEADER = "sincpro-attempts"
"""How many times this message was already tried — written by the gateway when it retries by
publishing a copy, read with the broker's own delivery count."""

type Headers = Mapping[str, Any]


class Envelope(ImmutableDataTransferObject):
    """What a message says about itself: which occurrence (`id`), who produced it (`source`),
    what it is (`type`), about which entity (`subject`), when (`time`), and the chain it belongs
    to (`correlationid`, `causationid`) — every field optional, since a message of a producer
    that writes no envelope is still consumed."""

    id: str | None = None
    source: str | None = None
    type: str | None = None
    subject: str | None = None
    time: datetime | None = None
    correlationid: str | None = None
    causationid: str | None = None
    traceparent: str | None = None
    tracestate: str | None = None
    attempts: int = 1
    """This delivery's attempt as the attempts header says — 1 when it says nothing."""

    @staticmethod
    def text_headers(headers: Headers | None) -> dict[str, str]:
        """Every header as text — Kafka hands bytes, the others text.

            Envelope.text_headers({"ce_id": b"e1", "retries": 3, "gone": None})
                ->  {"ce_id": "e1", "retries": "3"}
            Envelope.text_headers(None)   ->  {}

        Context: bytes are read as UTF-8, a byte that is not replaced rather than refused; a
        `None` value is left out.
        """
        found: dict[str, str] = {}
        for name, value in (headers or {}).items():
            if isinstance(value, bytes | bytearray):
                found[str(name)] = bytes(value).decode("utf-8", errors="replace")
            elif value is not None:
                found[str(name)] = str(value)
        return found

    @staticmethod
    def _attribute(headers: Mapping[str, str], name: str) -> str | None:
        """The CloudEvents attribute `name` under the first prefix that has it non-empty.

        Envelope._attribute({"ce-id": "e1"}, "id")              ->  "e1"     (HTTP binding)
        Envelope._attribute({"cloudEvents:id": "e1"}, "id")     ->  "e1"     (AMQP binding)
        Envelope._attribute({}, "id")                           ->  None
        """
        for prefix in READ_PREFIXES:
            value = headers.get(f"{prefix}{name}")
            if value:
                return value
        return None

    @staticmethod
    def _attempts(headers: Mapping[str, str]) -> int:
        """The attempt the `sincpro-attempts` header says, never below 1 — garbage reads as 1, a
        message whose header was mangled is still consumed."""
        try:
            return max(int(headers.get(ATTEMPTS_HEADER, "1")), 1)
        except ValueError:
            return 1

    @classmethod
    def of(cls, headers: Headers | None) -> "Envelope":
        """The envelope in a message's headers; its type falls back to the `sincpro-event`
        header `FastStreamQueue` writes.

            Envelope.of({"ce-id": "e1", "ce-source": "billing", "ce-time": "yesterday",
                         "sincpro-event": "billing.InvoicePaid", "sincpro-attempts": "3"})
                ->  Envelope(id="e1", source="billing", type="billing.InvoicePaid",
                             time=None, attempts=3)
            Envelope.of(None)   ->  Envelope(attempts=1)    # every attribute None

        Context: any CloudEvents binding's prefix is read; a time that is not ISO is `None`
        rather than a refusal — the message is still consumed.
        """
        text = cls.text_headers(headers)
        time = cls._attribute(text, "time")
        try:
            parsed = datetime.fromisoformat(time) if time else None
        except ValueError:
            parsed = None
        return cls(
            id=cls._attribute(text, "id"),
            source=cls._attribute(text, "source"),
            type=cls._attribute(text, "type") or text.get(EVENT_HEADER),
            subject=cls._attribute(text, "subject"),
            time=parsed,
            correlationid=cls._attribute(text, "correlationid"),
            causationid=cls._attribute(text, "causationid"),
            traceparent=text.get("traceparent") or cls._attribute(text, "traceparent"),
            tracestate=text.get("tracestate") or cls._attribute(text, "tracestate"),
            attempts=cls._attempts(text),
        )

    def carried_context(self, headers: Mapping[str, str]) -> dict[str, Any]:
        """What the message hands the context of whoever hears it, read from its `headers` — so the
        execution knows whose it is, and every signal of it says so.

            Envelope(correlationid="c-1", causationid="e-7").carried_context(
                {"sincpro-context": '{"tenant_id": "acme"}'})
            ->  {"tenant_id": "acme", "correlation_id": "c-1", "causation_id": "e-7"}

        1. The context the producer's execution carried (`baggage`, `sincpro-context`, the
           identity) — the tenant among it, as every wire carries it.
        Final: the envelope's chain over it: `correlationid`, `causationid`.
        """
        carried: dict[str, Any] = context_propagation.extract(headers)
        if self.correlationid:
            carried[ContextKey.CORRELATION_ID] = self.correlationid
        if self.causationid:
            carried[ContextKey.CAUSATION_ID] = self.causationid
        return carried

    def carrier(self) -> dict[str, str]:
        """The W3C trace headers, for `within_trace`."""
        found = {"traceparent": self.traceparent, "tracestate": self.tracestate}
        return {name: value for name, value in found.items() if value}

    def as_headers(self) -> dict[str, str]:
        """Binary mode: each attribute as a `ce_` header, the trace as W3C headers.

            Envelope(id="e1", type="billing.InvoicePaid", traceparent="00-ab-01").as_headers()
                ->  {"ce_specversion": "1.0", "ce_id": "e1", "ce_type": "billing.InvoicePaid",
                     "traceparent": "00-ab-01"}

        An attribute that is empty is left out; `attempts` is never written — the gateway
        writes its own header when it retries.
        """
        headers = {f"{WRITTEN_PREFIX}specversion": SPEC_VERSION}
        attributes = {
            "id": self.id,
            "source": self.source,
            "type": self.type,
            "subject": self.subject,
            "time": None if self.time is None else self.time.isoformat(),
            "correlationid": self.correlationid,
            "causationid": self.causationid,
        }
        for name, value in attributes.items():
            if value:
                headers[f"{WRITTEN_PREFIX}{name}"] = value
        headers.update(self.carrier())
        return headers

    @classmethod
    def headers_for(
        cls,
        message: DomainEvent | DataTransferObject | None = None,
        source: str = "",
        type: str | None = None,
        id: str | None = None,
        subject: str | None = None,
        bounded_context: str = "",
    ) -> dict[str, str]:
        """The headers a producer publishes a message with — what the gateway checks
        `producers=` against (`source`) and keys the inbox by (`source` + `id`).

            Envelope.headers_for(InvoicePaid(id="e1", entity_id="F-7", …), source="billing")
                ->  {"ce_specversion": "1.0", "ce_id": "e1", "ce_source": "billing",
                     "ce_type": "billing.InvoicePaid", "ce_subject": "F-7", "ce_time": "2026-…",
                     "traceparent": "00-…", "sincpro-context": "…",
                     "sincpro-event": "billing.InvoicePaid"}
            Envelope.headers_for(CommandPay(…), source="sales", bounded_context="billing")
                ->  {…, "ce_id": "<fresh hex>", "ce_type": "billing.CommandPay", …}

        1. A DomainEvent gives its own id, wire name, entity, time and chain.
        2. A Command gives its identity in `bounded_context` — the one that answers it — as the
           type (`registered_name`), and a fresh id — publish the same headers again when
           retrying, so the inbox recognises the retry — and the chain of the execution sending
           it: caused by it, in its flow.
        3. Final: the running trace, the execution's context (`sincpro-context`), and the
           `sincpro-event` header for a DomainEvent, so `subscribe()` routes it as well.
        """
        if isinstance(message, DomainEvent):
            envelope = cls(
                id=id or message.id,
                source=source,
                type=type or message.name,
                subject=subject or message.entity_id or None,
                time=message.created_at,
                correlationid=message.correlation_id,
                causationid=message.causation_id,
            )
        else:
            chain = context_executions.handed_on({})
            envelope = cls(
                id=id or uuid4().hex,
                source=source,
                type=type
                or (
                    None
                    if message is None
                    else registered_name(message.__class__, bounded_context)
                ),
                subject=subject,
                correlationid=chain.get(ContextKey.CORRELATION_ID),
                causationid=chain.get(ContextKey.CAUSATION_ID),
            )
        carrier = trace_carrier()
        envelope = envelope.model_copy(
            update={
                "traceparent": carrier.get("traceparent"),
                "tracestate": carrier.get("tracestate"),
            }
        )
        headers = envelope.as_headers()
        flow = context_scopes.flow()
        # A fact that names its tenant goes out as that tenant's, whatever flow publishes it —
        # forwarded later from its table, or written by a support session working in another.
        tenant = getattr(message, ContextKey.TENANT_ID, None)
        if tenant:
            flow = {
                **{key: value for key, value in flow.items() if key != ContextKey.TENANT_IDS},
                ContextKey.TENANT_ID: tenant,
            }
        headers = {**context_propagation.inject(flow), **headers}
        if isinstance(message, DomainEvent):
            headers[EVENT_HEADER] = message.name
        return headers
