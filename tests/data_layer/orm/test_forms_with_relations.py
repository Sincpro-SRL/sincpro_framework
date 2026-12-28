"""A form works on the record whole: whatever door it takes — a preview, a draft, a save, an
import —, the parts the record owns are every one there is, what nobody read is never told and
never taken out, and what is computed, judged and shown is of the records its keys name now.
"""

import json

import pytest
from sqlalchemy import event

from sincpro_framework import UseFramework
from sincpro_framework.common.failures import problem_of
from sincpro_framework.context import use_context
from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    EditAction,
    EntityCollection,
    ImportFormat,
    ResponseImport,
    ResponsePreviewEntity,
    Specification,
    Through,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.repositories.data_filters import DataFilter, DataFilters

from .engines import ENGINES, fresh
from .form_models import (
    CommandEditOrder,
    CommandEditParcel,
    CommandImportOrders,
    Customer,
    Item,
    Label,
    Line,
    Order,
    Parcel,
    Product,
    QueryGetOrder,
    QueryGetParcel,
    QueryListOrders,
    QueryListParcels,
    QueryPreviewOrder,
    ResponseEditOrder,
    ResponseEditParcel,
    ResponseOrder,
    ResponseOrders,
    ResponseParcel,
    ResponseParcels,
    Store,
    metadata,
    sales_desk,
    stored_items,
    stored_lines,
    stored_order,
    with_an_order,
)

WHOLE_PARCEL = Criteria(
    specification=Specification.model_validate({"number": {}, "carrier": {}, "items": {}})
)


@pytest.fixture(params=[*ENGINES, pytest.param(None, id="memory")])
def store(request):
    if request.param is None:
        yield with_an_order(MemoryRepository())
        return
    database = fresh(request.param, metadata)
    yield with_an_order(Repository(database))
    database.engine.dispose()


@pytest.fixture
def desk(store):
    desk = sales_desk(store)
    with desk.context({"user_id": "ana"}):
        yield desk


# --- the parts of a record are whole ---------------------------------------------------------


def test_a_draft_of_the_header_leaves_the_taxes_of_every_line(store: Store, desk):
    drafted = desk(
        CommandEditOrder(id="o1", values={"number": "N2"}, changed=["number"]),
        ResponseEditOrder,
    )
    desk(
        CommandEditOrder(id="o1", version=drafted.draft.version, action=EditAction.SAVE),
        ResponseEditOrder,
    )

    assert stored_order(store).number == "N2"
    assert stored_lines(store) == {"l1": ("desk", 1, 50, [3, 13]), "l2": ("lamp", 2, 10, [])}


def test_lines_as_a_preview_answered_them_are_saved_with_their_taxes(store: Store, desk):
    lines = [{"id": "l1", "quantity": 4}, {"id": "l2", "quantity": 2}]
    previewed = desk(
        QueryPreviewOrder(id="o1", values={"lines": lines}, changed=["lines"]),
        ResponsePreviewEntity,
    )
    desk(
        CommandEditOrder(
            id="o1",
            values={"lines": previewed.values["lines"]},
            changed=["lines"],
            action=EditAction.SAVE,
        ),
        ResponseEditOrder,
    )

    assert stored_lines(store) == {"l1": ("desk", 4, 200, [3, 13]), "l2": ("lamp", 2, 10, [])}


@pytest.mark.parametrize("action", [EditAction.SAVE, EditAction.SAVE_DRAFT])
def test_an_order_of_more_lines_than_a_page_is_edited_whole(store: Store, desk, action):
    store.save(
        Order(
            id="long",
            lines=[
                Line(id=f"long{number:02}", order_id="long", product_id="desk", quantity=1)
                for number in range(60)
            ],
        )
    )
    lines = [{"id": f"long{number:02}", "quantity": 1} for number in range(1, 60)]
    lines[0]["quantity"] = 5
    lines.append({"product_id": "lamp", "quantity": 3})

    answered = desk(
        CommandEditOrder(
            id="long", values={"lines": lines}, changed=["lines"], action=action
        ),
        ResponseEditOrder,
    )
    if answered.draft is not None:
        desk(
            CommandEditOrder(
                id="long", version=answered.draft.version, action=EditAction.SAVE
            ),
            ResponseEditOrder,
        )

    stored = stored_lines(store, "long")
    assert len(stored) == 60 and "long00" not in stored
    assert stored["long01"] == ("desk", 5, 250, [])
    assert ("lamp", 3, 15, []) in stored.values()
    assert stored_order(store, "long").total == 250 + 58 * 50 + 15


def test_a_draft_saves_only_the_lists_the_form_changed(store: Store, desk):
    with_a_number = desk(
        CommandEditOrder(id="o1", values={"number": "N2"}, changed=["number"]),
        ResponseEditOrder,
    )
    saved = use_context().drafts().read("sales_desk.Order:o1")
    assert saved is not None and saved.values["number"] == "N2"
    assert "lines" not in saved.values and "labels" not in saved.values

    lines = [{"id": "l1", "quantity": 1}, {"id": "l2", "quantity": 9}]
    desk(
        CommandEditOrder(
            id="o1",
            values={"lines": lines},
            changed=["lines"],
            version=with_a_number.draft.version,
        ),
        ResponseEditOrder,
    )
    saved = use_context().drafts().read("sales_desk.Order:o1")
    assert saved is not None
    assert [(one["id"], one["quantity"]) for one in saved.values["lines"]] == [
        ("l1", 1),
        ("l2", 9),
    ]
    assert "taxes" not in saved.values["lines"][0]


# --- an empty list says something only when it can -------------------------------------------


def test_an_empty_list_of_what_nobody_read_takes_nothing_out(store: Store, desk):
    """The parcel's reading names no items: a client whose class fills them with nothing sends an
    empty list back, and saves the number."""
    answered = desk(
        CommandEditParcel(
            id="p1",
            values={"number": "P2", "items": []},
            changed=["number"],
            action=EditAction.SAVE,
        ),
        ResponseEditParcel,
    )

    assert answered.parcel.number == "P2"
    assert stored_items(store) == ["book", "pen"]


@pytest.mark.parametrize("action", [EditAction.SAVE, EditAction.SAVE_DRAFT])
def test_an_empty_list_the_form_changed_takes_every_record_out(store: Store, desk, action):
    answered = desk(
        CommandEditParcel(id="p1", values={"items": []}, changed=["items"], action=action),
        ResponseEditParcel,
    )
    if answered.draft is not None:
        drafted = desk(
            QueryGetParcel(id="p1", draft=True, criteria=WHOLE_PARCEL), ResponseParcel
        )
        assert drafted.parcel.items.items == ()
        assert stored_items(store) == ["book", "pen"]
        desk(
            CommandEditParcel(
                id="p1", version=answered.draft.version, action=EditAction.SAVE
            ),
            ResponseEditParcel,
        )

    assert stored_items(store) == []


def test_the_taxes_of_a_line_taken_out_in_a_draft_are_out_when_it_is_saved(
    store: Store, desk
):
    lines = [{"id": "l1", "quantity": 1, "taxes": []}, {"id": "l2", "quantity": 2}]
    drafted = desk(
        CommandEditOrder(id="o1", values={"lines": lines}, changed=["lines"]),
        ResponseEditOrder,
    )
    saved = use_context().drafts().read("sales_desk.Order:o1")
    assert saved is not None
    assert saved.values["lines"][0]["taxes"] == {
        "items": [],
        "count": {"value": 2, "exact": True},
        "cursor": None,
    }

    desk(
        CommandEditOrder(id="o1", version=drafted.draft.version, action=EditAction.SAVE),
        ResponseEditOrder,
    )
    assert stored_lines(store)["l1"] == ("desk", 1, 50, [])


def test_a_draft_that_wrote_an_unread_list_as_empty_takes_nothing_out(store: Store, desk):
    """What a draft held when a relation nobody read was written as an empty list: the list was
    never emptied, and the draft is still readable and savable."""
    empty = {"items": [], "count": {"value": 0, "exact": True}, "cursor": None}
    line = {"id": "l1", "quantity": 3, "taxes": empty}
    draft = (
        use_context()
        .drafts()
        .save("sales_desk.Order:o1", {"number": "N2", "lines": [line]}, 1, 0)
    )
    read = desk(QueryGetOrder(id="o1", draft=True), ResponseOrder)
    assert [tax.rate for tax in read.order.lines[0].taxes] != []

    desk(
        CommandEditOrder(id="o1", version=draft.version, action=EditAction.SAVE),
        ResponseEditOrder,
    )
    assert stored_lines(store) == {"l1": ("desk", 3, 150, [3, 13])}


# --- what a form is told ---------------------------------------------------------------------


def test_a_draft_is_read_with_its_lines_and_its_customer(store: Store, desk):
    desk(
        CommandEditParcel(id="p1", values={"number": "P2"}, changed=["number"]),
        ResponseEditParcel,
    )
    one = desk(QueryGetParcel(id="p1", draft=True, criteria=WHOLE_PARCEL), ResponseParcel)
    several = desk(QueryListParcels(drafts=True, criteria=WHOLE_PARCEL), ResponseParcels)

    for written in (
        one.model_dump(mode="json")["parcel"],
        several.model_dump(mode="json")["parcels"][0],
    ):
        assert written["number"] == "P2"
        assert written["carrier"]["name"] == "Fast"
        assert sorted(item["name"] for item in written["items"]["items"]) == ["book", "pen"]


def test_the_answer_of_an_edit_leaves_out_what_nobody_read(desk, store: Store):
    answered = desk(
        CommandEditParcel(
            id="p1", values={"number": "P2"}, changed=["number"], action=EditAction.SAVE
        ),
        ResponseEditParcel,
    )
    written = answered.model_dump(mode="json")["parcel"]

    assert (written["number"], written["carrier_id"]) == ("P2", "fast")
    assert "carrier" not in written
    if isinstance(store, Repository):
        assert "items" not in written


def test_the_answer_of_an_edit_tells_the_lines_and_theirs(desk):
    answered = desk(
        CommandEditOrder(id="o1", values={"number": "N2"}, changed=["number"]),
        ResponseEditOrder,
    )
    written = answered.model_dump(mode="json")["order"]

    assert written["customer"] == {"id": "ana", "name": "Ana"}
    assert [label["id"] for label in written["labels"]] == ["urgent"]
    lines = {line["id"]: line for line in written["lines"]}
    assert sorted(tax["rate"] for tax in lines["l1"]["taxes"]) == [3, 13]
    assert lines["l2"]["taxes"] == []


def test_a_read_says_nothing_of_what_it_did_not_ask_of_a_line(desk):
    """A list of lines with no taxes said «no taxes» of lines whose taxes nobody read."""
    asked = Criteria(specification=Specification.model_validate({"lines": {}}))
    written = desk(QueryGetOrder(id="o1", criteria=asked), ResponseOrder).model_dump(
        mode="json"
    )
    line = written["order"]["lines"]["items"][0]

    assert "taxes" not in line and "product" not in line
    assert {"id", "product_id", "quantity", "amount"} <= line.keys()


# --- what the keys name now ------------------------------------------------------------------


def test_the_amount_of_a_line_is_of_the_product_the_form_chose(store: Store, desk):
    lines = [
        {"id": "l1", "product_id": "lamp", "quantity": 1},
        {"product_id": "desk", "quantity": 2},
    ]
    previewed = desk(
        QueryPreviewOrder(id="o1", values={"lines": lines}, changed=["lines"]),
        ResponsePreviewEntity,
    )
    assert [line["amount"] for line in previewed.values["lines"]] == [5, 100]
    assert previewed.values["total"] == 105

    desk(
        CommandEditOrder(
            id="o1", values={"lines": lines}, changed=["lines"], action=EditAction.SAVE
        ),
        ResponseEditOrder,
    )
    assert sorted(stored_lines(store).values()) == [
        ("desk", 2, 100, []),
        ("lamp", 1, 5, [3, 13]),
    ]
    assert stored_order(store).total == 105


def test_a_new_order_is_computed_with_the_products_it_names(store: Store, desk):
    values = {
        "number": "N9",
        "customer_id": "ana",
        "lines": [{"product_id": "desk", "quantity": 3}],
    }
    previewed = desk(QueryPreviewOrder(values=values), ResponsePreviewEntity)
    assert previewed.values["total"] == 150

    desk(CommandEditOrder(id="o9", values=values, action=EditAction.SAVE), ResponseEditOrder)
    assert [line[:3] for line in stored_lines(store, "o9").values()] == [("desk", 3, 150)]


def test_a_rule_judges_the_customer_the_form_chose(store: Store, desk):
    """Ana buys up to 1,000 and Poor up to 100: an order of 500 is Ana's."""
    lines = [{"id": "l1", "quantity": 10}]
    desk(
        CommandEditOrder(
            id="o1", values={"lines": lines}, changed=["lines"], action=EditAction.SAVE
        ),
        ResponseEditOrder,
    )
    chosen = {"customer_id": "poor"}
    previewed = desk(
        QueryPreviewOrder(id="o1", values=chosen, changed=["customer_id"]),
        ResponsePreviewEntity,
    )
    assert [one.message for one in previewed.warnings] == ["Poor buys up to 100"]
    assert previewed.values["customer"] == {"id": "poor", "name": "Poor"}

    refused = pytest.raises(ddd_exceptions.ClientError, match="Poor buys up to 100")
    with refused, store.context():
        desk(
            CommandEditOrder(
                id="o1", values=chosen, changed=["customer_id"], action=EditAction.SAVE
            ),
            ResponseEditOrder,
        )
    assert stored_order(store).customer_id == "ana"


def test_a_change_of_a_key_reaches_what_reads_the_record_it_names():
    """What a client asks before it asks for a preview."""
    assert model_of(Order).foreign_keys == {"customer": ("customer_id", "id")}
    fields = MemoryRepository().definition(Order).fields
    assert fields["customer_id"].affects == fields["customer"].affects == ["days"]
    assert fields["customer_id"].judged_by == ["within_the_credit"]
    assert model_of(Line).affects["product_id"] == ("amount",)


def test_the_days_the_customer_pays_in_are_proposed_and_the_typed_ones_stay(
    store: Store, desk
):
    chosen = {"customer_id": "poor"}
    previewed = desk(
        QueryPreviewOrder(id="o1", values=chosen, changed=["customer_id"]),
        ResponsePreviewEntity,
    )
    assert previewed.values["days"] == 5

    drafted = desk(
        CommandEditOrder(id="o1", values=chosen, changed=["customer_id"]), ResponseEditOrder
    )
    assert drafted.order.days == 5
    typed = desk(
        CommandEditOrder(
            id="o1", values={"days": 9}, changed=["days"], version=drafted.draft.version
        ),
        ResponseEditOrder,
    )
    desk(
        CommandEditOrder(id="o1", version=typed.draft.version, action=EditAction.SAVE),
        ResponseEditOrder,
    )
    stored = stored_order(store)
    assert (stored.customer_id, stored.days) == ("poor", 9)


def test_a_draft_that_chose_another_customer_shows_it(desk):
    drafted = desk(
        CommandEditOrder(id="o1", values={"customer_id": "poor"}, changed=["customer_id"]),
        ResponseEditOrder,
    )
    read = desk(QueryGetOrder(id="o1", draft=True), ResponseOrder)
    listed = desk(QueryListOrders(drafts=True), ResponseOrders)

    for written in (
        drafted.model_dump(mode="json")["order"],
        read.model_dump(mode="json")["order"],
        listed.model_dump(mode="json")["orders"][0],
    ):
        assert written["customer"] == {"id": "poor", "name": "Poor"}


def test_a_customer_no_longer_named_is_none(desk):
    previewed = desk(
        QueryPreviewOrder(id="o1", values={"customer_id": None}, changed=["customer_id"]),
        ResponsePreviewEntity,
    )
    assert previewed.values["customer"] is None


def test_an_import_computes_with_the_products_its_rows_name(store: Store, desk):
    rows = [
        {"id": "o1", "lines": [{"id": "l1", "product_id": "lamp", "quantity": 4}]},
        {"id": "o2", "lines": [{"id": "n1", "product_id": "desk", "quantity": 2}]},
    ]
    content = "\n".join(json.dumps(one) for one in rows).encode()

    answered = desk(
        CommandImportOrders(content=content, format=ImportFormat.JSON_LINES), ResponseImport
    )

    assert (answered.created, answered.updated, answered.skipped) == (1, 1, [])
    assert stored_lines(store)["l1"] == ("lamp", 4, 20, [3, 13])
    assert stored_lines(store, "o2") == {"n1": ("desk", 2, 100, [])}


def test_an_import_finds_every_line_of_a_long_order(store: Store, desk):
    names = [f"long{number:02}" for number in range(60)]
    store.save(
        Order(
            id="long",
            lines=[Line(id=name, order_id="long", product_id="desk") for name in names],
        )
    )
    lines = [{"id": name, "quantity": 1} for name in names]
    lines[59]["quantity"] = 2
    content = json.dumps({"id": "long", "lines": lines}).encode()

    asked = CommandImportOrders(content=content, format=ImportFormat.JSON_LINES)
    first, again = desk(asked, ResponseImport), desk(asked, ResponseImport)

    assert (first.updated, first.skipped) == (1, [])
    assert (again.updated, again.unchanged) == (0, 1)
    assert stored_order(store, "long").total == 61 * 50


# --- the records of other aggregates ----------------------------------------------------------


def test_the_customer_a_form_sends_back_is_never_edited(store: Store, desk):
    """A form reads the customer beside its key, the product beside a line's, and sends them back."""
    written = {"id": "desk", "name": "written by the form", "price": 1}
    values = {
        "number": "N2",
        "customer": {"id": "ana", "name": "written by the form"},
        "lines": [{"id": "l1", "product_id": "desk", "product": written}, {"id": "l2"}],
    }
    with store.context():
        desk(
            CommandEditOrder(id="o1", values=values, action=EditAction.SAVE),
            ResponseEditOrder,
        )

    assert stored_order(store).number == "N2"
    ana, product = store.get(Customer, "ana"), store.get(Product, "desk")
    assert ana is not None and ana.name == "Ana"
    assert product is not None and (product.name, product.price) == ("Desk", 50)
    assert stored_lines(store)["l1"] == ("desk", 1, 50, [3, 13])


def test_the_labels_a_reading_answered_are_named_by_their_ids(store: Store, desk):
    """The page of a many-to-many sent back: its records are the stored ones, never edited."""
    labels = {
        "items": [{"id": "urgent", "name": "written by the form"}, {"id": "gift"}],
        "count": {"value": 2, "exact": True},
        "cursor": None,
    }
    desk(
        CommandEditOrder(
            id="o1", values={"labels": labels}, changed=["labels"], action=EditAction.SAVE
        ),
        ResponseEditOrder,
    )

    with store.context() as repository:
        order = repository.get(Order, "o1")
        assert order is not None
        assert sorted(label.id for label in order.labels) == ["gift", "urgent"]
    urgent = store.get(Label, "urgent")
    assert urgent is not None and urgent.name == "Urgent"


# --- what the reader may see -------------------------------------------------------------------


class NoCosts(FieldAccess):
    """Whoever sells never reads what a line costs."""

    def unreadable(self, aggregate: type) -> frozenset[str]:
        return frozenset({"cost"}) if aggregate is Line else frozenset()


def test_a_form_never_tells_a_field_its_reader_may_not_read(desk):
    lines = [{"id": "l1", "quantity": 4}, {"id": "l2", "quantity": 2}]
    with FieldAccess.applied(NoCosts()):
        previewed = desk(
            QueryPreviewOrder(id="o1", values={"lines": lines}, changed=["lines"]),
            ResponsePreviewEntity,
        )
        drafted = desk(
            CommandEditOrder(id="o1", values={"lines": lines}, changed=["lines"]),
            ResponseEditOrder,
        ).model_dump(mode="json")

    for line in (*previewed.values["lines"], *drafted["order"]["lines"]):
        assert "cost" not in line and "quantity" in line


class OnlyTheNorth(DataFilter):
    """The orders of the customers of the north."""

    name = "only_the_north"

    def criteria(self, aggregate: type) -> Criteria | None:
        if aggregate is not Order:
            return None
        north = Condition(field="region", value="north")
        return Criteria(selection=Through(through="customer", selection=north))


def test_a_draft_is_judged_by_the_customer_it_chose(desk):
    """A draft that takes the order out of the reader's reach is not told, nor listed."""
    desk(
        CommandEditOrder(id="o1", values={"number": "N2"}, changed=["number"]),
        ResponseEditOrder,
    )
    with DataFilters.applied(OnlyTheNorth()):
        assert desk(QueryGetOrder(id="o1", draft=True), ResponseOrder).order.number == "N2"
        assert len(desk(QueryListOrders(drafts=True), ResponseOrders).orders) == 1

    version = desk(QueryGetOrder(id="o1", draft=True), ResponseOrder).draft.version
    desk(
        CommandEditOrder(
            id="o1", values={"customer_id": "poor"}, changed=["customer_id"], version=version
        ),
        ResponseEditOrder,
    )
    with DataFilters.applied(OnlyTheNorth()):
        with pytest.raises(ddd_exceptions.AggregateNotFound):
            desk(QueryGetOrder(id="o1", draft=True), ResponseOrder)
        assert desk(QueryListOrders(drafts=True), ResponseOrders).orders == []


def test_drafts_are_found_by_a_field_of_the_customer_they_chose(desk):
    desk(
        CommandEditOrder(id="o1", values={"customer_id": "poor"}, changed=["customer_id"]),
        ResponseEditOrder,
    )
    of_the = {
        region: Criteria(
            selection=Through(
                through="customer", selection=Condition(field="region", value=region)
            )
        )
        for region in ("north", "south")
    }

    assert (
        len(
            desk(
                QueryListOrders(drafts=True, criteria=of_the["south"]), ResponseOrders
            ).orders
        )
        == 1
    )
    assert (
        desk(QueryListOrders(drafts=True, criteria=of_the["north"]), ResponseOrders).orders
        == []
    )


# --- what it costs -------------------------------------------------------------------------------


@pytest.fixture
def statements(store: Store):
    """What the database was asked while the test ran."""
    if not isinstance(store, Repository):
        pytest.skip("a store in memory runs no statement")
    asked: list[str] = []

    def heard(connection, cursor, statement, parameters, context, executemany):
        asked.append(statement)

    event.listen(store.database.engine, "before_cursor_execute", heard)
    yield asked
    event.remove(store.database.engine, "before_cursor_execute", heard)


def test_a_preview_inside_a_unit_of_work_reads_what_one_outside_reads(
    store: Store, desk: UseFramework, statements
):
    """Inside a block touching a relation reads it: a preview touched the customer, its orders,
    theirs, and went on."""
    asked = QueryPreviewOrder(id="o1", values={"number": "N2"}, changed=["number"])
    statements.clear()
    desk(asked, ResponsePreviewEntity)
    outside = len(statements)
    with store.context():
        statements.clear()
        desk(asked, ResponsePreviewEntity)
        assert len(statements) == outside


def test_drafts_are_listed_in_as_many_statements_as_one(
    store: Store, desk: UseFramework, statements
):
    numbers = [f"many{number}" for number in range(12)]
    store.save([Order(id=one, number=one, customer_id="ana") for one in numbers])
    asked: list[int] = []
    for number, one in enumerate(numbers):
        desk(
            CommandEditOrder(id=one, values={"customer_id": "poor"}, changed=["customer_id"]),
            ResponseEditOrder,
        )
        if number in (0, 11):
            statements.clear()
            written = desk(QueryListOrders(drafts=True), ResponseOrders).model_dump(
                mode="json"
            )
            listed = [order["customer"]["name"] for order in written["orders"]]
            assert listed == ["Poor"] * (number + 1)
            asked.append(len(statements))

    assert asked[0] == asked[1]


# --- a record in hand ------------------------------------------------------------------------------


def test_a_collection_sent_back_whole_is_the_one_it_was_read_as(store: Store, desk):
    """The page a reading answered, with an item taken out of it and its count as it came."""
    page = desk(QueryGetParcel(id="p1", criteria=WHOLE_PARCEL), ResponseParcel).model_dump(
        mode="json"
    )["parcel"]["items"]
    page["items"] = [one for one in page["items"] if one["name"] == "book"]
    desk(
        CommandEditParcel(
            id="p1", values={"items": page}, changed=["items"], action=EditAction.SAVE
        ),
        ResponseEditParcel,
    )

    assert stored_items(store) == ["book"]


def test_a_page_of_the_items_is_refused_and_nothing_is_lost(store: Store, desk):
    more = [Item(id=f"i{number}", name=f"i{number}") for number in range(50)]
    with store.context() as repository:
        parcel = repository.get(Parcel, "p1")
        assert parcel is not None
        parcel.items = EntityCollection.whole([*parcel.items, *more])
        repository.save(parcel)
    page = desk(QueryGetParcel(id="p1", criteria=WHOLE_PARCEL), ResponseParcel).model_dump(
        mode="json"
    )["parcel"]["items"]
    if page["cursor"] is None:
        page["cursor"] = "the page a store that cuts it would answer"

    with pytest.raises(ddd_exceptions.InvalidValue, match="sent as a page") as refused:
        desk(
            CommandEditParcel(id="p1", values={"items": page}, action=EditAction.SAVE),
            ResponseEditParcel,
        )
    assert problem_of(refused.value).errors[0].pointer == "#/values/items"
    assert len(stored_items(store)) == 52
