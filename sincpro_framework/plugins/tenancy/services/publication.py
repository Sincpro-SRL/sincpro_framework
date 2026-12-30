"""Handing a tenancy event to the publisher `Tenancy` was given — stamped with who did it and the
flow it belongs to, and never undoing what was already written.

    publish(publisher, TenantStatusChanged(entity_id="newco", previous=..., status=...))
"""

import dataclasses

from sincpro_framework.context import ContextKey, context_executions, use_context
from sincpro_framework.plugins.tenancy.domain.events import EventPublisher, TenancyEvent
from sincpro_framework.sincpro_logger import logger


def publish(publisher: EventPublisher | None, event: TenancyEvent) -> None:
    """Publish `event` — nothing without a publisher.

    Context: who did it is the context's `user_id` — the subject auth verified, when auth guards
    the bus. The change it tells of is already written, so a publisher that fails is logged with
    the whole event — an audit can be replayed from the log — and never raised over it: an
    error would tell the caller it did not happen.
    """
    if publisher is None:
        return
    actor = event.actor or use_context().get(ContextKey.USER_ID)
    stamped = dataclasses.replace(event, actor=actor, **context_executions.chain_for(event))
    try:
        publisher.publish(stamped)
    except Exception as failed:  # noqa: BLE001 - written already; the log holds the event
        logger.error(
            f"{stamped.name} was not published: {failed!r}", published=stamped.as_json()
        )
