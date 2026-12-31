"""A span nobody records costs nothing and loses nothing: what the caller sent still reaches the
log lines, a sampling decision still reaches the use cases below, and nothing is read to describe
it."""

from typing import Any

import pytest

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.observability import field_path, traces
from sincpro_framework.observability.registry import observability_registry

pytest.importorskip("opentelemetry.sdk.trace")

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import (
    ALWAYS_OFF,
    Decision,
    ParentBased,
    Sampler,
    SamplingResult,
)
from opentelemetry.trace import (
    NonRecordingSpan,
    NoOpTracerProvider,
    SpanContext,
    TraceFlags,
)

CALLER = SpanContext(
    trace_id=0x4BF92F3577B34DA6A3CE929D0E0E4736,
    span_id=0x00F067AA0BA902B7,
    is_remote=True,
    trace_flags=TraceFlags(TraceFlags.SAMPLED),
)


class CommandReserve(DataTransferObject):
    sku: str


class CommandCheckout(DataTransferObject):
    sku: str


class DroppedOnce(Sampler):
    """Leaves out the first trace it is asked about and records any other."""

    def __init__(self) -> None:
        self.asked = 0

    def should_sample(self, *arguments: Any, **options: Any) -> SamplingResult:
        self.asked += 1
        return SamplingResult(
            Decision.DROP if self.asked == 1 else Decision.RECORD_AND_SAMPLE
        )

    def get_description(self) -> str:
        return "DroppedOnce"


@pytest.fixture
def warehouse():
    """A bus whose Feature notes the span in play and logs one line."""
    seen: list[Any] = []
    warehouse = BoundedContext("warehouse-unrecorded", log_after_execution=False)

    @warehouse.feature(CommandReserve)
    @traces.attributes(field_path(CommandReserve).sku, namespace="stock")
    class Reserve(Feature):
        def execute(self, dto: CommandReserve) -> None:
            seen.append(trace.get_current_span())
            warehouse.logger.info("reserved")

    @warehouse.app_service(CommandCheckout)
    class Checkout(ApplicationService):
        def execute(self, dto: CommandCheckout) -> None:
            self.feature_bus.execute(CommandReserve(sku=dto.sku))

    yield warehouse, seen
    observability_registry.reset()


def test_with_nobody_collecting_the_trace_that_arrived_is_the_one_in_play(warehouse, capsys):
    bus, seen = warehouse
    observability_registry.register_tracer_provider(bus.name, NoOpTracerProvider())
    arrived = NonRecordingSpan(CALLER)

    with trace.use_span(arrived):
        bus(CommandReserve(sku="A1"))

    [line] = [one for one in capsys.readouterr().out.splitlines() if '"reserved"' in one]
    assert seen == [arrived]
    assert '"trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"' in line
    assert '"span_id": "00f067aa0ba902b7"' in line


def test_with_nobody_collecting_and_no_caller_a_line_names_no_trace(warehouse, capsys):
    bus, seen = warehouse
    observability_registry.register_tracer_provider(bus.name, NoOpTracerProvider())

    bus(CommandReserve(sku="A1"))

    [line] = [one for one in capsys.readouterr().out.splitlines() if '"reserved"' in one]
    assert not seen[0].get_span_context().is_valid
    assert "trace_id" not in line


def test_a_bus_that_collects_nothing_writes_nothing_on_its_caller_s_span(
    warehouse, otel_setup
):
    """The caller's bus records; this one does not: what this one says is not the caller's."""
    bus, seen = warehouse
    observability_registry.register_tracer_provider(bus.name, NoOpTracerProvider())

    with trace.get_tracer("caller").start_as_current_span("caller") as calling:
        bus(CommandReserve(sku="A1"))

    assert seen[0] is not calling
    assert not seen[0].is_recording()
    assert seen[0].get_span_context() == calling.get_span_context()
    [recorded] = otel_setup.get_finished_spans()
    assert not recorded.attributes


def test_a_trace_left_out_is_left_out_to_its_last_use_case(warehouse):
    """The decision is taken once, for the whole trace: a Feature asked again on its own would
    record half of what its ApplicationService left out."""
    bus, _ = warehouse
    sampler = DroppedOnce()
    observability_registry.register_tracer_provider(
        bus.name, TracerProvider(sampler=ParentBased(root=sampler))
    )

    bus(CommandCheckout(sku="A1"))

    assert sampler.asked == 1


def test_a_span_nobody_records_is_not_described(warehouse, monkeypatch):
    bus, seen = warehouse
    described: list[Any] = []
    monkeypatch.setattr(
        "sincpro_framework.observability.api.describe",
        lambda *arguments: described.append(arguments),
    )

    observability_registry.register_tracer_provider(
        bus.name, TracerProvider(sampler=ALWAYS_OFF)
    )
    bus(CommandReserve(sku="A1"))
    assert (len(seen), described) == (1, [])

    observability_registry.register_tracer_provider(bus.name, TracerProvider())
    bus(CommandReserve(sku="A1"))
    assert (len(seen), len(described)) == (2, 2)  # its Command, then its answer
