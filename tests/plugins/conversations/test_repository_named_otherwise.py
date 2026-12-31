"""A bounded context that names its repository otherwise hands it to the inbox and to the list of
conversations as it does to the reads of an entity: overriding `reads_from`."""

import pytest

from sincpro_framework import BoundedContext, exceptions
from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.ddd import IRepository
from sincpro_framework.plugins.conversations import ConversationListing, NotificationInbox
from tests.plugins.conversations.shop import (
    QueryMyConversations,
    QueryMyInbox,
    call_as,
)


class ReadsMessages:
    messages: Repository

    def reads_from(self) -> IRepository:
        return self.messages


class ShopInbox(ReadsMessages, NotificationInbox):
    pass


class ShopConversations(ReadsMessages, ConversationListing):
    pass


def test_the_inbox_and_the_list_read_the_repository_the_context_names(repository):
    bus = BoundedContext("shop-named-otherwise", log_after_execution=False)
    bus.add_dependency("messages", repository)
    bus.feature([QueryMyInbox])(ShopInbox)
    bus.feature([QueryMyConversations])(ShopConversations)

    assert call_as(bus, {"user_id": "ana"}, QueryMyInbox()).notifications == []
    assert call_as(bus, {"user_id": "ana"}, QueryMyConversations()).conversations == []


def test_without_a_repository_each_says_which_dependency_it_needs():
    bus = BoundedContext("shop-without", log_after_execution=False)
    bus.feature([QueryMyInbox])(type("Inbox", (NotificationInbox,), {}))

    with pytest.raises(exceptions.ProgrammingError, match="'repository'.*reads_from"):
        call_as(bus, {"user_id": "ana"}, QueryMyInbox())
