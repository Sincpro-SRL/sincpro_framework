"""`ScopedValue`: what a `ContextVar` holds for one block, and what comes back after it."""

import asyncio
import contextvars
import threading
from collections.abc import Generator
from contextvars import ContextVar

import pytest

from sincpro_framework.common.scoping import ScopedValue

running: ContextVar[str | None] = ContextVar("test_running", default=None)


def test_the_variable_holds_the_value_for_the_block_and_answers_it():
    with ScopedValue(running, "nightly_close") as name:
        assert running.get() == "nightly_close"
        assert name == "nightly_close"

    assert running.get() is None


def test_blocks_inside_one_another_put_back_what_each_found():
    with ScopedValue(running, "outer"):
        with ScopedValue(running, "inner"):
            assert running.get() == "inner"
        assert running.get() == "outer"
        with ScopedValue(running, None):
            assert running.get() is None
        assert running.get() == "outer"

    assert running.get() is None


def test_an_error_leaves_the_block_with_the_variable_put_back():
    with pytest.raises(LookupError, match="no stock"):
        with ScopedValue(running, "reserve"):
            raise LookupError("no stock")

    assert running.get() is None


def test_each_task_sees_its_own():
    async def one(name: str) -> str | None:
        with ScopedValue(running, name):
            await asyncio.sleep(0)
            return running.get()

    async def both() -> list[str | None]:
        first, second = await asyncio.gather(one("first"), one("second"))
        return [first, second]

    assert asyncio.run(both()) == ["first", "second"]


def test_a_thread_that_starts_from_nothing_does_not_see_it():
    seen: list[str | None] = []

    with ScopedValue(running, "here"):
        thread = threading.Thread(
            target=contextvars.Context().run, args=(lambda: seen.append(running.get()),)
        )
        thread.start()
        thread.join()

    assert seen == [None]


def test_a_block_closed_in_another_context_hides_no_error():
    """A generator one task opened and another closes: that context never had the value, so there
    is nothing to put back — and the error the block ended with is the one raised."""

    def stream() -> Generator[str | None]:
        with ScopedValue(running, "stream"):
            yield running.get()
            raise LookupError("the client left")

    opened = stream()

    assert contextvars.copy_context().run(next, opened) == "stream"
    with pytest.raises(LookupError, match="the client left"):
        contextvars.copy_context().run(next, opened)
    assert running.get() is None
