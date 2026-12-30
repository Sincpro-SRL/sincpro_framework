"""The number of every error, on a machine that sends its traces nowhere."""

from collections.abc import Generator
from contextlib import contextmanager

from sincpro_framework.observability import process


def number_every_execution() -> None:
    """Give each request a `trace_id`: the one on the screen is the one in the log.

    Context: the framework numbers an execution when something collects its traces, and nothing does
    here. A project that sends them somewhere has set its own provider, and it stays.
    """
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    if isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
        trace.set_tracer_provider(TracerProvider())


@contextmanager
def numbered(name: str) -> Generator[str | None]:
    """What is done inside, under one number."""
    tracer = process.tracer("sincpro_framework.entrypoints.desktop")
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name):
        yield process.trace_ids().get("trace_id")
