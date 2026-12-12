from contextlib import contextmanager
from dataclasses import replace

import pytest
from sqlalchemy import event

from sincpro_framework.ddd import (
    Condition,
    CountMode,
    Criteria,
    ModelRepositories,
    Operator,
    Pagination,
    Specification,
    new_entity_id,
)
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.exceptions import RelationNotResolved

from .ledger import Entry, EntryPosted


@contextmanager
def selects(ledger):
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = ledger.database.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def accounts_in(event: DomainEvent) -> list[str]:
    assert isinstance(event, EntryPosted)
    return event.account_ids


def test_posting_by_id_can_use_whole_lazy_relations_or_batched_prefetch(ledger, new_draft):
    drafts = [new_draft(), new_draft()]
    draft = drafts[0]
    template = draft.lines[0]
    ledger.save(
        [
            replace(template, id=new_entity_id(), version=0, debit=0, credit=0)
            for _ in range(41)
        ]
    )
    ids = [entry.id for entry in drafts]
    total = len(draft.lines) + 41
    models = ModelRepositories().register(Entry)
    detail = Criteria(specification=Specification({"lines": Criteria()}))

    cut = ledger.get(Entry, draft.id, detail=detail)
    assert cut is not None and len(cut.lines) == 40
    unloaded = ledger.get(Entry, draft.id)
    assert unloaded is not None
    with pytest.raises(RelationNotResolved):
        _ = unloaded.lines

    with ledger.context(read_only=True) as unit, models.activate(unit), selects(
        ledger
    ) as lazy:
        posted = [Entry.post_by_id(identity) for identity in ids]
        assert len(posted[0].lines) == total
        expected_events = [accounts_in(entry.recorded_events()[0]) for entry in posted]
    assert len(lazy) == 4

    # Ask for the complete bounded collection for both roots in a single relation query.
    detail = Criteria(
        selection=Condition(field="id", operator=Operator.IN, value=ids),
        specification=Specification(
            {"lines": Criteria(pagination=Pagination(limit=total + 1), count=CountMode.NONE)}
        ),
    )
    with ledger.context(read_only=True) as unit, models.activate(unit), selects(
        ledger
    ) as eager:
        prefetched = {entry.id: entry for entry in Entry.search(detail)}
        assert len(prefetched[draft.id].lines) == total
        for identity, accounts in zip(ids, expected_events, strict=True):
            entry = prefetched[identity]
            entry.post()
            assert accounts_in(entry.recorded_events()[0]) == accounts
    assert len(eager) == 2


def test_lazy_navigation_uses_the_same_scope_as_the_model_search(ledger, new_draft):
    draft = new_draft()
    line = draft.lines[0]
    scoped = ledger.narrowed(
        Criteria(
            selection=Condition(field="id", operator=Operator.IN, value=[draft.id, line.id])
        )
    )
    with scoped.context() as unit, ModelRepositories().register(Entry).activate(unit):
        found = Entry.get(draft.id)
        assert found is not None
        assert [item.id for item in found.lines] == [line.id]
