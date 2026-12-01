"""`ByTenant[T]`: a value per tenant — a product's cost per company — read and written in the
tenant in play:

- `current` is the tenant in play's value, the default where it has none or no tenant plays;
  `set` writes one tenant's — the default, with no tenant in play;
- what a use case answers carries the tenant in play's value only — never another company's —;
  what a store keeps carries every tenant's, and reads back whole; a caller sending the map is
  refused: it never writes another company's value;
- the metamodel describes it as its value — a number here —, `by_tenant`, never grouped;
- a form's value sets the tenant in play's alone (`Edit`), the others untouched;
- criteria filter, order and page by the tenant in play's value in memory, and `pluck` and the
  measures read it as SQL does.
"""

from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from pydantic import TypeAdapter, ValidationError

from sincpro_framework import DataTransferObject
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Condition, Criteria, Entity, Operator, Pagination, Sort
from sincpro_framework.ddd.by_tenant import STORED, ByTenant
from sincpro_framework.ddd.editing.editing import apply_values
from sincpro_framework.ddd.entity.presentation import Widget
from sincpro_framework.ddd.metamodel import description_of


@dataclass
class Product(Entity):
    code: str = ""
    cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])


class ResponseProduct(DataTransferObject):
    code: str
    cost: ByTenant[Decimal]


def in_tenant(tenant: str | None, selected: list[str] | None = None):
    return use_context().scoped(
        {
            ContextKey.TENANT_ID: tenant,
            ContextKey.TENANT_IDS: selected or ([tenant] if tenant else None),
        }
    )


def products() -> list[Product]:
    return [
        Product(
            code="P1",
            cost=ByTenant({"acme": Decimal("10"), "globex": Decimal("30")}, Decimal("5")),
        ),
        Product(code="P2", cost=ByTenant({"acme": Decimal("20")}, Decimal("15"))),
        Product(code="P3", cost=ByTenant(default=Decimal("25"))),
        Product(code="P4", cost=ByTenant({"globex": Decimal("5")})),
    ]


def test_each_tenant_reads_its_own_value_and_the_default_where_it_has_none():
    cost = ByTenant({"acme": Decimal("10.50")}, default=Decimal("9"))

    with in_tenant("acme"):
        assert cost.current == Decimal("10.50") and str(cost) == "10.50"
        cost.set(Decimal("11"))
    with in_tenant("globex"):
        assert cost.current == Decimal("9")
        cost.set(Decimal("12"))
        cost.set(None, tenant="acme")
    assert cost.current == Decimal("9")
    assert cost.values == {"globex": Decimal("12")} and cost.of("acme") == Decimal("9")
    cost.set(Decimal("1"))
    assert cost.default == Decimal("1") and cost.of("acme") == Decimal("1")


def test_an_answer_carries_the_tenant_in_play_s_value_and_never_another_company_s():
    product = products()[0]

    with in_tenant("acme", ["acme", "globex"]):
        answered = ResponseProduct(code="P1", cost=product.cost).model_dump_json()
    with in_tenant(None):
        nobody = ResponseProduct(code="P1", cost=product.cost).model_dump(mode="json")

    assert answered == '{"code":"P1","cost":"10"}'
    assert nobody["cost"] == "5"
    assert ResponseProduct.model_json_schema()["properties"]["cost"]["anyOf"][-1] == {
        "type": "null"
    }


def test_a_store_keeps_every_tenant_s_value_and_reads_it_back_whole():
    adapter = TypeAdapter(ByTenant[Decimal])
    cost = products()[0].cost

    with in_tenant("acme"):
        kept = adapter.dump_python(cost, mode="json", context={STORED: True})
        read = adapter.validate_python(kept, context={STORED: True})

    assert kept == {"acme": "10", "globex": "30", "@default": "5"}
    assert read == cost


def test_a_caller_sending_the_map_never_writes_another_company_s_value():
    adapter = TypeAdapter(ByTenant[Decimal])

    with in_tenant("acme"):
        with pytest.raises(ValidationError):
            adapter.validate_python({"globex": "0", "@default": "0"})
        with pytest.raises(ValidationError):
            adapter.validate_json(b'{"globex": "0"}')
        sent = adapter.validate_json(b'"12"')

    assert sent.values == {"acme": Decimal("12")} and sent.default is None


def test_the_metamodel_describes_it_as_its_value_per_tenant_never_grouped():
    cost = description_of(Product).fields["cost"]

    assert (cost.type.value, cost.widget, cost.exact) == ("number", Widget.BY_TENANT, True)
    assert cost.sortable and cost.nullable and not cost.groupable and cost.aggregates == ()
    assert cost.accepts(Operator.GT) and cost.accepts(Operator.IS_NULL)


def test_a_form_s_value_sets_the_tenant_in_play_s_alone():
    product = products()[0]

    with in_tenant("acme"):
        changed = apply_values(product, {"cost": "11"})

    assert changed == ("cost",)
    assert product.cost.values == {"acme": Decimal("11"), "globex": Decimal("30")}
    assert product.cost.default == Decimal("5")


def test_with_no_tenant_in_play_a_form_s_value_sets_the_default():
    product = products()[0]

    with in_tenant(None):
        apply_values(product, {"cost": "7"})

    assert product.cost.default == Decimal("7")
    assert product.cost.values == {"acme": Decimal("10"), "globex": Decimal("30")}


def codes(found) -> list[str]:
    return [one.code for one in found.items]


@pytest.mark.parametrize(
    ("tenant", "above_twelve", "ascending"),
    [
        ("acme", ["P2", "P3"], ["P4", "P1", "P2", "P3"]),
        ("globex", ["P1", "P2", "P3"], ["P4", "P2", "P3", "P1"]),
        (None, ["P2", "P3"], ["P4", "P1", "P2", "P3"]),
    ],
)
def test_criteria_filter_and_order_by_the_tenant_in_play_s_value(
    tenant, above_twelve, ascending
):
    repository = MemoryRepository().add(*products())
    order = (Sort(field="cost"), Sort(field="code"))

    with in_tenant(tenant):
        found = repository.search(
            Product,
            Criteria(selection=Condition(field="cost", operator=Operator.GT, value=12)),
        )
        ordered = repository.search(Product, Criteria(order=order))

    assert sorted(codes(found)) == above_twelve
    assert codes(ordered) == ascending


def test_a_keyset_page_resumes_after_the_tenant_in_play_s_value():
    repository = MemoryRepository().add(*products())
    criteria = Criteria(
        order=(Sort(field="cost"), Sort(field="code")), pagination=Pagination(limit=2)
    )

    with in_tenant("globex"):
        first = repository.search(Product, criteria)
        assert first.cursor is not None
        second = repository.search(Product, criteria.resuming_from(first.cursor))

    assert codes(first) + codes(second) == ["P4", "P2", "P3", "P1"]


def test_pluck_and_the_measures_read_the_tenant_in_play_s_value():
    repository = MemoryRepository().add(*products())

    with in_tenant("globex"):
        plucked = repository.pluck(Product, "cost", Criteria(order=(Sort(field="code"),)))
        summed = repository.measures(Product, None, total=("sum", "cost"))

    assert plucked == [Decimal("30"), Decimal("15"), Decimal("25"), Decimal("5")]
    assert summed == {"total": Decimal("75")}
