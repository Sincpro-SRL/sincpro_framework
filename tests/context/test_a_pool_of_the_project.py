"""A use case that hands work to a thread pool of its own.

The node in play lives in a `ContextVar`, and a thread starts with none of its submitter's. An
ApplicationService that read a remote catalog in five threads had an empty `self.context` in all of
them. `in_context` hands it on, and one function wrapped once serves as many tasks as it is given.
"""

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import in_context


class CommandReadPage(DataTransferObject):
    number: int


class ResponsePage(DataTransferObject):
    read_for: str


class CommandReadCatalog(DataTransferObject):
    pages: int
    in_context: bool = True


class ResponseCatalog(DataTransferObject):
    read_for: list[str]


def catalog_bus(name: str) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)

    @bus.feature(CommandReadPage)
    class ReadPage(Feature):
        def execute(self, dto: CommandReadPage) -> ResponsePage:
            return ResponsePage(read_for=self.context.get("tenant_id", "nobody"))

    @bus.app_service(CommandReadCatalog)
    class ReadCatalog(ApplicationService):
        def execute(self, dto: CommandReadCatalog) -> ResponseCatalog:
            read: Any = self.feature_bus.execute
            if dto.in_context:
                read = in_context(read)
            with ThreadPoolExecutor(max_workers=dto.pages) as pool:
                tasks = [
                    pool.submit(read, CommandReadPage(number=number))
                    for number in range(dto.pages)
                ]
                return ResponseCatalog(read_for=[one.result().read_for for one in tasks])

    return bus


def test_every_task_of_the_pool_runs_for_who_asked():
    bus = catalog_bus("pool-in-context")
    with bus.context({"tenant_id": "acme"}):
        read = bus(CommandReadCatalog(pages=5), ResponseCatalog)

    assert read.read_for == ["acme"] * 5


@pytest.mark.skipif(
    getattr(sys.flags, "thread_inherit_context", 0) == 1,
    reason="this interpreter hands a thread the context of its creator",
)
def test_a_bare_submit_runs_for_nobody():
    bus = catalog_bus("pool-with-nothing")
    with bus.context({"tenant_id": "acme"}):
        read = bus(CommandReadCatalog(pages=5, in_context=False), ResponseCatalog)

    assert read.read_for == ["nobody"] * 5


def test_one_function_wrapped_once_runs_in_several_threads_at_the_same_time():
    """A copied context is entered by one thread at a time: each call has its own."""
    together = threading.Barrier(3, timeout=5)
    wrapped = in_context(lambda: together.wait() >= 0)

    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = [pool.submit(wrapped) for _ in range(3)]

    assert [one.result() for one in tasks] == [True] * 3


def test_each_function_runs_in_the_context_it_was_wrapped_in():
    bus = catalog_bus("pool-of-two-callers")
    with bus.context({"tenant_id": "acme"}):
        for_acme = in_context(bus)
    with bus.context({"tenant_id": "globex"}):
        for_globex = in_context(bus)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(for_acme, CommandReadPage(number=1)).result()
        second = pool.submit(for_globex, CommandReadPage(number=1)).result()

    assert (first.read_for, second.read_for) == ("acme", "globex")
