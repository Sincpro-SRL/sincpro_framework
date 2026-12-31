"""What an exposure declares that its use case contradicts: a path that names a field the Command does
not have, a `GET` that writes, a consumer with no channel. A gateway refuses all of it at once, before
anything is served.
"""

import dataclasses
import re
from datetime import date
from typing import Any

from pydantic import BaseModel

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.data_layer.caching.services.idempotency import Idempotency
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.entrypoints.domain.bindings import (
    Binding,
    HttpMethod,
    McpBinding,
    QueueBinding,
    QueueKind,
    RestBinding,
    RpcBinding,
)
from sincpro_framework.introspection import inspector
from sincpro_framework.introspection.entity_tags import only_reads

TEMPLATE_FIELD = re.compile(r"\{([^{}]+)\}")


def _fields_of(cls: Any) -> set[str] | None:
    """A DTO's, a dataclass's field names — `None` for what has no fields (a list, a scalar)."""
    if isinstance(cls, type) and issubclass(cls, BaseModel):
        return set(cls.model_fields)
    if isinstance(cls, type) and dataclasses.is_dataclass(cls):
        return {one.name for one in dataclasses.fields(cls)}
    return None


def _required_fields_of(cls: type) -> set[str]:
    """A DTO's fields with no default — empty for what is not a Pydantic model."""
    if isinstance(cls, type) and issubclass(cls, BaseModel):
        return {name for name, info in cls.model_fields.items() if info.is_required()}
    return set()


def _rest_problems(
    where: str, command: type, response: Any, binding: RestBinding
) -> list[str]:
    """What a REST binding claims that its Command and its answer contradict.

    Context: HTTP has rules a route can break silently — a path naming a field the Command
    does not have never fills it, a `GET` that writes is cached by a proxy, a 204 with a body
    is cut. They are refused before anything is served.

        _rest_problems("CommandIssue (rest)", CommandIssue, None,
                       RestBinding(method="GET", path="/invoices/{id}"))
        ->  ["…: path /invoices/{id} names {id}, which is not a field of CommandIssue — …",
             "…: GET on a Command that writes — a read says so by its base, ReadOnly …"]

    1. Every `{field}` of the path is a field of the Command.
    2. Every `{field}` of `location` is a field of what it answers.
    3. `GET` only on what only reads (`only_reads`): a `ReadOnly` (a `Query` is one), or a
       framework read.
    4. `DELETE` or a 204 answers nothing.
    5. `PATCH` changes a part: no field is required outside the path.
    Final: every problem found, said at once.
    """
    problems: list[str] = []
    fields = _fields_of(command) or set()
    in_path = TEMPLATE_FIELD.findall(binding.path or "")
    for name in in_path:
        if name not in fields:
            problems.append(
                f"{where}: path {binding.path} names {{{name}}}, which is not a field of "
                f"{command.__name__} — it has {', '.join(sorted(fields)) or 'none'}"
            )
    answered = _fields_of(response)
    for name in TEMPLATE_FIELD.findall(binding.location or ""):
        if answered is None or name not in answered:
            problems.append(
                f"{where}: location {binding.location} names {{{name}}}, which is not a field "
                f"of what it answers ({getattr(response, "__name__", str(response))})"
            )
    if binding.method == HttpMethod.GET and not only_reads(command):
        problems.append(
            f"{where}: GET on a Command that writes — a read says so by its base, ReadOnly "
            f"(class {command.__name__}(ReadOnly)); a Query is one, and so are the framework's "
            f"reads (Get, GetMany, LiteralSearch, PreviewEntity)"
        )
    answers_no_body = binding.method == HttpMethod.DELETE or binding.status == 204
    if answers_no_body and response not in (None, type(None)):
        problems.append(
            f"{where}: DELETE / 204 answers no body, but execute answers "
            f"{getattr(response, "__name__", str(response))} — answer None"
        )
    if binding.method == HttpMethod.PATCH:
        required = _required_fields_of(command) - set(in_path)
        if required:
            problems.append(
                f"{where}: PATCH changes part of a resource — make "
                f"{', '.join(sorted(required))} optional"
            )
    return problems


def binding_problems(
    command: type, response: Any, binding: Binding, today: date
) -> list[str]:
    """What a binding claims that the facts of its use case contradict — the same whatever wire
    builds it.

    1. A deprecation whose sunset is past: the binding must be removed.
    2. By wire — REST its HTTP rules; MCP a `read_only` that contradicts the Command's kind;
       JSON-RPC a name in the reserved `rpc.` space; the queue a DomainEvent consumed, a
       Command heard, or a consumer with no channel.
    Final: every problem found, each naming the Command and the wire.
    """
    where = f"{command.__name__} ({binding.wire})"
    problems: list[str] = []
    deprecation = binding.deprecated
    if deprecation is not None and deprecation.sunset is not None:
        if deprecation.sunset < today:
            problems.append(
                f"{where}: its sunset {deprecation.sunset} is past — remove the binding"
            )
    reads = only_reads(command)
    if isinstance(binding, RestBinding):
        problems += _rest_problems(where, command, response, binding)
    elif isinstance(binding, McpBinding):
        if binding.read_only is True and not reads:
            problems.append(f"{where}: read_only=True on a Command that writes")
        if binding.read_only is False and reads:
            problems.append(f"{where}: read_only=False on a read — it only reads")
    elif isinstance(binding, RpcBinding):
        if binding.name is not None and binding.name.startswith("rpc."):
            problems.append(f"{where}: {binding.name} — the rpc. prefix is reserved")
    elif isinstance(binding, QueueBinding):
        is_event = isinstance(command, type) and issubclass(command, DomainEvent)
        if binding.kind == QueueKind.CONSUMES and is_event:
            problems.append(
                f"{where}: consumes a DomainEvent — an event is heard: queue.hears"
            )
        if binding.kind == QueueKind.CONSUMES and not binding.channel:
            problems.append(f"{where}: consumes from no channel — name its channel")
        if binding.kind == QueueKind.HEARS and not is_event:
            problems.append(
                f"{where}: hears a Command — a Command is consumed: queue.consumes(channel)"
            )
    return problems


def stage_problems(command: type, handler: type) -> list[str]:
    """The combinations of stages that are refused: `@idempotency.once` on a read — a
    `Query`, or a framework read (`only_reads`) — runs nothing twice, since a read changes
    nothing. A caching stage on a write joins here once it exists — today it does not."""
    if Idempotency.declared_by(handler) and only_reads(command):
        return [
            f"{command.__name__}: @idempotency.once on a read — a read changes nothing, there "
            "is nothing to run once"
        ]
    return []


def responses_of(bounded_context: BoundedContext) -> dict[type, Any]:
    """What each handler of `bounded_context` declares it answers, by Command — excluded and
    internal ones included, since their declarations are validated too."""
    described = {
        **inspector.features(bounded_context),
        **inspector.app_services(bounded_context),
    }
    return {metadata.dto: metadata.response for metadata in described.values()}
