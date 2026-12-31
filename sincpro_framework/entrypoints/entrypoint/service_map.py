"""What a service is, in one reading — for an audit, a person or an AI: every operation it serves and
where it runs, every event each bounded context hears, and who hears every execution of the
process.

    service_map([api, billing, audit])
    ->  operations
        method  path                 dto                 handler       access         role  runs
        POST    /v1/billing/invoices CommandIssueInvoice IssueInvoice  authenticated        here
        ...
        events heard
        event                      context  handler
        billing.invoice.v1.paid    audit    RecordPayment
        process listeners
        completions  app.audit.record_every_completion

The command `python -m sincpro_framework.entrypoints map app.http:everything` prints it.
`everything` names gateways and buses, alone or in a list: the gateways say what is served, every
bus — theirs and the ones named — what it hears.
"""

from collections.abc import Sequence
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.bus_pipeline.incomes.listeners import start_listeners
from sincpro_framework.bus_pipeline.outcomes.listeners import (
    completion_listeners,
    failure_listeners,
)
from sincpro_framework.common.naming import qualified_name
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.entrypoints.entrypoint import route_table


def _aligned(header: tuple[str, ...], lines: Sequence[tuple[str, ...]]) -> str:
    """`lines` as columns under `header`, each as wide as its widest cell."""
    rows = [header, *lines]
    widths = [max(len(row[column]) for row in rows) for column in range(len(header))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


def service_map(targets: Any) -> str:
    """The service's map as text, in three sections.

    1. The gateways and the buses among `targets` — one, or a list mixing both — and every bus
       a gateway was given, whether it exposes anything or not: each bus once, by identity, so
       two buses of one name both say what they hear.
    2. Operations: what `routes` prints, and where each runs as its bus dispatches it — `here`,
       or the address of the service hosting its bounded context (`is_reference`).
    3. Events heard: every `DomainEvent` a bus handles, by its name — a bus that only listens
       included.
    4. Final — process listeners: who hears every start, completion and failure of every bus of
       the process, registered where no bus shows them; `none` when nobody does.
    """
    listed = list(targets) if isinstance(targets, Sequence) else [targets]
    gateways = [one for one in listed if not isinstance(one, BoundedContext)]
    bounded_contexts = {id(one): one for one in listed if isinstance(one, BoundedContext)}
    for gateway in gateways:
        for bounded_context in gateway.bounded_contexts():
            bounded_contexts.setdefault(id(bounded_context), bounded_context)
    operations = [
        (
            *line,
            (
                f"hosted at {bounded_context.hosted_at}"
                if bounded_context.is_reference
                else "here"
            ),
        )
        for line, bounded_context in route_table.served(gateways)
    ]
    heard = sorted(
        (dto.name, bounded_context.name, handler.__name__)
        for bounded_context in bounded_contexts.values()
        for dto, handler in bounded_context.handlers().items()
        if isinstance(dto, type) and issubclass(dto, DomainEvent)
    )
    listening = [
        (kind, qualified_name(one))
        for kind, listeners in (
            ("starts", start_listeners),
            ("completions", completion_listeners),
            ("failures", failure_listeners),
        )
        for one, _ in listeners.listening()
    ]
    return "\n\n".join(
        [
            "operations\n" + _aligned((*route_table.COLUMNS, "runs"), operations),
            "events heard\n" + _aligned(("event", "bounded context", "handler"), heard),
            "process listeners\n"
            + (_aligned(("kind", "listener"), listening) if listening else "none"),
        ]
    )
