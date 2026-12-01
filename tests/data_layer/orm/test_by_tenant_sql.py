"""`ByTenant[T]` in a SQL store — one JSON column, `TypedJson(ByTenant[Decimal])` — answering as
the memory store does:

- the column keeps every tenant's value and the default (`@default`); read back whole;
- one tenant's value changed in place (`set`) is written, the others kept;
- criteria filter, order and page by the tenant in play's value — its default where it has
  none — with the same answers memory gives, on SQLite, DuckDB and Postgres (when given).
"""

from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from sqlalchemy import Column, String, text
from sqlalchemy.orm import registry

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.orm import Repository, TypedJson, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Condition, Criteria, Entity, Operator, Pagination, Sort
from sincpro_framework.ddd.by_tenant import ByTenant

from .engines import fresh


@dataclass
class PricedProduct(Entity):
    code: str = ""
    cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])


catalog = registry()
priced_product_table = entity_table(
    "priced_product",
    catalog.metadata,
    Column("code", String(20), nullable=False),
    Column("cost", TypedJson(ByTenant[Decimal]), nullable=False),
)
map_aggregates(catalog, {PricedProduct: priced_product_table})


def in_tenant(tenant: str | None):
    return use_context().scoped(
        {ContextKey.TENANT_ID: tenant, ContextKey.TENANT_IDS: [tenant] if tenant else None}
    )


def products() -> list[PricedProduct]:
    return [
        PricedProduct(
            code="P1",
            cost=ByTenant({"acme": Decimal("10"), "globex": Decimal("30")}, Decimal("5")),
        ),
        PricedProduct(code="P2", cost=ByTenant({"acme": Decimal("20")}, Decimal("15"))),
        PricedProduct(code="P3", cost=ByTenant(default=Decimal("25"))),
        PricedProduct(code="P4", cost=ByTenant({"globex": Decimal("5")})),
    ]


@pytest.fixture(params=["engine", "duckdb"])
def stored(request, engine_url) -> Repository:
    url = engine_url if request.param == "engine" else "duckdb:///:memory:"
    if request.param == "duckdb":
        if engine_url != "sqlite://":
            pytest.skip("DuckDB runs once, beside SQLite")
        pytest.importorskip("duckdb_engine")
        pytest.importorskip("pytz")  # DuckDB answers a timestamp with a time zone through it
    repository = Repository(fresh(url, catalog.metadata))
    with repository.context():
        for product in products():
            repository.save(product)
    return repository


def codes(found) -> list[str]:
    return [one.code for one in found.items]


def test_the_column_keeps_every_tenant_s_value_and_reads_it_back_whole(stored):
    with stored.context() as unit:
        raw = unit.session.execute(
            text("SELECT cost FROM priced_product WHERE code = 'P1'")
        ).scalar_one()
    found = stored.search(PricedProduct, Criteria(order=(Sort(field="code"),)))

    assert "globex" in str(raw) and "@default" in str(raw)
    assert found.items[0].cost == products()[0].cost


def test_one_tenant_s_value_changed_in_place_is_written_and_the_others_kept(stored):
    with in_tenant("acme"):
        with stored.context():
            product = stored.search(
                PricedProduct, Criteria(selection=Condition(field="code", value="P1"))
            ).items[0]
            product.cost.set(Decimal("11"))
            stored.save(product)
    again = stored.search(
        PricedProduct, Criteria(selection=Condition(field="code", value="P1"))
    )

    assert again.items[0].cost.values == {"acme": Decimal("11"), "globex": Decimal("30")}


CASES = [
    Criteria(selection=Condition(field="cost", operator=Operator.GT, value=12)),
    Criteria(selection=Condition(field="cost", operator=Operator.BETWEEN, value=[5, 20])),
    Criteria(selection=Condition(field="cost", operator=Operator.IS_NULL, value=True)),
    Criteria(order=(Sort(field="cost"), Sort(field="code"))),
    Criteria(order=(Sort(field="cost", descending=True), Sort(field="code"))),
]


@pytest.mark.parametrize("tenant", ["acme", "globex", None])
@pytest.mark.parametrize("criteria", CASES, ids=["gt", "between", "is-null", "asc", "desc"])
def test_criteria_answer_as_memory_does_by_the_tenant_in_play_s_value(
    stored, tenant, criteria
):
    memory = MemoryRepository().add(*products())

    with in_tenant(tenant):
        from_sql = codes(stored.search(PricedProduct, criteria))
        from_memory = codes(memory.search(PricedProduct, criteria))

    if criteria.order:
        assert from_sql == from_memory
    else:
        assert sorted(from_sql) == sorted(from_memory)


def test_a_keyset_page_resumes_after_the_tenant_in_play_s_value(stored):
    criteria = Criteria(
        order=(Sort(field="cost"), Sort(field="code")), pagination=Pagination(limit=2)
    )

    with in_tenant("globex"):
        first = stored.search(PricedProduct, criteria)
        assert first.cursor is not None
        second = stored.search(PricedProduct, criteria.resuming_from(first.cursor))

    assert codes(first) + codes(second) == ["P4", "P2", "P3", "P1"]


def test_pluck_answers_the_tenant_in_play_s_value_as_memory_does(stored):
    memory = MemoryRepository().add(*products())
    criteria = Criteria(order=(Sort(field="code"),))

    with in_tenant("globex"):
        from_sql = stored.pluck(PricedProduct, "cost", criteria)
        from_memory = memory.pluck(PricedProduct, "cost", criteria)

    assert (
        from_sql == from_memory == [Decimal("30"), Decimal("15"), Decimal("25"), Decimal("5")]
    )
