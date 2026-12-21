"""What a service exposes to its tests, in one process: a watched dependency stays the dependency
to the features, whatever they do with it, and the routes tell what was not exposed from what
failed."""

from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import StoreSection
from sincpro_framework.testing import (
    FlowCall,
    TestEnvironment,
    TestExposure,
    exceptions,
    testing_routes,
)


class CommandSend(DataTransferObject):
    name: str = "Ana"


@dataclass
class Node:
    name: str
    parent: Any = None


class Gateway:
    """A client as projects write them: a session opened with `with`, an index, a setting."""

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


@pytest.fixture
def routes():
    """The testing routes of a context whose feature logs what no JSON holds."""
    bus = UseFramework("routes", log_after_execution=False)

    @bus.feature(CommandSend)
    class Send(Feature):
        def execute(self, dto: CommandSend) -> None:
            bus.logger.info("sending", raw=b"\xff\xfe", thing=object())

    exposure = TestExposure(bus)
    exposure.stores(StoreSection.CACHE)

    @exposure.probe
    def broken() -> None:
        raise exceptions.ProgrammingError("a defect of the service")

    environment = TestEnvironment(exposures=[exposure], buses=[])
    environment.prepare()
    app = FastAPI()
    app.include_router(testing_routes(environment))
    yield environment, bus, TestClient(app)
    environment.recorder.stop()


def test_a_flow_is_answered_whatever_its_steps_logged(routes):
    environment, bus, client = routes
    bus(CommandSend())
    (step,) = environment.flow().steps

    answered = client.get(f"/testing/flows/{step.correlation_id}")

    assert answered.status_code == 200
    assert answered.json()["steps"][0]["logs"][0]["fields"]["raw"] == "\\xff\\xfe"


def test_a_probe_that_fails_is_told_from_one_that_is_not_exposed(routes):
    _, _, client = routes

    failed, missing = client.post("/testing/probes/broken"), client.post(
        "/testing/probes/none"
    )

    assert (failed.status_code, missing.status_code) == (500, 404)
    assert "ProgrammingError: a defect of the service" in failed.json()["detail"]


def test_a_bus_only_exposed_has_its_store_read_and_emptied(routes):
    environment, bus, client = routes
    bus.store(StoreSection.CACHE).key_value_store().set("cache:USD", b'"6.96"')

    held = client.get("/testing/stores/routes/cache").json()
    client.post("/testing/reset")

    assert held == {"cache:USD": "6.96"}
    assert client.get("/testing/stores/routes/cache").json() == {}


def test_two_probes_of_one_name_are_refused():
    exposures = [TestExposure(UseFramework(name)) for name in ("billing", "members")]
    for exposure in exposures:

        @exposure.probe
        def sent() -> list[str]:
            return []

    with pytest.raises(exceptions.ProgrammingError, match="two probes of one name: sent"):
        TestEnvironment(buses=[], exposures=exposures).prepare()
