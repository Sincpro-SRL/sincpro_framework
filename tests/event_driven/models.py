"""What the event tests are written against: two events, two commands, an aggregate, and the
bounded contexts that react to them.

Each context is built by a function that takes the list it reports into, so a fixture can hand
out fresh instances per test and a worker process can build its own. A bus that must cross a
process boundary is built by a picklable callable, `ReportingSubscriber`, because a bus itself
does not cross.
"""

import multiprocessing
from dataclasses import dataclass

from sqlalchemy import MetaData

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.data_layer.orm import Database, template_table
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.key_value import DatabaseKeyValue
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.event_driven import (
    Subscriber,
)


@dataclass(kw_only=True)
class TicketClosed(DomainEvent):
    reason: str


@dataclass(kw_only=True)
class NobodyListens(DomainEvent):
    pass


class CommandNotify(DataTransferObject):
    text: str


class ResponseNotify(DataTransferObject):
    sent: str


class CommandAudit(DataTransferObject):
    text: str


class ResponseAudit(DataTransferObject):
    logged: str


@dataclass
class Ticket(Entity):
    title: str = ""
    closed: bool = False

    def close(self, reason: str) -> None:
        self.closed = True
        self.record(TicketClosed(reason=reason))


def context_table(url: str) -> DatabaseKeyValue:
    """The store two processes share: a table of the database at `url`, made when it is not there."""
    database, tables = Database(url), MetaData()
    entries = template_table.key_value_table("shared_context", tables)
    tables.create_all(database.engine)
    return DatabaseKeyValue(database, entries)


def notifying_bus(heard: list, name: str = "support") -> BoundedContext:
    """A bounded context whose Feature takes a Command AND the event — the list registration
    the framework already has, `@bus.feature([CommandNotify, TicketClosed])`."""
    bus = BoundedContext(name, log_after_execution=False)
    bus.add_dependency("heard", heard)

    @bus.feature([CommandNotify, TicketClosed])
    class Notify(Feature):
        heard: list

        def execute(self, dto: CommandNotify | TicketClosed) -> ResponseNotify:
            text = dto.text if isinstance(dto, CommandNotify) else dto.reason
            self.heard.append(text)
            return ResponseNotify(sent=text)

    return bus


def auditing_bus(heard: list, name: str = "audit") -> BoundedContext:
    """A second bounded context: an ApplicationService registered for a Command AND the event."""
    bus = BoundedContext(name, log_after_execution=False)
    bus.add_dependency("heard", heard)

    @bus.app_service([CommandAudit, TicketClosed])
    class Audit(ApplicationService):
        heard: list

        def execute(self, dto: CommandAudit | TicketClosed) -> ResponseAudit:
            text = dto.text if isinstance(dto, CommandAudit) else f"audited {dto.reason}"
            self.heard.append(text)
            return ResponseAudit(logged=text)

    return bus


def failing_bus(name: str = "failing") -> BoundedContext:
    """A context whose Feature raises on the event, to see the failure reach the publisher."""
    bus = BoundedContext(name, log_after_execution=False)

    @bus.feature(TicketClosed)
    class Fail(Feature):
        def execute(self, dto: TicketClosed) -> None:
            raise RuntimeError("down")

    return bus


class FragileSubscriber:
    """A worker whose second bus raises on every event: the first one must still report every
    event, so the worker is proven to survive a failing subscriber."""

    def __init__(self, answers: "multiprocessing.Queue") -> None:
        self.answers = answers

    def __call__(self) -> Subscriber:
        answers = self.answers
        reporting = BoundedContext("worker-reporting", log_after_execution=False)

        @reporting.feature(TicketClosed)
        class Report(Feature):
            def execute(self, dto: TicketClosed) -> None:
                answers.put(dto.reason)

        return Subscriber(reporting, failing_bus("worker-failing"))


class ContextSubscriber:
    """A worker that answers whose work each event is: what its execution knows of who published."""

    def __init__(self, answers: "multiprocessing.Queue") -> None:
        self.answers = answers

    def __call__(self) -> Subscriber:
        answers = self.answers
        listening = BoundedContext("worker-context", log_after_execution=False)

        @listening.feature(TicketClosed)
        class SayWhose(Feature):
            def execute(self, dto: TicketClosed) -> None:
                execution = self.context.execution
                assert execution is not None
                answers.put(
                    {
                        "tenant_id": self.context.get("tenant_id"),
                        "user_id": self.context.get("user_id"),
                        "correlation_id": execution.correlation_id,
                        "causation_id": execution.causation_id,
                    }
                )

        return Subscriber(listening)


class SharedContextSubscriber:
    """A worker that shares its context with the publisher through one store, a table: it reads what
    was written on the publisher's context once it is told to."""

    def __init__(
        self, url: str, told: "multiprocessing.Queue", answers: "multiprocessing.Queue"
    ) -> None:
        self.url = url
        self.told = told
        self.answers = answers

    def __call__(self) -> Subscriber:
        told, answers = self.told, self.answers
        listening = BoundedContext("worker-shared-context", log_after_execution=False)
        listening.store_context_in(context_table(self.url))

        @listening.feature(TicketClosed)
        class ReadLate(Feature):
            def execute(self, dto: TicketClosed) -> None:
                told.get(timeout=30)
                answers.put((self.context.get("tenant_id"), self.context.get("approved_by")))

        return Subscriber(listening)


class ReportingSubscriber:
    """A picklable `build_subscriber` for a `BackgroundQueue`: it carries the answers queue into
    the worker and builds there two buses — a Feature on one, an ApplicationService on the
    other, both registered for the same event beside a command of their own."""

    def __init__(self, answers: "multiprocessing.Queue") -> None:
        self.answers = answers

    def __call__(self) -> Subscriber:
        answers = self.answers
        first = BoundedContext("worker-feature", log_after_execution=False)
        second = BoundedContext("worker-app-service", log_after_execution=False)

        @first.feature([CommandNotify, TicketClosed])
        class Report(Feature):
            def execute(self, dto: CommandNotify | TicketClosed) -> None:
                answers.put(
                    ("feature", dto.reason if isinstance(dto, TicketClosed) else dto.text)
                )

        @second.app_service([CommandAudit, TicketClosed])
        class Audit(ApplicationService):
            def execute(self, dto: CommandAudit | TicketClosed) -> None:
                answers.put(
                    ("app_service", dto.reason if isinstance(dto, TicketClosed) else dto.text)
                )

        return Subscriber(first, second)
