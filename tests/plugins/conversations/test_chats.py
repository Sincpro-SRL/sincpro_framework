"""Chats with no record behind them — direct, group, channel —: two people have one direct chat; a
group is read and written by its members alone, for anyone else it does not exist; anyone joins
a channel and its members write; each member is told by their level; naming somebody who is not a
member never lets them in; the list of chats is ordered by activity with what is unread and the
badge; an archived chat is read and never written."""

from typing import Any

import pytest

from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.plugins.conversations import (
    ChatAction,
    ChatKind,
    MessageNotFound,
    MessageRefused,
    NotificationLevel,
)
from tests.plugins.conversations.shop import (
    CommandChangeChatMembers,
    CommandEditChat,
    CommandFollowChat,
    CommandOpenChat,
    CommandOpenDirectChat,
    CommandPostChatMessage,
    CommandReadChat,
    QueryChatTimeline,
    QueryMyChats,
    QueryMyInbox,
    a_shop,
    call_as,
    delivered,
    with_chats,
)

ANA = {"user_id": "ana"}
LUIS = {"user_id": "luis"}
EVA = {"user_id": "eva"}


def _chats(repository: Any) -> Any:
    return with_chats(a_shop(repository))


def test_two_people_have_one_direct_chat_whoever_opens_it(repository):
    bus = _chats(repository)

    first = call_as(bus, ANA, CommandOpenDirectChat(person="luis"))
    again = call_as(bus, LUIS, CommandOpenDirectChat(person="ana"))

    assert first.chat.id == again.chat.id
    assert (first.chat.kind, first.chat.direct_key) == (ChatKind.DIRECT, "ana|luis")
    assert sorted(first.members) == ["ana", "luis"] and first.member_count == 2
    assert ChatAction.ADD_MEMBERS not in first.viewer_can


def test_a_group_is_its_members_and_for_anyone_else_it_does_not_exist(repository):
    bus = _chats(repository)
    group = call_as(bus, ANA, CommandOpenChat(name="Collections", members=["luis"])).chat

    call_as(bus, LUIS, CommandPostChatMessage(id=group.id, body="Pagó el 50%"))
    seen = call_as(bus, ANA, QueryChatTimeline(id=group.id))

    assert [one.message.body for one in seen.entries] == ["Pagó el 50%"]
    with pytest.raises(MessageNotFound):
        call_as(bus, EVA, QueryChatTimeline(id=group.id))
    with pytest.raises(MessageNotFound):
        call_as(bus, EVA, CommandPostChatMessage(id=group.id, body="hola"))
    with pytest.raises(MessageNotFound):  # nobody joins a group: for her it does not exist
        call_as(bus, EVA, CommandChangeChatMembers(id=group.id, add=["eva"]))
    with pytest.raises(MessageNotFound):  # nor learns who is in it by asking for nothing
        call_as(bus, EVA, CommandEditChat(id=group.id))

    call_as(bus, LUIS, CommandChangeChatMembers(id=group.id, add=["eva"]))
    assert call_as(bus, EVA, QueryChatTimeline(id=group.id)).entries


def test_anyone_reads_and_joins_a_channel_and_its_members_write(repository):
    bus = _chats(repository)
    channel = call_as(bus, ANA, CommandOpenChat(kind=ChatKind.CHANNEL, name="general")).chat
    call_as(bus, ANA, CommandPostChatMessage(id=channel.id, body="Bienvenidos"))

    assert len(call_as(bus, EVA, QueryChatTimeline(id=channel.id)).entries) == 1
    with pytest.raises(MessageRefused):
        call_as(bus, EVA, CommandPostChatMessage(id=channel.id, body="hola"))

    joined = call_as(bus, EVA, CommandChangeChatMembers(id=channel.id, add=["eva"]))
    call_as(bus, EVA, CommandPostChatMessage(id=channel.id, body="hola"))

    assert sorted(joined.members) == ["ana", "eva"]
    assert len(call_as(bus, ANA, QueryChatTimeline(id=channel.id)).entries) == 2


def test_each_member_is_told_by_the_level_of_the_kind_and_naming_an_outsider_lets_nobody_in(
    repository,
):
    """In a group every post tells every member; in a channel only what names them. Naming eva,
    who is no member of the group, makes her no follower and tells her nothing."""
    bus = _chats(repository)
    group = call_as(bus, ANA, CommandOpenChat(name="Collections", members=["luis"])).chat
    channel = call_as(
        bus, ANA, CommandOpenChat(kind=ChatKind.CHANNEL, name="general", members=["luis"])
    ).chat
    call_as(
        bus,
        ANA,
        CommandPostChatMessage(
            id=group.id, body="@eva mira", mentions=[EntityRef("auth", "User", "eva")]
        ),
    )
    call_as(bus, ANA, CommandPostChatMessage(id=channel.id, body="para todos"))
    call_as(
        bus,
        ANA,
        CommandPostChatMessage(
            id=channel.id, body="@luis revisa", mentions=[EntityRef("auth", "User", "luis")]
        ),
    )
    delivered(bus, repository)

    told = [one.excerpt for one in call_as(bus, LUIS, QueryMyInbox()).notifications]
    assert sorted(told) == ["@eva mira", "@luis revisa"]
    assert call_as(bus, EVA, QueryMyInbox()).notifications == []

    call_as(bus, LUIS, CommandFollowChat(id=channel.id, level=NotificationLevel.ALL))
    call_as(bus, ANA, CommandPostChatMessage(id=channel.id, body="ahora sí"))
    delivered(bus, repository)
    assert "ahora sí" in [
        one.excerpt for one in call_as(bus, LUIS, QueryMyInbox()).notifications
    ]


def test_the_list_is_ordered_by_activity_with_what_is_unread_and_the_badge(repository):
    bus = _chats(repository)
    quiet = call_as(bus, ANA, CommandOpenChat(name="Silencio", members=["luis"])).chat
    direct = call_as(bus, ANA, CommandOpenDirectChat(person="luis")).chat
    busy = call_as(bus, ANA, CommandOpenChat(name="Collections", members=["luis"])).chat
    call_as(bus, LUIS, CommandPostChatMessage(id=direct.id, body="¿Pagaste?"))
    last = call_as(bus, LUIS, CommandPostChatMessage(id=direct.id, body="¿Hola?")).message
    call_as(bus, LUIS, CommandPostChatMessage(id=busy.id, body="listo"))
    delivered(bus, repository)

    mine = call_as(bus, ANA, QueryMyChats()).chats
    directs = call_as(bus, ANA, QueryMyChats(kind=ChatKind.DIRECT)).chats

    assert [one.chat.id for one in mine] == [busy.id, direct.id, quiet.id]
    assert [(one.unread, one.notified) for one in mine] == [(True, 1), (True, 2), (False, 0)]
    assert [one.chat.id for one in directs] == [direct.id]

    call_as(bus, ANA, CommandReadChat(id=direct.id, last_read=last.id))
    after = {
        one.chat.id: (one.unread, one.notified)
        for one in call_as(bus, ANA, QueryMyChats()).chats
    }
    assert after[direct.id] == (False, 0)


def test_the_list_pages_by_its_cursor(repository):
    bus = _chats(repository)
    opened = [
        call_as(bus, ANA, CommandOpenChat(name=f"g{n}", members=["luis"])).chat.id
        for n in range(5)
    ]

    first = call_as(bus, ANA, QueryMyChats(limit=2))
    second = call_as(bus, ANA, QueryMyChats(limit=2, cursor=first.cursor))
    third = call_as(bus, ANA, QueryMyChats(limit=2, cursor=second.cursor))

    seen = [one.chat.id for page in (first, second, third) for one in page.chats]
    assert seen == list(reversed(opened)) and third.cursor is None


def test_who_leaves_stops_reading_and_an_archived_chat_is_read_never_written(repository):
    bus = _chats(repository)
    group = call_as(
        bus, ANA, CommandOpenChat(name="Collections", members=["luis", "eva"])
    ).chat

    with pytest.raises(MessageRefused):
        call_as(bus, LUIS, CommandChangeChatMembers(id=group.id, remove=["eva"]))
    call_as(bus, EVA, CommandChangeChatMembers(id=group.id, remove=["eva"]))
    with pytest.raises(MessageNotFound):
        call_as(bus, EVA, QueryChatTimeline(id=group.id))

    renamed = call_as(bus, LUIS, CommandEditChat(id=group.id, topic="Cuotas de diciembre"))
    assert renamed.chat.topic == "Cuotas de diciembre"
    with pytest.raises(MessageRefused):
        call_as(bus, LUIS, CommandEditChat(id=group.id, archived=True))

    archived = call_as(bus, ANA, CommandEditChat(id=group.id, archived=True))
    assert archived.chat.is_archived and ChatAction.EDIT not in archived.viewer_can
    with pytest.raises(MessageRefused):
        call_as(bus, LUIS, CommandPostChatMessage(id=group.id, body="¿sigue?"))
    assert call_as(bus, LUIS, QueryChatTimeline(id=group.id)).entries == []
    assert call_as(bus, LUIS, QueryMyChats()).chats == []


def test_chats_and_their_conversations_are_served_under_one_base(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from sincpro_framework import BoundedContext
    from sincpro_framework.data_layer.orm import Repository
    from sincpro_framework.entrypoints import RestGateway, rest
    from sincpro_framework.entrypoints.entrypoint.route_table import routes
    from sincpro_framework.plugins.conversations import ChatConversation, ChatDirectory
    from tests.data_layer.orm.engines import fresh
    from tests.plugins.conversations.shop import Chat, CommandEditChatMessage, metadata

    repository = Repository(fresh(f"sqlite:///{tmp_path / 'chat.db'}", metadata))
    chat = BoundedContext("chat", log_after_execution=False)
    chat.add_dependency("repository", repository)

    @chat.feature(
        [
            CommandOpenChat,
            CommandOpenDirectChat,
            CommandChangeChatMembers,
            CommandEditChat,
            QueryMyChats,
        ]
    )
    @rest.resource("/chats")
    class Chats(ChatDirectory[Chat]):
        pass

    @chat.feature(
        [CommandPostChatMessage, CommandEditChatMessage, QueryChatTimeline, CommandReadChat]
    )
    @rest.resource("/chats")
    class ChatMessages(ChatConversation[Chat]):
        pass

    api = RestGateway([chat])
    served = sorted((method, path) for method, path, *_ in routes(api))
    assert served == [
        ("GET", "/chat/chats/mine"),
        ("GET", "/chat/chats/{id}/messages"),
        ("PATCH", "/chat/chats/{id}"),
        ("PATCH", "/chat/chats/{id}/members"),
        ("PATCH", "/chat/chats/{id}/messages/{message_id}"),
        ("POST", "/chat/chats"),
        ("POST", "/chat/chats/direct"),
        ("POST", "/chat/chats/{id}/messages"),
        ("PUT", "/chat/chats/{id}/read"),
    ]

    document = api.app().openapi()
    described = {
        operation["x-sincpro-dto"]: (operation["x-sincpro-role"], operation["tags"])
        for item in document["paths"].values()
        for operation in item.values()
        if "x-sincpro-dto" in operation  # the stream of changes is of no use case
    }
    assert described["CommandOpenDirectChat"][0] == "open_direct_chat"
    assert described["QueryMyChats"][0] == "chat_list"
    assert described["CommandPostChatMessage"][0] == "post_message"
    assert "Chat" in described["CommandOpenChat"][1]  # the chat entity owns its operations

    http = TestClient(api.app())
    ana, luis = {"baggage": "user_id=ana"}, {"baggage": "user_id=luis"}
    opened = http.post("/chat/chats/direct", json={"person": "luis"}, headers=ana)
    assert opened.status_code == 200, opened.text
    chat_id = opened.json()["chat"]["id"]
    posted = http.post(f"/chat/chats/{chat_id}/messages", json={"body": "hola"}, headers=luis)
    assert posted.status_code == 200, posted.text
    listed = http.get("/chat/chats/mine", headers=ana)
    assert [one["chat"]["id"] for one in listed.json()["chats"]] == [chat_id]
    outsider = http.get(f"/chat/chats/{chat_id}/messages", headers={"baggage": "user_id=eva"})
    assert outsider.status_code == 404


def test_a_member_never_signs_as_another_through_a_received_message(repository):
    """`ReceiveMessage` writes whatever author it is given: a chat takes none unless the project
    grants it to its webhook — a member who tries to post as luis is refused."""
    from tests.plugins.conversations.shop import CommandReceiveChatMessage

    bus = _chats(repository)
    group = call_as(bus, ANA, CommandOpenChat(name="Aprobaciones", members=["luis"])).chat

    with pytest.raises(MessageRefused):
        call_as(
            bus,
            ANA,
            CommandReceiveChatMessage(
                id=group.id, channel="app", external_id="x1", author="luis", body="Apruebo"
            ),
        )
    assert call_as(bus, LUIS, QueryChatTimeline(id=group.id)).entries == []


def test_an_archived_chat_is_brought_back_by_who_opened_it(repository):
    bus = _chats(repository)
    group = call_as(bus, ANA, CommandOpenChat(name="Collections", members=["luis"])).chat
    call_as(bus, ANA, CommandEditChat(id=group.id, archived=True))

    with pytest.raises(MessageRefused):
        call_as(bus, LUIS, CommandEditChat(id=group.id, archived=False))
    back = call_as(bus, ANA, CommandEditChat(id=group.id, archived=False))

    assert not back.chat.is_archived
    assert [one.chat.id for one in call_as(bus, LUIS, QueryMyChats()).chats] == [group.id]


def test_a_separator_in_a_person_s_id_never_makes_another_pair_s_key():
    from sincpro_framework.plugins.conversations import Chat

    assert Chat.key_of(["a|b", "c"]) != Chat.key_of(["a", "b|c"])
    chat = Chat(kind=ChatKind.DIRECT, direct_key=Chat.key_of(["a|b", "c"]))
    assert sorted(chat.people()) == ["a|b", "c"]


def test_a_read_of_chats_answers_only_what_the_caller_sees(repository):
    """`Get` and `Search` of the chat entity — what a client's generated chat entity needs — are
    answered within what the caller sees: their chats and the channels. A private chat is not
    found for anyone else, through any read."""
    from sincpro_framework.ddd.criteria import Criteria
    from sincpro_framework.ddd.exceptions import AggregateNotFound
    from sincpro_framework.ddd.query import ResponsePaginatedQuery
    from sincpro_framework.ddd.reads.reads import Get, ResponseRecord, Search
    from sincpro_framework.plugins.conversations import ChatDirectory
    from tests.plugins.conversations.shop import Chat

    class ResponseChatRecord(ResponseRecord):
        chat: Chat

    class ResponseChatRecords(ResponsePaginatedQuery):
        chats: list[Chat]

    class QueryGetChat(Get[Chat, ResponseChatRecord]):
        pass

    class QuerySearchChats(Search[Chat, ResponseChatRecords]):
        pass

    bus = _chats(repository)

    @bus.feature([QueryGetChat, QuerySearchChats])
    class ChatReads(ChatDirectory[Chat]):
        pass

    group = call_as(bus, ANA, CommandOpenChat(name="Secreto", members=["luis"])).chat
    channel = call_as(bus, ANA, CommandOpenChat(kind=ChatKind.CHANNEL, name="general")).chat

    seen_by_eva = call_as(bus, EVA, QuerySearchChats(criteria=Criteria()))
    seen_by_luis = call_as(bus, LUIS, QuerySearchChats(criteria=Criteria()))

    assert [one.id for one in seen_by_eva.chats] == [channel.id]
    assert sorted(one.id for one in seen_by_luis.chats) == sorted([group.id, channel.id])
    assert call_as(bus, LUIS, QueryGetChat(id=group.id)).chat.id == group.id
    with pytest.raises(AggregateNotFound):
        call_as(bus, EVA, QueryGetChat(id=group.id))


def test_a_chat_everybody_left_still_never_lets_a_named_outsider_in(repository):
    bus = _chats(repository)
    group = call_as(bus, ANA, CommandOpenChat(name="Secreto", members=["luis"])).chat
    call_as(
        bus,
        ANA,
        CommandPostChatMessage(
            id=group.id, body="@eva mira esto", mentions=[EntityRef("auth", "User", "eva")]
        ),
    )
    call_as(bus, ANA, CommandChangeChatMembers(id=group.id, remove=["ana"]))
    call_as(bus, LUIS, CommandChangeChatMembers(id=group.id, remove=["luis"]))

    delivered(bus, repository)

    assert call_as(bus, EVA, QueryMyInbox()).notifications == []
    with pytest.raises(MessageNotFound):
        call_as(bus, EVA, QueryChatTimeline(id=group.id))
