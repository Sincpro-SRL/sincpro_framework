"""Gapless numbers: taken in the unit of work that saves what carries them, given back by its
rollback, and never the same twice however many transactions take at once."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import MetaData

from sincpro_framework import exceptions
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.orm import Repository, template_table
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.numbering import DatabaseNumbering
from sincpro_framework.data_layer.repositories import MemoryNumbering

from .engines import fresh
from .ledger_models import Owner, bank, declare

counters = template_table.numbering_table("numbering", bank.metadata)


@pytest.fixture
def ledger(engine_url: str) -> Repository:
    declare()
    return Repository(fresh(engine_url, bank.metadata))


@pytest.fixture
def numbering(ledger: Repository) -> DatabaseNumbering:
    return DatabaseNumbering(ledger.database, counters)


@pytest.fixture(params=["one statement", "update then insert"])
def either_path(request, numbering, monkeypatch) -> DatabaseNumbering:
    """Both ways a counter is taken, on every engine: the upsert, and the path the dialects
    without one take."""
    if request.param == "update then insert":
        monkeypatch.setattr(
            "sincpro_framework.data_layer.orm.sqlalchemy.adapters.numbering.WITH_UPSERT", {}
        )
    return numbering


def test_the_first_numbers_of_a_series_start_at_one(ledger, either_path):
    with ledger.context():
        assert either_path.take("F", count=3) == range(1, 4)
        assert either_path.next_number("F") == 4


def test_n_numbers_are_one_contiguous_run(ledger, either_path):
    with ledger.context():
        either_path.take("F", count=2)
    with ledger.context():
        assert list(either_path.take("F", count=5)) == [3, 4, 5, 6, 7]


def test_each_scope_counts_on_its_own(ledger, either_path):
    with ledger.context():
        assert either_path.next_number("F", scope="branch-1/2026") == 1
        assert either_path.next_number("F", scope="branch-2/2026") == 1
        assert either_path.next_number("F", scope="branch-1/2026") == 2


def test_a_rollback_gives_the_numbers_back(ledger, either_path):
    with ledger.context():
        either_path.take("F", count=10)
    with pytest.raises(RuntimeError):
        with ledger.context() as unit:
            either_path.take("F", count=3)
            unit.save(Owner(name="ana"))
            raise RuntimeError("the invoice failed")

    with ledger.context():
        assert either_path.next_number("F") == 11
    assert ledger.count(Owner).value == 0


def test_outside_a_unit_of_work_a_number_commits_on_its_own_and_says_so(
    numbering, monkeypatch
):
    """Allowed: the caller chose it. Gapless is promised inside the context() that saves what
    carries the number, and the log says that this was not that."""
    told: list[str] = []
    monkeypatch.setattr(
        "sincpro_framework.data_layer.orm.sqlalchemy.adapters.numbering.logger",
        type("Heard", (), {"warning": staticmethod(told.append)})(),
    )

    assert numbering.next_number("F") == 1
    assert numbering.next_number("F") == 2
    assert "leaves a gap" in told[0]


def test_a_read_only_unit_of_work_takes_no_number(ledger, numbering):
    with ledger.context(read_only=True):
        with pytest.raises(exceptions.ProgrammingError, match="read_only"):
            numbering.next_number("F")


def test_at_least_one_number_is_taken(ledger, numbering):
    with ledger.context():
        with pytest.raises(exceptions.ProgrammingError, match="at least one"):
            numbering.take("F", count=0)


def test_transactions_taking_at_once_never_share_a_number(ledger, either_path):
    if ledger.database.engine.dialect.name == "sqlite":
        pytest.skip("an in-memory SQLite has one connection: there is no second transaction")

    def till() -> list[int]:
        taken: list[int] = []
        for _ in range(20):
            with ledger.context():
                taken.extend(either_path.take("F", count=2))
        return taken

    with ThreadPoolExecutor(max_workers=4) as pool:
        runs = [number for run in pool.map(lambda _: till(), range(4)) for number in run]

    assert sorted(runs) == list(range(1, 161))


def test_the_double_counts_the_same_way():
    numbering = MemoryNumbering()
    assert numbering.take("F", count=2) == range(1, 3)
    assert numbering.next_number("F", scope="other") == 1
    assert numbering.next_number("F") == 3


def _taken_in(tenant: str | None, numbering, scope: str = "") -> int:
    with use_context().scoped({ContextKey.TENANT_ID: tenant}):
        return numbering.next_number("F", scope=scope)


def test_a_series_owned_by_the_tenant_numbers_each_tenant_on_its_own(ledger):
    """Every company's invoices start at F-1, and a branch's series lives inside its company's;
    a store that owns nothing keeps one series for everybody, as before."""
    per_tenant = DatabaseNumbering(ledger.database, counters, owned_by=[ContextKey.TENANT_ID])
    shared = DatabaseNumbering(ledger.database, counters)
    with ledger.context():
        assert _taken_in("acme", per_tenant) == 1
        assert _taken_in("globex", per_tenant) == 1
        assert _taken_in("acme", per_tenant) == 2
        assert _taken_in("acme", per_tenant, scope="branch-1") == 1
        assert _taken_in(None, per_tenant) == 1
        assert _taken_in("acme", shared) == 1
        assert _taken_in("globex", shared) == 2


def test_the_double_owns_a_series_the_same_way():
    numbering = MemoryNumbering(owned_by=[ContextKey.TENANT_ID])
    assert _taken_in("acme", numbering) == 1
    assert _taken_in("globex", numbering) == 1
    assert _taken_in("acme", numbering, scope="branch-1") == 1


def test_the_table_is_the_projects_to_declare():
    metadata = MetaData()
    table = template_table.numbering_table("invoice_numbers", metadata)
    assert [column.name for column in table.primary_key] == ["series", "scope"]
