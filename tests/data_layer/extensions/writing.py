"""WRITING an extended entity, for any store. Requirement R6 of the specification."""

import pytest

from sincpro_framework.data_layer import exceptions
from sincpro_framework.ddd import Criteria

from .world import World


class ExtendedWrites(World):
    def test_a_record_saved_as_an_extension_is_read_back_whole_as_the_base(self) -> None:
        k, store = self.make_world()
        store.save(k.MoveTracking(id="T", number="F-T", route="R1", carrier="UPS"))

        read = store.get(k.Move, "T")

        assert (type(read), read.number, read.route, read.carrier) == (
            k.MoveTracking,
            "F-T",
            "R1",
            "UPS",
        )

    def test_a_record_read_as_the_base_and_edited_keeps_its_extension(self) -> None:
        k, store = self.populated()
        record = store.get(k.Move, "B")
        record.number = "F-B2"

        store.save(record)

        again = store.get(k.Move, "B")
        assert (type(again), again.number, again.route) == (k.MoveDelivery, "F-B2", "R7")

    def test_removing_a_record_removes_it_for_every_way_of_reading_it(self) -> None:
        k, store = self.populated()

        store.remove(store.get(k.Move, "C"))

        assert store.get(k.Move, "C") is None
        assert store.get(k.MoveTracking, "C") is None
        assert sorted(one.id for one in store.search(k.MoveDelivery, Criteria())) == ["B"]

    def test_a_stored_base_is_given_an_extension_and_keeps_what_it_had(self) -> None:
        k, store = self.populated()
        plain = store.get(k.Move, "A")

        store.extend(plain, k.MoveDelivery)

        promoted = store.get(k.Move, "A")
        assert type(promoted) is k.MoveDelivery and promoted.number == "F-A"
        assert len(store.search(k.Move, Criteria())) == 4  # not a second record

    def test_extending_answers_the_record_as_the_extension_to_be_saved(self) -> None:
        k, store = self.populated()

        delivery = store.extend(store.get(k.Move, "A"), k.MoveDelivery)
        delivery.route = "R9"
        store.save(delivery)

        stored = store.get(k.Move, "A")
        assert (type(stored), stored.number, stored.route) == (k.MoveDelivery, "F-A", "R9")

    def test_a_record_that_is_the_extension_already_is_answered_as_it_is(self) -> None:
        k, store = self.populated()
        tracking = store.get(k.Move, "C")

        assert store.extend(tracking, k.MoveDelivery) is tracking

    def test_a_unit_of_work_that_extends_a_record_saves_only_what_it_saves(self) -> None:
        k, store = self.populated()

        with store.context() as unit:
            move = unit.get(k.Move, "A")
            move.number = "never saved"
            delivery = unit.extend(move, k.MoveDelivery)
            delivery.route = "never saved"
            assert (delivery.number, unit.get(k.Move, "A").route) == ("never saved",) * 2

        stored = store.get(k.Move, "A")
        assert (type(stored), stored.number, stored.route) == (k.MoveDelivery, "F-A", "")

    def test_a_unit_of_work_that_raises_leaves_the_record_without_the_extension(self) -> None:
        k, store = self.populated()

        with pytest.raises(RuntimeError), store.context() as unit:
            delivery = unit.extend(unit.get(k.Move, "A"), k.MoveDelivery)
            delivery.route = "R9"
            unit.save(delivery)
            raise RuntimeError("the carrier did not answer")

        assert type(store.get(k.Move, "A")) is k.Move

    def test_a_record_never_stored_or_removed_since_has_nothing_to_extend(self) -> None:
        k, store = self.populated()
        read = store.get(k.Move, "A")
        store.remove(store.get(k.Move, "A"))

        with pytest.raises(exceptions.ProgrammingError, match="never stored"):
            store.extend(k.Move(id="N"), k.MoveDelivery)
        with pytest.raises(exceptions.StaleAggregate, match="changed since it was read"):
            store.extend(read, k.MoveDelivery)
