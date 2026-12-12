from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Entity,
    EntityCollection,
    ModelRepositories,
    RepositoryReadable,
    RepositoryWritable,
)
from sincpro_framework.exceptions import ProgrammingError


@dataclass
class Quote(RepositoryReadable["Quotes"], Entity):
    price: int


class Quotes:
    """An authorized remote reader simulated at the repository boundary."""

    def get(self, identity, for_update=False, skip_locked=False, nowait=False, detail=None):
        if for_update or skip_locked or nowait or detail is not None:
            raise ProgrammingError("quote service only supports a plain lookup by id")
        return self.browse([identity]).first()

    def search(self, criteria=None, for_update=False, skip_locked=False, nowait=False):
        if for_update or skip_locked or nowait:
            raise ProgrammingError("quote service cannot acquire row locks")
        assert criteria is not None and isinstance(criteria.expression, Condition)
        assert criteria.expression.field == "price"
        price = criteria.expression.value
        assert isinstance(price, int)
        return EntityCollection([Quote(id="known", price=price)])

    def browse(self, ids: Sequence[str]) -> EntityCollection[Quote]:
        if "offline" in ids:
            raise TimeoutError("quote service timed out")
        return EntityCollection([Quote(id=key, price=7) for key in ids if key == "known"])

    def currency(self) -> str:
        return "BOB"


def test_remote_model_reader_resolves_without_a_local_store():
    models = ModelRepositories().register(Quote, Quotes)
    with models.activate():
        assert Quote.repository.currency() == "BOB"
        assert Quote.get("absent") is None
        assert Quote.browse(["absent", "known"]).ids == ["known"]
        asked = Criteria(selection=Condition(field="price", value=15))
        result = Quote.search(asked).first()
        assert result is not None and result.price == 15
        with pytest.raises(ProgrammingError, match="cannot acquire row locks"):
            Quote.search(asked, for_update=True)
        with pytest.raises(TimeoutError, match="timed out"):
            Quote.get("offline")


def test_save_reports_a_read_only_provider():
    @dataclass
    class LocalRecord(RepositoryWritable, Entity):
        pass

    class ReadOnlyStore:
        def get(
            self, identity, for_update=False, skip_locked=False, nowait=False, detail=None
        ):
            return None

        def search(self, criteria=None, for_update=False, skip_locked=False, nowait=False):
            return EntityCollection()

        def browse(self, ids):
            return EntityCollection()

    with ModelRepositories().register(LocalRecord, ReadOnlyStore).activate():
        with pytest.raises(ProgrammingError, match="does not support save"):
            LocalRecord().save()
