"""A conversation in a service that isolates tenants: nothing is baked in — the context's own
classes carry `tenant_id` (`TenantOwnedMixin`), the tables a tenant column, and tenancy does the
rest. Each message, follower, notification and summary is stamped with the tenant it was written
in — the subscriber's rows with the tenant of the event's context — and one person who works in
two companies reads each company's inbox and list apart."""

from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import Column, Text
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.orm import (
    Repository,
    map_aggregates,
    map_events,
    template_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.tenancy import (
    tenant_columns,
)
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.criteria import Criteria, Sort
from sincpro_framework.ddd.events import DeliverableEventMixin
from sincpro_framework.ddd.exceptions import AggregateNotFound
from sincpro_framework.plugins.conversations import (
    ConversationEvents,
    ConversationList,
    ConversationListing,
    ConversationSummary,
    EntityConversation,
    Inbox,
    Message,
    MessageAnswer,
    MessageEvent,
    Notification,
    NotificationInbox,
    PostMessage,
    ReadMarker,
    ResponseConversations,
    ResponseInbox,
    ResponseTimeline,
    Subscription,
    Timeline,
)
from sincpro_framework.plugins.conversations.adapters.tables import (
    message_event_table,
    message_table,
    notification_table,
    read_marker_table,
    subscription_table,
    summary_table,
)
from sincpro_framework.plugins.tenancy import Tenancy, TenantOwnedMixin
from tests.data_layer.orm.engines import fresh


@dataclass(kw_only=True)
class Ticket(TenantOwnedMixin, Entity):
    title: str = ""


@dataclass(kw_only=True)
class DeskMessageEvent(TenantOwnedMixin, DeliverableEventMixin, MessageEvent):
    name = "tests.plugins.conversations.desk.v1.message"


@dataclass(kw_only=True)
class DeskMessage(TenantOwnedMixin, Message):
    event_class = DeskMessageEvent


@dataclass(kw_only=True)
class DeskSubscription(TenantOwnedMixin, Subscription):
    pass


@dataclass(kw_only=True)
class DeskNotification(TenantOwnedMixin, Notification):
    pass


@dataclass(kw_only=True)
class DeskSummary(TenantOwnedMixin, ConversationSummary):
    pass


@dataclass(kw_only=True)
class DeskReadMarker(TenantOwnedMixin, ReadMarker):
    pass


desk_registry = registry()
desk = desk_registry.metadata
map_aggregates(
    desk_registry,
    {
        Ticket: template_table.entity_table(
            "dk_tickets", desk, Column("title", Text), *tenant_columns()
        ),
        DeskMessage: message_table("dk_messages", desk, *tenant_columns()),
        DeskSubscription: subscription_table("dk_subscriptions", desk, *tenant_columns()),
        DeskNotification: notification_table("dk_notifications", desk, *tenant_columns()),
        DeskSummary: summary_table("dk_summaries", desk, *tenant_columns()),
        DeskReadMarker: read_marker_table("dk_read_markers", desk, *tenant_columns()),
    },
)
map_events(
    desk_registry,
    DeskMessageEvent,
    message_event_table("dk_message_events", desk, *tenant_columns()),
)


class ResponseDeskMessage(MessageAnswer[DeskMessage]):
    pass


class ResponseTicketTimeline(ResponseTimeline[DeskMessage, None]):
    pass


class CommandPostTicketMessage(PostMessage[Ticket, ResponseDeskMessage]):
    pass


class QueryTicketTimeline(Timeline[Ticket, ResponseTicketTimeline]):
    pass


class ResponseDeskInbox(ResponseInbox[DeskNotification]):
    pass


class QueryDeskInbox(Inbox[ResponseDeskInbox]):
    pass


class ResponseDeskConversations(ResponseConversations[DeskSummary]):
    pass


class QueryDeskConversations(ConversationList[ResponseDeskConversations]):
    pass


ANA_AT_ACME = {"user_id": "ana", "tenant_id": "acme"}
ANA_AT_GLOBEX = {"user_id": "ana", "tenant_id": "globex"}
LUIS_AT_ACME = {"user_id": "luis", "tenant_id": "acme"}
EVA_AT_GLOBEX = {"user_id": "eva", "tenant_id": "globex"}


def _desk(repository: Repository) -> UseFramework:
    bus = UseFramework("desk", log_after_execution=False)
    bus.add_dependency("repository", repository)

    @bus.feature([CommandPostTicketMessage, QueryTicketTimeline])
    class TicketConversation(EntityConversation[Ticket]):
        notification_class = DeskNotification

    @bus.feature([DeskMessageEvent])
    class DeskEvents(ConversationEvents):
        subscription_class = DeskSubscription
        notification_class = DeskNotification
        summary_class = DeskSummary
        message_class = DeskMessage

    @bus.feature([QueryDeskInbox])
    class DeskInbox(NotificationInbox):
        notification_class = DeskNotification

    @bus.feature([QueryDeskConversations])
    class DeskConversations(ConversationListing):
        summary_class = DeskSummary
        subscription_class = DeskSubscription
        notification_class = DeskNotification
        marker_class = DeskReadMarker

    tenancy = Tenancy()
    for partitioned in (
        Ticket,
        DeskMessage,
        DeskMessageEvent,
        DeskSubscription,
        DeskNotification,
        DeskSummary,
        DeskReadMarker,
    ):
        tenancy.discriminator(partitioned)
    tenancy.on(bus)
    return bus


def _delivered(bus: UseFramework, repository: Repository) -> None:
    """Each event handed to the subscriber in the context it was written in — its tenant, its
    actor —, what `publish_on_commit` does in the process the post ran in, and a broker with
    `QueueOptions(trust_context=True)`."""
    for one in repository.fetch_all(DeskMessageEvent, Criteria(order=Sort.parse("id"))):
        with bus.context({"tenant_id": one.tenant_id, "user_id": one.actor}):
            bus(one)


def test_two_companies_talk_apart_and_one_person_reads_each_company_s_inbox_apart(tmp_path):
    repository = Repository(fresh(f"sqlite:///{tmp_path / 'desk.db'}", desk))
    bus = _desk(repository)
    acme = Ticket(title="Broken printer", tenant_id="acme")
    globex = Ticket(title="No invoice", tenant_id="globex")
    repository.save(acme)
    repository.save(globex)

    with bus.context(ANA_AT_ACME):
        bus(CommandPostTicketMessage(id=acme.id, body="On it"))
    with bus.context(LUIS_AT_ACME):
        bus(CommandPostTicketMessage(id=acme.id, body="Thanks"))
    with bus.context(ANA_AT_GLOBEX):
        bus(CommandPostTicketMessage(id=globex.id, body="Sending it"))
    with bus.context(EVA_AT_GLOBEX):
        bus(CommandPostTicketMessage(id=globex.id, body="Got it"))
    _delivered(bus, repository)

    with bus.context(ANA_AT_ACME):
        acme_inbox: Any = bus(QueryDeskInbox())
        acme_list: Any = bus(QueryDeskConversations())
    with bus.context(ANA_AT_GLOBEX):
        globex_inbox: Any = bus(QueryDeskInbox())
        globex_list: Any = bus(QueryDeskConversations())

    assert [(one.excerpt, one.tenant_id) for one in acme_inbox.notifications] == [
        ("Thanks", "acme")
    ]
    assert [(one.excerpt, one.tenant_id) for one in globex_inbox.notifications] == [
        ("Got it", "globex")
    ]
    assert [one.summary.subject_id for one in acme_list.conversations] == [acme.id]
    assert [one.summary.subject_id for one in globex_list.conversations] == [globex.id]
    stamped = {
        (type(one).__name__, one.tenant_id)
        for kind in (DeskMessage, DeskSubscription, DeskSummary)
        for one in repository.fetch_all(kind, Criteria())
    }
    assert {tenant for _, tenant in stamped} == {"acme", "globex"}


def test_another_company_neither_reads_nor_writes_a_ticket_s_conversation(tmp_path):
    repository = Repository(fresh(f"sqlite:///{tmp_path / 'desk.db'}", desk))
    bus = _desk(repository)
    acme = Ticket(title="Broken printer", tenant_id="acme")
    repository.save(acme)
    with bus.context(ANA_AT_ACME):
        bus(CommandPostTicketMessage(id=acme.id, body="On it"))

    with bus.context(EVA_AT_GLOBEX), pytest.raises(AggregateNotFound):
        bus(QueryTicketTimeline(id=acme.id))
    with bus.context(EVA_AT_GLOBEX), pytest.raises(AggregateNotFound):
        bus(CommandPostTicketMessage(id=acme.id, body="I was never asked"))
