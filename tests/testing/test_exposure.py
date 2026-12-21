"""What a service exposes to its tests, in one process: a watched dependency stays the dependency
to the features, whatever they do with it."""

import asyncio
from dataclasses import dataclass
from typing import Any

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import ContextExecutor
from sincpro_framework.testing import (
    FlowCall,
    TestEnvironment,
    TestExposure,
)


class CommandSend(DataTransferObject):
    name: str = "Ana"


@dataclass
class Node:
    name: str
    parent: Any = None


class Gateway:
    """A client as projects write them: a session opened with `with`, an index, a setting, an
    error of its own it carries, a method that is awaited."""

    class Declined(Exception):
        """The payment was refused."""

    def __init__(self) -> None:
        self.mode = "live"
        self.sent: list[Any] = []

    def __enter__(self) -> "Gateway":
        return self

    def __exit__(self, *raised: Any) -> None:
        self.sent.append("closed")

    def __getitem__(self, index: int) -> Any:
        return self.sent[index]

    def __len__(self) -> int:
        return len(self.sent)

    def send(self, value: Any) -> "Gateway":
        self.sent.append(value)
        return self

    def decline(self) -> None:
        raise self.Declined("no funds")

    async def balance(self, account: str) -> dict[str, Any]:
        return {"account": account, "amount": 8}

    def login(self, user: str, password: str) -> dict[str, Any]:
        return {"user": user, "session": {"password": password}}


def sending(work: Any) -> tuple[UseFramework, Gateway, TestExposure]:
    """A context whose one feature does `work` with its gateway, watched."""
    bus = UseFramework("sending", log_after_execution=False)
    gateway = Gateway()
    bus.add_dependency("gateway", gateway)

    @bus.feature(CommandSend)
    class Send(Feature):
        gateway: Gateway

        def execute(self, dto: CommandSend) -> None:
            work(self.gateway)

    exposure = TestExposure(bus)
    exposure.watch("gateway")
    return bus, gateway, exposure


def calls_of(environment: TestEnvironment, bus: UseFramework) -> list[FlowCall]:
    environment.prepare()
    environment.begin_test()
    try:
        bus(CommandSend())
        return environment.flow().of(CommandSend)[0].calls
    finally:
        environment.end_test()


def test_a_watched_dependency_is_the_dependency_to_the_feature_that_uses_it():
    seen: dict[str, Any] = {}

    def work(gateway: Any) -> None:
        with gateway as opened:
            opened.send("a").send("b")
        gateway.mode = "test"
        seen.update(is_one=isinstance(gateway, Gateway), first=gateway[0], held=len(gateway))

    bus, gateway, exposure = sending(work)
    calls = calls_of(TestEnvironment(buses=[bus], exposures=[exposure]), bus)

    assert seen == {"is_one": True, "first": "a", "held": 3}
    assert gateway.mode == "test"
    assert calls == [
        FlowCall("gateway", "send", {"args": ["a"]}),
        FlowCall("gateway", "send", {"args": ["b"]}),
    ]


def test_a_feature_catches_the_error_a_watched_dependency_carries():
    caught: list[str] = []

    def work(gateway: Any) -> None:
        try:
            gateway.decline()
        except gateway.Declined as error:
            caught.append(str(error))

    bus, _, exposure = sending(work)
    (call,) = calls_of(TestEnvironment(buses=[bus], exposures=[exposure]), bus)

    assert caught == ["no funds"]
    assert (call.method, call.failure, call.answer) == ("decline", "Declined: no funds", None)


def test_a_call_shows_what_the_dependency_answered_awaited_or_not():
    answered: list[Any] = []

    def work(gateway: Any) -> None:
        gateway.send("a")
        answered.append(asyncio.run(gateway.balance("A-1")))

    bus, _, exposure = sending(work)
    sent, asked = calls_of(TestEnvironment(buses=[bus], exposures=[exposure]), bus)

    assert answered == [{"account": "A-1", "amount": 8}]
    assert (sent.answer, asked.answer) == ("<Gateway>", {"account": "A-1", "amount": 8})


def test_a_flow_does_not_show_what_the_service_hides():
    bus, _, exposure = sending(lambda gateway: gateway.login("ana", "hunter2"))
    exposure.watch("gateway", hide=["password"])

    (call,) = calls_of(TestEnvironment(buses=[bus], exposures=[exposure]), bus)

    assert call.arguments == {"args": ["ana", "<hidden>"]}
    assert call.answer == {"user": "ana", "session": {"password": "<hidden>"}}


def test_a_call_made_in_a_thread_that_carries_the_context_is_of_the_same_step():
    def work(gateway: Any) -> None:
        with ContextExecutor() as threads:
            threads.submit(gateway.send, 1).result()

    bus, _, exposure = sending(work)

    (call,) = calls_of(TestEnvironment(buses=[bus], exposures=[exposure]), bus)
    assert call == FlowCall("gateway", "send", {"args": [1]})


def test_an_argument_that_cannot_be_written_never_breaks_the_use_case():
    class Unwritable:
        def __str__(self) -> str:
            raise ValueError("no text")

    itself = Node("root")
    itself.parent = itself
    sent = [itself, Unwritable(), b"\xff", float("nan")]
    bus, gateway, exposure = sending(lambda gateway: gateway.send(sent))

    (call,) = calls_of(TestEnvironment(buses=[bus], exposures=[exposure]), bus)

    assert gateway.sent == [sent]
    assert call.arguments["args"] == [
        [
            {"name": "root", "parent": "<Node that contains itself>"},
            "<Unwritable>",
            "\\xff",
            "nan",
        ]
    ]


def test_every_environment_that_watches_a_dependency_records_its_calls():
    bus, _, exposure = sending(lambda gateway: gateway.send(1))

    for _ in range(2):
        environment = TestEnvironment(buses=[bus], exposures=[exposure])
        assert len(calls_of(environment, bus)) == 1
