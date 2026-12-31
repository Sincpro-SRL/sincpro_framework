"""The timeline of a record a module extended: its messages and every event of it, the ones it
recorded before the module took it as much as the ones it recorded since."""

from dataclasses import dataclass

from sincpro_framework import BoundedContext
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import DomainEvent, Entity
from sincpro_framework.plugins.conversations import (
    EntityConversation,
    Message,
    MessageAnswer,
    PostMessage,
    ResponseTimeline,
    Timeline,
)


@dataclass(kw_only=True)
class TicketEvent(DomainEvent):
    name = "tests.plugins.conversations.ticket.v1.event"


@dataclass(kw_only=True)
class TicketAssigned(TicketEvent):
    name = "tests.plugins.conversations.ticket.v1.assigned"
    to: str = ""


@dataclass
class Ticket(Entity):
    title: str = ""

    def assign(self, to: str) -> None:
        self.record(TicketAssigned(to=to))


@dataclass
class WarrantyTicket(Ticket):
    """The ticket of the module that follows a product under warranty."""

    serial_number: str = ""


class ResponsePostedMessage(MessageAnswer[Message]):
    pass


class ResponseTicketTimeline(ResponseTimeline[Message, TicketEvent]):
    pass


class CommandPostTicketMessage(PostMessage[Ticket, ResponsePostedMessage]):
    pass


class QueryTicketTimeline(Timeline[Ticket, ResponseTicketTimeline]):
    pass


def test_the_timeline_tells_what_the_ticket_recorded_before_and_after_the_module_took_it():
    repository = MemoryRepository().extended(Ticket, WarrantyTicket)
    support = BoundedContext("support", log_after_execution=False)
    support.add_dependency("repository", repository)
    support.feature([CommandPostTicketMessage, QueryTicketTimeline])(
        EntityConversation[Ticket]
    )
    ticket = Ticket(title="It does not turn on")
    ticket.assign("ana")
    repository.save(ticket)

    with support.context({"user_id": "ana"}):
        support(CommandPostTicketMessage(id=ticket.id, body="It is under warranty"))
        warranty = repository.extend(repository.get(Ticket, ticket.id), WarrantyTicket)
        warranty.serial_number = "SN-7"
        warranty.assign("bea")
        repository.save(warranty)
        timeline = support(QueryTicketTimeline(id=ticket.id), ResponseTicketTimeline)

    assert [
        one.event.to if isinstance(one.event, TicketAssigned) else "the message"
        for one in timeline.entries
    ] == ["bea", "the message", "ana"]
