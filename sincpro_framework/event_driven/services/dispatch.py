"""`EventDispatch`: hands an event to the buses that hear it — what `Subscriber` delegates to.

    dispatch = EventDispatch([planning, assurance], receipts=None, retain_for=timedelta(days=1))
    dispatch.handle(event)                        →  what each bus that knows it answered
    await AsyncEventDispatch(dispatch).handle(event)

A bus declares nothing here: its registry already says which DTOs it answers, an event is a
DTO, and the dispatch executes the bus with it. `@billing.feature([SomeCommand, SomeEvent])` is
the whole subscription. The async form runs each bus through its own `get_async_bus()`, the
same way a caller that is `async def` runs a command.

**One bus failing never holds the event back from the others.** Every bus that answers the
event is run, and what failed comes out once all of them ran: the error itself when one bus
failed, an `ExceptionGroup` of them when several did. A delivery that failed is delivered
again — by the broker — to every bus that answers it, those that succeeded
included: delivery is at least once, so a handler of an event is idempotent. With `receipts` —
a `KeyValueStore`, shared by the replicas — the ones that succeeded are left out of the
redelivery: only the bus that failed runs again.
"""

import json
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import timedelta
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.ddd.events import DomainEvent

RECEIPT = "subscriber"
"""What a receipt's key starts with: `subscriber:<bounded context>:<event id>`."""


class EventDispatch:
    """Hands an event to every bus, of the ones given, that answers its wire name."""

    def __init__(
        self,
        bounded_contexts: list[BoundedContext],
        receipts: KeyValueStore | None,
        retain_for: timedelta,
    ) -> None:
        """`receipts` stores which bus handled which event, for `retain_for` — longer than a
        redelivery can take — so a redelivery runs again only the buses that failed. Without
        one, every bus that answers the event runs again."""
        self.bounded_contexts = bounded_contexts
        self.receipts = receipts
        self.retain_for = retain_for

    def listeners(self, name: str) -> list[BoundedContext]:
        """The buses that answer this event name, in the order they were given."""
        return [
            bounded_context
            for bounded_context in self.bounded_contexts
            if name in bounded_context.dto_registry
        ]

    def event_type(self, name: str) -> type[DomainEvent] | None:
        """The class an event of that name rebuilds as, or `None` when no bus knows it.

            dispatch.event_type("billing.InvoicePaid")
                ->  planning's InvoicePaid    # the first bus that registered the name
            dispatch.event_type("billing.Unknown")         ->  None
            dispatch.event_type("billing.CommandPay")      ->  None    # not an event

        Context: a name a bus registered for a Command or a Query is no event, passed by.
        """
        for bounded_context in self.bounded_contexts:
            found = bounded_context.dto_registry.get(name)
            if found is not None and issubclass(found, DomainEvent):
                return found
        return None

    def as_known_by(self, bounded_context: BoundedContext, event: DomainEvent) -> DomainEvent:
        """This event as *that* bus declared it — its own class for the same wire name.

        **An event has two identities and only one of them travels.** The wire name crosses a
        process and a bounded context; the Python class cannot, because a context that may not
        import the one that published it declares its own class under the same name. That is
        what `name` is for.

        The bus is chosen by name and then dispatches by class, so handing it the publisher's
        instance asks it for a class it never registered: the event is silently not delivered,
        and in a background worker the refusal is one log line in another process. The registry
        already answers this — it is keyed by name and holds the class this bus knows — so the
        event is rebuilt from it rather than passed through.

        Left alone when the bus declared the very class that was published, which is every
        event that never left its own context.
        """
        declared = bounded_context.dto_registry.get(event.name)
        if declared is None or type(event) is declared:
            return event
        return declared.from_json(json.loads(event.as_json()))

    def heard_already(self, bounded_context: BoundedContext, event: DomainEvent) -> bool:
        """Whether `bounded_context` already handled this event — a redelivery after another bus
        failed."""
        return (
            self.receipts is not None
            and self.receipts.get(f"{RECEIPT}:{bounded_context.name}:{event.id}") is not None
        )

    def save_receipt(self, bounded_context: BoundedContext, event: DomainEvent) -> None:
        """Note that `bounded_context` handled this event, for `retain_for` — nothing without
        `receipts`."""
        if self.receipts is not None:
            self.receipts.set(
                f"{RECEIPT}:{bounded_context.name}:{event.id}", b"1", self.retain_for
            )

    def handle(
        self, event: DomainEvent, carried: Mapping[str, Any] | None = None
    ) -> list[Any]:
        """The event to every bus that answers it, now — but the ones a receipt says already
        did; what each one returned, in order — or, once every bus ran, what failed: the error
        when one did, an `ExceptionGroup` when several did.

        Context: heard in the call that published it, each bus runs in the context in play. An event
        that came from another process brings its own, `carried`: each bus opens its entrance with
        it, so it works for the tenant and the user of whoever published — and, sharing its context
        through the same store, under the very nodes of that execution, read live.

            EventDispatch([planning, assurance], None, timedelta(days=1)).handle(InvoicePaid(…))
                ->  [<planning's answer>, <assurance's answer>]
            # assurance raised  ->  raises that error, after planning ran and saved its receipt
            # both raised  ->  raises ExceptionGroup("billing.InvoicePaid failed in 2 buses")
            # redelivered, planning's receipt stored  ->  only assurance runs again

        1. The buses that answer the event's name, in the order they were given.
        2. For each:
           2.1 one whose receipt says it handled this event already is passed by;
           2.2 it is handed the event as it declared it (`as_known_by`), inside `carried` when
               the message brought it — a failure is noted and the next bus still runs;
           2.3 a bus that answered gets its receipt, its answer collected.
        3. One failure: raised as it is.
        4. Several: raised together, as an `ExceptionGroup`.
        Final: every answer, in the order the buses ran.
        """
        answers: list[Any] = []
        failures: list[Exception] = []
        for bounded_context in self.listeners(event.name):
            if self.heard_already(bounded_context, event):
                continue
            entrance = nullcontext() if carried is None else bounded_context.context(carried)
            try:
                with entrance:
                    answers.append(bounded_context(self.as_known_by(bounded_context, event)))
            except Exception as error:  # noqa: BLE001 - the other buses still hear it
                failures.append(error)
                continue
            self.save_receipt(bounded_context, event)
        if len(failures) == 1:
            raise failures[0]
        if failures:
            raise ExceptionGroup(f"{event.name} failed in {len(failures)} buses", failures)
        return answers


class AsyncEventDispatch:
    """`EventDispatch` for an `async def` caller — each bus through its `get_async_bus()`."""

    def __init__(self, dispatch: EventDispatch) -> None:
        """The async face of `dispatch` — its buses, receipts and rebuilding are reused."""
        self._dispatch = dispatch

    async def handle(self, event: DomainEvent) -> list[Any]:
        """The event to every bus that answers it, each through its async facade — or, once
        every bus ran, what failed: the error when one did, an `ExceptionGroup` when several
        did.

            await AsyncEventDispatch(dispatch).handle(InvoicePaid(…))
                ->  [<planning's answer>, <assurance's answer>]
            # both raised  ->  raises ExceptionGroup("billing.InvoicePaid failed in 2 buses")

        1. The buses that answer the event's name, in the order they were given.
        2. For each:
           2.1 one whose receipt says it handled this event already is passed by;
           2.2 the event rebuilt as the bus declared it (`as_known_by`) — outside the guard,
               so a rebuild that fails stops the whole delivery at once;
           2.3 awaited on the bus's async facade — a failure is noted and the next bus runs;
           2.4 a bus that answered gets its receipt, its answer collected.
        3. One failure: raised as it is.
        4. Several: raised together, as an `ExceptionGroup`.
        Final: every answer, in the order the buses ran.
        """
        answers: list[Any] = []
        failures: list[Exception] = []
        for bounded_context in self._dispatch.listeners(event.name):
            if self._dispatch.heard_already(bounded_context, event):
                continue
            known = self._dispatch.as_known_by(bounded_context, event)
            try:
                answers.append(await bounded_context.get_async_bus()(known))
            except Exception as error:  # noqa: BLE001 - the other buses still hear it
                failures.append(error)
                continue
            self._dispatch.save_receipt(bounded_context, event)
        if len(failures) == 1:
            raise failures[0]
        if failures:
            raise ExceptionGroup(f"{event.name} failed in {len(failures)} buses", failures)
        return answers
