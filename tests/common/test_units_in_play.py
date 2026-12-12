"""A unit of work of the store in memory is in play for any store too — what leaves the process
asks it without knowing which store opened the unit."""

import pytest

from sincpro_framework.common.units import in_a_unit_of_work
from sincpro_framework.context import ContextThread
from sincpro_framework.data_layer.repositories import MemoryRepository


def test_a_memory_unit_is_in_play_inside_its_block_and_not_after_it():
    repository = MemoryRepository()
    seen: dict[str, bool] = {}

    def on_another_thread() -> None:
        seen["thread"] = in_a_unit_of_work()

    with repository.context() as unit:
        seen["block"] = in_a_unit_of_work()
        with repository.context():
            seen["joined"] = in_a_unit_of_work()
        unit.after_commit(lambda: seen.setdefault("after_commit", in_a_unit_of_work()))
        handed = ContextThread(target=on_another_thread)
        handed.start()
        handed.join()

    assert seen == {"block": True, "joined": True, "thread": False, "after_commit": False}
    assert not in_a_unit_of_work()


def test_a_unit_that_rolled_back_is_no_longer_in_play():
    repository = MemoryRepository()

    with pytest.raises(RuntimeError):
        with repository.context():
            raise RuntimeError("the block failed")

    assert not in_a_unit_of_work()
