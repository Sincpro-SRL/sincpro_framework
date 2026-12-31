"""An execution a calling service asked for, run on the bounded context it named — what both
Open Hosts call, whatever wire the call arrived by (`entrypoint.grpc`, `entrypoint.http`).
"""

import dataclasses
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from sincpro_framework.common.naming import registered_name
from sincpro_framework.context import EntrypointKind
from sincpro_framework.observability.tracing.propagation import within_trace
from sincpro_framework.plugins.auth import security
from sincpro_framework.remote_execution.domain import exceptions
from sincpro_framework.remote_execution.domain.payload import Payload

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.plugins.auth import Credentials


def _answer_type(answer: Any, bounded_context: str) -> str:
    """The identity of what answered — a DTO or a dataclass; nothing for a plain value."""
    if isinstance(answer, BaseModel) or (
        dataclasses.is_dataclass(answer) and not isinstance(answer, type)
    ):
        return registered_name(type(answer), bounded_context)
    return ""


def execute_hosted(
    bounded_contexts: "Mapping[str, BoundedContext]",
    name: str,
    body: bytes,
    carrier: Mapping[str, str],
    credentials: "Credentials | None" = None,
) -> bytes:
    """The execution a caller asked for, on the bounded context it named, answered as a message.

        execute_hosted({"billing": billing}, "billing",
                       b'{"type":"billing.CommandPay","data":{"amount":10}}', {}, None)
        ->  b'{"type":"billing.ResponsePay","data":{"paid":true}}'
        execute_hosted({"billing": billing}, "sales", body, {}, None)
        ->  BoundedContextNotHosted: this service does not host 'sales' — it hosts billing

    1. The bounded context, by `name` — `BoundedContextNotHosted` when this service does not host
       it.
    2. The message read; the DTO by its identity in it — `UnknownDTOToExecute` when it answers
       none of it here — rebuilt from its values: `DTODoesNotFit` naming
       the fields when they do not fit it.
    3. Final: executed here, inside the caller's request context and trace, as whoever
       `credentials` say the call acts for — by its own `AccessControl`, never by what
       the request context claims; the answer written as a message.
    """
    bounded_context = bounded_contexts.get(name)
    if bounded_context is None:
        raise exceptions.BoundedContextNotHosted(
            f"this service does not host {name!r} — it hosts "
            f"{', '.join(sorted(bounded_contexts)) or 'none'}"
        )
    message = Payload.from_json(body)
    try:
        value = bounded_context.map_to_dto_or_event(message.type, message.data)
    except exceptions.UnknownDTOToExecute:
        raise exceptions.UnknownDTOToExecute(
            f"{name} does not answer {message.type!r} in this service"
        ) from None
    except ValidationError as error:
        raise exceptions.DTODoesNotFit(f"{message.type} sent to {name}", error) from None
    with (
        within_trace(carrier),
        bounded_context.context(message.full_context(), kind=EntrypointKind.REMOTE),
        security.authenticated_as(bounded_context, credentials),
    ):
        answer = bounded_context(value)
    return Payload(type=_answer_type(answer, name), data=answer).as_json()
