"""An order whose `customer_id` is given anew belongs to another customer: the one it was read with
computes nothing of it and judges nothing of it any more. A save never reads, so it says which rule
it left out; inside a unit of work `order.customer` is the new one as soon as it is asked for.

    order.customer_id = "poor"; save(order)
        ->  stored for Poor, and the log says that its credit was not checked
    order.customer_id, order.customer = "poor", poor; save(order)
        ->  refused: Poor has no credit for so much
"""

import pytest
from structlog.testing import capture_logs

from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Criteria, Specification
from sincpro_framework.ddd import exceptions as ddd_exceptions

from .engines import ENGINES, fresh
from .form_models import (
    Customer,
    Line,
    Order,
    Product,
    Store,
    metadata,
    stored_order,
    with_an_order,
)

WITH_WHAT_ITS_RULES_READ = Criteria(
    specification=Specification.model_validate(
        {"customer": {}, "lines": {"specification": {"product": {}, "taxes": {}}}}
    )
)


@pytest.fixture(params=[*ENGINES, pytest.param(None, id="memory")])
def store(request):
    if request.param is None:
        yield with_an_order(MemoryRepository())
        return
    database = fresh(request.param, metadata)
    yield with_an_order(Repository(database))
    database.engine.dispose()


def read_whole(store: Store) -> Order:
    """The order `o1` with its customer, its lines and the product of each."""
    order = store.get(Order, "o1", detail=WITH_WHAT_ITS_RULES_READ)
    assert order is not None and order.customer is not None
    return order


def line_of(order: Order, line_id: str) -> Line:
    return next(one for one in order.lines if one.id == line_id)


def amounts(store: Store) -> dict[str, int]:
    return {one.id: one.amount for one in read_whole(store).lines}


def warnings_of_saving(store: Store, record: Order | Line) -> list[str]:
    """What the log said while `record` was saved."""
    with capture_logs() as logs:
        store.save(record)
    return [one["event"] for one in logs if one["log_level"] == "warning"]


def test_an_order_is_never_judged_by_the_customer_it_no_longer_belongs_to(store: Store):
    """Poor buys up to 100, and Ana, whose order it becomes, up to 1000."""
    order = read_whole(store)
    order.customer_id, order.customer = "poor", store.get(Customer, "poor")
    store.save(order)

    order = read_whole(store)
    order.customer_id = "ana"
    line_of(order, "l1").quantity = 10
    said = warnings_of_saving(store, order)

    assert (stored_order(store).customer_id, stored_order(store).total) == ("ana", 510)
    assert said == [
        "Order.within_the_credit is not checked on save. Order.customer is not the one "
        "customer_id names: assign it beside customer_id, or read it again inside context()"
    ]


def test_a_line_is_never_computed_with_the_product_it_no_longer_sells(store: Store):
    order = read_whole(store)
    line = line_of(order, "l1")
    line.product_id, line.quantity = "lamp", 3
    said = warnings_of_saving(store, order)

    stored = line_of(read_whole(store), "l1")
    assert (stored.product_id, stored.quantity, stored.amount) == ("lamp", 3, 50)
    assert {one.partition(". ")[0] for one in said} == {
        "Line.amount is not recomputed on save, and its stored value may not match"
    }


def test_the_record_assigned_beside_its_key_computes_and_judges(store: Store):
    order = read_whole(store)
    line = line_of(order, "l1")
    line.product_id, line.product = "lamp", store.get(Product, "lamp")
    line.quantity = 3
    assert warnings_of_saving(store, order) == []
    assert amounts(store) == {"l1": 15, "l2": 10}

    order = read_whole(store)
    order.customer_id, order.customer = "poor", store.get(Customer, "poor")
    line_of(order, "l1").quantity = 30
    with pytest.raises(ddd_exceptions.ChecksFailed, match="Poor buys up to 100"):
        store.save(order)


@pytest.mark.parametrize("customer_id", ["ana", None])
def test_a_key_given_anew_is_said_even_when_nobody_read_the_customer(store, customer_id):
    if isinstance(store, MemoryRepository):
        pytest.skip(
            "in memory a record holds what it was assigned: its customer is always read"
        )
    order = stored_order(store)
    order.customer_id = "poor"
    assert len(warnings_of_saving(store, order)) == 1

    order = stored_order(store)
    order.number = "N2"
    assert warnings_of_saving(store, order) == []

    order.customer_id = customer_id
    assert len(warnings_of_saving(store, order)) == 1


def test_an_order_built_by_its_key_alone_is_not_judged_as_one_of_nobody(store: Store):
    said = warnings_of_saving(store, Order(id="o2", customer_id="ana"))
    assert "Order.within_the_credit is not checked on save" in said[0]

    assert warnings_of_saving(store, Order(id="o3")) == []


def test_a_key_emptied_leaves_the_customer_too(store: Store):
    if isinstance(store, MemoryRepository):
        pytest.skip("in memory a customer with no key beside it is the one that was assigned")
    order = read_whole(store)
    order.customer_id = None

    assert (
        "Order.customer is not the one customer_id names"
        in warnings_of_saving(store, order)[0]
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_inside_a_unit_of_work_a_key_given_anew_is_read_when_asked_for(engine):
    database = fresh(engine, metadata)
    store = with_an_order(Repository(database))
    with store.context() as work:
        order = read_whole(work)
        order.customer_id = "poor"
        assert order.customer is not None and order.customer.name == "Poor"

        line = line_of(order, "l1")
        line.product_id = "lamp"
        assert line.product is not None and line.product.price == 5
        assert warnings_of_saving(work, order) == []

    assert amounts(store) == {"l1": 5, "l2": 10}
    database.engine.dispose()


@pytest.mark.parametrize("engine", ENGINES)
def test_inside_a_unit_of_work_what_was_assigned_is_what_is_read(engine):
    """An assignment is the project's word, whatever its key says: it is never read over."""
    database = fresh(engine, metadata)
    store = with_an_order(Repository(database))
    with store.context() as work:
        order = read_whole(work)
        order.customer = work.get(Customer, "poor")
        assert order.customer is not None and order.customer.id == "poor"

        order.customer = None
        assert order.customer is None
    database.engine.dispose()
