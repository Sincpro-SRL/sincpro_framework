"""What a gateway serves, one line per operation — what a person or an AI reads to know a
project's HTTP without opening OpenAPI:

    routes(api)
    ->  [("GET", "/v1/sales/orders/{id}/messages", "QueryOrderTimeline", "OrderTalk",
          "authenticated", "timeline"), …]

The command `python -m sincpro_framework.entrypoints routes app.http:api` prints it.
"""

from collections.abc import Iterable, Sequence
from typing import Any

from sincpro_framework.common.naming.registered_name import registered_name
from sincpro_framework.introspection.entity_tags import role_of

COLUMNS = ("method", "path", "dto", "handler", "access", "role")
"""What each line says, in order."""


def served(gateways: Any) -> list[tuple[tuple[str, ...], Any]]:
    """Every operation the gateways serve as its line (`COLUMNS`) and the bus that answers it,
    sorted by path then method — what `routes` prints and `service_map` reads."""
    listed: Iterable[Any] = gateways if isinstance(gateways, Sequence) else (gateways,)
    found: list[tuple[tuple[str, ...], Any]] = []
    for gateway in listed:
        addresses = gateway.addresses()
        for resolved in gateway.surface():
            operation = resolved.operation
            reached = addresses[
                registered_name(operation.command, operation.bounded_context.name)
            ]
            line = (
                str(reached.get("method", "")),
                str(reached.get("path", reached.get("name", ""))),
                operation.command.__name__,
                operation.handler.__name__,
                operation.access,
                str(role_of(operation.command)),
            )
            found.append((line, operation.bounded_context))
    return sorted(found, key=lambda one: (one[0][1], one[0][0]))


def routes(gateways: Any) -> list[tuple[str, ...]]:
    """Every operation the gateways serve, sorted by path then method: where a client reaches
    it (`addresses`), the DTO and the handler that answers it, who may call it and what it is
    for its entity. A wire with no path says the name it is called by, in `path`."""
    return [line for line, _ in served(gateways)]


def table(lines: Sequence[tuple[str, ...]]) -> str:
    """The lines as aligned columns under their names."""
    rows = [COLUMNS, *lines]
    widths = [max(len(row[column]) for row in rows) for column in range(len(COLUMNS))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


def problems(gateways: Any) -> list[str]:
    """What each gateway says a reader will not find (`find_problems`), for a gateway that says
    anything."""
    listed: Iterable[Any] = gateways if isinstance(gateways, Sequence) else (gateways,)
    return [
        problem
        for gateway in listed
        if callable(getattr(gateway, "find_problems", None))
        for problem in gateway.find_problems()
    ]
