"""`map`: a service in one reading — what it serves and where each operation runs, what each
context hears, and who hears every execution of the process."""

from dataclasses import dataclass

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.bus_pipeline.outcomes.listeners import completion_listeners
from sincpro_framework.ddd import DomainEvent
from sincpro_framework.entrypoints import RpcGateway
from sincpro_framework.entrypoints.__main__ import main
from sincpro_framework.entrypoints.domain.surface import Exposure
from sincpro_framework.entrypoints.entrypoint.service_map import service_map


class CommandMapPay(DataTransferObject):
    amount: int


@dataclass(kw_only=True)
class MapPaid(DomainEvent):
    name = "tests.map.v1.paid"


def _buses() -> tuple[BoundedContext, BoundedContext]:
    billing = BoundedContext("map-billing", log_after_execution=False)

    @billing.feature(CommandMapPay)
    class Pay(Feature):
        def execute(self, dto: CommandMapPay) -> None:
            return None

    audit = BoundedContext("map-audit", log_after_execution=False)

    @audit.feature(MapPaid)
    class RecordPayment(Feature):
        def execute(self, dto: MapPaid) -> None:
            return None

    return billing, audit


def record_every_completion(event) -> None:
    return None


def test_the_map_says_where_each_operation_runs_what_is_heard_and_who_listens_to_the_process():
    billing, audit = _buses()
    gateway = RpcGateway({"pay": billing}, exposure=Exposure.CATALOG)
    completion_listeners.subscribe(record_every_completion)
    try:
        text = service_map([gateway, audit])
    finally:
        completion_listeners.unsubscribe(record_every_completion)

    operations, heard, listening = text.split("\n\n")
    assert "CommandMapPay" in operations and operations.splitlines()[-1].endswith("here")
    assert "tests.map.v1.paid" in heard and "map-audit" in heard and "RecordPayment" in heard
    assert "completions" in listening and "record_every_completion" in listening


def test_a_process_nobody_listens_to_says_none(capsys, monkeypatch):
    billing, _ = _buses()
    module = type("Targets", (), {"everything": [billing]})
    monkeypatch.setitem(__import__("sys").modules, "map_targets", module)

    assert main(["map", "map_targets:everything"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("process listeners\nnone")


def test_a_bus_the_gateway_was_given_is_mapped_even_when_it_exposes_nothing():
    billing, audit = _buses()
    gateway = RpcGateway({"pay": billing, "audit": audit}, exposure=Exposure.CATALOG)

    _, heard, _ = service_map(gateway).split("\n\n")

    assert "tests.map.v1.paid" in heard and "map-audit" in heard


def test_two_buses_of_one_name_both_say_what_they_hear():
    _, first = _buses()

    @dataclass(kw_only=True)
    class MapRefunded(DomainEvent):
        name = "tests.map.v1.refunded"

    second = BoundedContext("map-audit", log_after_execution=False)

    @second.feature(MapRefunded)
    class RecordRefund(Feature):
        def execute(self, dto: MapRefunded) -> None:
            return None

    _, heard, _ = service_map([first, second]).split("\n\n")

    assert "tests.map.v1.paid" in heard and "tests.map.v1.refunded" in heard
