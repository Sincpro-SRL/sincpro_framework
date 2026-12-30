"""Record rules and field rules — what a caller may touch of the data itself, applied by the guard
to every call, for the identity in play:

- each caller reads the records its rules grant — a seller its own, a supervisor every one —,
  never one a rule every caller is held to keeps out, and one meeting no grant reads none;
- every read is narrowed — `Search`, `Get`, `GetMany`, `LiteralSearch`, `PreviewEntity`,
  `DomainEvents`, an export, an `Edit`, a `Delete`, the project's own reads —, on memory and on
  SQL alike; a record written outside the rules is refused, and so is one written under the
  identity of another caller's record: it is never overwritten;
- a provider's `scope()` holds beside the rules; the system reads every record; `scope_of`
  answers what every read applies, for a read by hand;
- a field the caller may not read is left out of every answer, a preview and a new record's
  defaults included; a filter on it is dropped, an order or a pluck by it refused; a form never
  changes a field the caller may not change, nor one it may not read — a stored record or a new
  one;
- `describe()` lists the rules; `verify()` names a rule over a field the aggregate lacks, and a
  form hint over a field more restricted than the one it covers.
"""

import json
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Boolean, Column, Numeric, String
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.context import use_context
from sincpro_framework.data_layer.caching import QueryCachePolicy
from sincpro_framework.data_layer.caching.services.query_caching import QueryCaching
from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.ddd import (
    ArchivableMixin,
    ChangeTrackingMixin,
    Condition,
    Criteria,
    Delete,
    DomainEvent,
    DomainEvents,
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    EntityReads,
    Export,
    ExportFormat,
    Get,
    GetMany,
    LiteralSearch,
    Operator,
    Presentation,
    PreviewEntity,
    ResponseEdit,
    ResponsePaginatedQuery,
    ResponsePreviewEntity,
    ResponseRecord,
    ResponseRecords,
    Search,
    Sort,
    Specification,
    Streamed,
    When,
    apply_values,
)
from sincpro_framework.ddd.exceptions import (
    AggregateNotFound,
    DuplicateAggregate,
    InvalidValue,
)
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.references import (
    EntityRefResolution,
    EntityRefs,
    Resolve,
    ResponseResolve,
)
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.auth import (
    AccessControl,
    AuthProvider,
    Credentials,
    Identity,
    Permission,
    security,
)
from sincpro_framework.plugins.auth.access_control.services.data_access import scopes
from sincpro_framework.plugins.auth.common.domain import exceptions as auth_exceptions
from sincpro_framework.plugins.auth.server.adapters.resolving_provider import (
    ResolvingProvider,
)
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider
from sincpro_framework.test_environment.unit import granting
from tests.data_layer.orm.engines import ENGINES, fresh


class SalesPermission(Permission):
    SELL = "sales.sell"
    SUPERVISE = "sales.supervise"
    READ_MARGIN = "sales.margin.read"
    SET_PRICE = "sales.price.set"


@dataclass
class SalesOrder(Entity):
    number: str = ""
    seller_id: str = ""
    private: bool = False
    margin: Decimal = Decimal("0")
    price: Decimal = Decimal("0")


class ResponseOrder(ResponseRecord):
    order: SalesOrder


class ResponseOrders(ResponsePaginatedQuery):
    orders: list[SalesOrder]


class ResponseManyOrders(ResponseRecords):
    orders: list[SalesOrder]


class ResponseEditOrder(ResponseEdit):
    order: SalesOrder


class ResponsePreviewOrder(ResponsePreviewEntity):
    pass


class ResponseOrderEvents(ResponsePaginatedQuery):
    events: list[DomainEvent]


class QueryGetOrder(Get[SalesOrder, ResponseOrder]):
    pass


class QueryGetManyOrders(GetMany[SalesOrder, ResponseManyOrders]):
    pass


class QueryListOrders(Search[SalesOrder, ResponseOrders]):
    pass


class QuerySelectOrders(LiteralSearch[SalesOrder, ResponseOrders]):
    pass


class QueryOrderEvents(DomainEvents[SalesOrder, ResponseOrderEvents]):
    pass


class QueryExportOrders(Export[SalesOrder, Streamed]):
    pass


class QueryPreviewOrder(PreviewEntity[SalesOrder, ResponsePreviewOrder]):
    pass


class CommandEditOrder(Edit[SalesOrder, ResponseEditOrder]):
    action: EditAction = EditAction.SAVE


class CommandDeleteOrder(Delete[SalesOrder]):
    pass


class QueryNumbers(ReadOnly):
    pass


class QueryMargins(ReadOnly):
    pass


class ResponseValues(DataTransferObject):
    values: list[Any]


class CommandOpenOrder(DataTransferObject):
    number: str
    seller_id: str


warehouse = registry()
sales_order_table = entity_table(
    "sales_order",
    warehouse.metadata,
    Column("number", String(20), nullable=False),
    Column("seller_id", String(40), nullable=False),
    Column("private", Boolean, nullable=False),
    Column("margin", Numeric(12, 2), nullable=False),
    Column("price", Numeric(12, 2), nullable=False),
)
map_aggregates(warehouse, {SalesOrder: sales_order_table})


def orders() -> list[SalesOrder]:
    return [
        SalesOrder(
            number="O-1", seller_id="user:ana", margin=Decimal("10"), price=Decimal("100")
        ),
        SalesOrder(
            number="O-2", seller_id="user:bea", margin=Decimal("20"), price=Decimal("200")
        ),
        SalesOrder(
            number="O-3",
            seller_id="user:ana",
            private=True,
            margin=Decimal("30"),
            price=Decimal("300"),
        ),
    ]


def guarded(auth: AccessControl[SalesPermission], repository: Any) -> UseFramework:
    bus = UseFramework("sales-data-access", log_after_execution=False)
    bus.add_dependency("repository", repository)
    auth.on(bus)

    @bus.feature(
        [
            QueryGetOrder,
            QueryGetManyOrders,
            QueryListOrders,
            QuerySelectOrders,
            QueryOrderEvents,
            QueryExportOrders,
            QueryPreviewOrder,
            CommandEditOrder,
            CommandDeleteOrder,
        ]
    )
    class Orders(EntityEdits[SalesOrder]):
        pass

    @bus.feature(QueryNumbers)
    class Numbers(Feature):
        def execute(self, dto: QueryNumbers) -> ResponseValues:
            found = self.repository.search(
                SalesOrder, Criteria(order=(Sort(field="number"),))
            )
            return ResponseValues(values=[one.number for one in found.items])

    @bus.feature(QueryMargins)
    class Margins(Feature):
        def execute(self, dto: QueryMargins) -> ResponseValues:
            return ResponseValues(values=self.repository.pluck(SalesOrder, "margin"))

    @bus.feature(CommandOpenOrder)
    class OpenOrder(Feature):
        def execute(self, dto: CommandOpenOrder) -> ResponseValues:
            self.repository.save(SalesOrder(number=dto.number, seller_id=dto.seller_id))
            return ResponseValues(values=[dto.number])

    return bus


def with_rules() -> AccessControl[SalesPermission]:
    auth = AccessControl[SalesPermission]()
    auth.record_rule(
        SalesOrder,
        lambda me: Condition(field="seller_id", value=me.subject),
        granted_by=SalesPermission.SELL,
        name="own orders",
    )
    auth.record_rule(SalesOrder, granted_by=SalesPermission.SUPERVISE, name="every order")
    auth.record_rule(
        SalesOrder, Condition(field="private", value=False), name="never private"
    )
    auth.field_rule(
        SalesOrder,
        read=lambda o: {o.margin: SalesPermission.READ_MARGIN},
        write=lambda o: {o.price: SalesPermission.SET_PRICE},
    )
    return auth


@pytest.fixture(params=["memory", *ENGINES])
def repository(request) -> Any:
    if request.param == "memory":
        return MemoryRepository().add(*orders())
    stored = Repository(fresh(request.param, warehouse.metadata))
    with stored.context():
        for one in orders():
            stored.save(one)
    return stored


@pytest.fixture
def bus(repository) -> UseFramework:
    return guarded(with_rules(), repository)


def ana():
    return granting(SalesPermission.SELL, subject="user:ana")


def boss():
    return granting(
        SalesPermission.SUPERVISE,
        SalesPermission.READ_MARGIN,
        SalesPermission.SET_PRICE,
        subject="user:boss",
    )


def numbers(bus: UseFramework) -> list[str]:
    answer = bus(QueryListOrders(), ResponseOrders)
    assert answer is not None
    return sorted(one.number for one in answer.orders)


def id_of(bus: UseFramework, number: str) -> str:
    with security.as_system("the test finds its record"):
        answer = bus(
            QueryListOrders(
                criteria=Criteria(selection=Condition(field="number", value=number))
            ),
            ResponseOrders,
        )
    assert answer is not None
    return answer.orders[0].id


# --- record rules ---------------------------------------------------------------------------


def test_each_caller_reads_the_records_its_rules_grant_never_a_private_one(bus):
    with ana():
        assert numbers(bus) == ["O-1"]
    with boss():
        assert numbers(bus) == ["O-1", "O-2"]
    with granting(SalesPermission.SELL, SalesPermission.SUPERVISE, subject="user:ana"):
        assert numbers(bus) == ["O-1", "O-2"]
    with granting(subject="user:eve"):
        assert numbers(bus) == []
    with security.as_system("an audit reads every order"):
        assert numbers(bus) == ["O-1", "O-2", "O-3"]


def test_a_record_out_of_reach_is_not_found_by_id_nor_among_many(bus):
    first, second = id_of(bus, "O-1"), id_of(bus, "O-2")

    with ana():
        assert bus(QueryGetOrder(id=first), ResponseOrder) is not None
        with pytest.raises(AggregateNotFound):
            bus(QueryGetOrder(id=second))
        many = bus(QueryGetManyOrders(ids=[first, second]), ResponseManyOrders)

    assert many is not None
    assert [one.number for one in many.orders] == ["O-1"] and many.missing == [second]


def test_every_built_in_read_answers_a_record_out_of_reach_as_one_that_does_not_exist(bus):
    second = id_of(bus, "O-2")

    with ana():
        selected = bus(QuerySelectOrders(), ResponseOrders)
        for out_of_reach in (
            QueryPreviewOrder(id=second),
            QueryOrderEvents(id=second),
            CommandDeleteOrder(id=second),
        ):
            with pytest.raises(AggregateNotFound):
                bus(out_of_reach)
    with security.as_system("look at bea's order"):
        still = bus(QueryGetOrder(id=second), ResponseOrder)

    assert selected is not None and [one.number for one in selected.orders] == ["O-1"]
    assert still is not None and still.order.number == "O-2"


def test_the_project_s_own_reads_are_narrowed_too(bus):
    with ana():
        answer = bus(QueryNumbers(), ResponseValues)

    assert answer is not None and answer.values == ["O-1"]


def test_an_export_streams_only_the_records_in_reach(bus):
    with ana():
        streamed = bus(QueryExportOrders(format=ExportFormat.JSON_LINES), Streamed)
        assert streamed is not None
        rows = [json.loads(line) for line in b"".join(streamed).decode().splitlines() if line]

    assert [row["number"] for row in rows] == ["O-1"]


def test_an_edit_never_reaches_a_record_out_of_reach_nor_overwrites_it(bus):
    second = id_of(bus, "O-2")

    with ana():
        with pytest.raises(auth_exceptions.PermissionDenied):
            bus(CommandEditOrder(id=second, values={"number": "O-2b"}))
        with pytest.raises((auth_exceptions.PermissionDenied, DuplicateAggregate)):
            bus(CommandEditOrder(id=second, values={"number": "x", "seller_id": "user:ana"}))
    with security.as_system("look at bea's order"):
        found = bus(QueryGetOrder(id=second), ResponseOrder)

    assert found is not None
    assert (found.order.number, found.order.seller_id) == ("O-2", "user:bea")


@pytest.mark.parametrize("action", [EditAction.SAVE_DRAFT, EditAction.DISCARD])
def test_a_form_that_stores_nothing_tells_nothing_of_a_record_out_of_reach(bus, action):
    """A draft and a discard answer the record as it is stored. Of one the caller may not read
    they answer what they answer of an id nobody has: a blank one."""
    second = id_of(bus, "O-2")

    with ana():
        answer = bus(CommandEditOrder(id=second, action=action), ResponseEditOrder)

    assert answer is not None
    assert (answer.order.number, answer.order.seller_id, answer.order.version) == ("", "", 0)


def test_a_record_written_outside_the_rules_is_refused(bus):
    with ana():
        assert bus(CommandOpenOrder(number="O-4", seller_id="user:ana")) is not None
        with pytest.raises(auth_exceptions.PermissionDenied, match="is not among"):
            bus(CommandOpenOrder(number="O-5", seller_id="user:bea"))


class Scoping(AuthProvider):
    """A provider that vouches for its own callers and scopes the orders they read."""

    name = "scoping"

    def authenticate(self, credentials: Credentials) -> Identity | None:
        return None

    def scope(self, identity: Identity, aggregate: type) -> Criteria | None:
        if aggregate is not SalesOrder:
            return None
        return Criteria(
            selection=Condition(field="number", operator=Operator.NE, value="O-1")
        )


def test_a_provider_s_scope_holds_beside_the_rules():
    auth = AccessControl[SalesPermission](providers=[Scoping()])
    auth.record_rule(SalesOrder, granted_by=SalesPermission.SUPERVISE, name="every order")
    bus = guarded(auth, MemoryRepository().add(*orders()))
    vouched = Identity.user("user:boss", permissions={SalesPermission.SUPERVISE}).model_copy(
        update={"provider": "scoping"}
    )

    with security.as_identity(vouched):
        assert numbers(bus) == ["O-2", "O-3"]


def test_scope_of_answers_what_every_read_applies_for_a_read_by_hand():
    auth = with_rules()
    stored = MemoryRepository().add(*orders())

    with ana():
        scope = auth.scope_of(SalesOrder)
    with security.as_system("an audit reads every order"):
        unscoped = auth.scope_of(SalesOrder)

    assert scope is not None
    assert [one.number for one in stored.search(SalesOrder, scope).items] == ["O-1"]
    assert unscoped is None
    with pytest.raises(auth_exceptions.Unauthenticated):
        auth.scope_of(SalesOrder)


def test_describe_lists_the_rules_and_verify_names_a_field_the_aggregate_lacks():
    auth = with_rules()
    auth.record_rule(SalesOrder, Condition(field="region", value="la-paz"), name="one region")

    described = auth.describe()

    assert described.record_rules["SalesOrder"] == [
        "own orders — granted by sales.sell",
        "every order — granted by sales.supervise",
        "never private — every caller",
        "one region — every caller",
    ]
    assert described.field_rules["SalesOrder"] == {
        "margin": "read: sales.margin.read",
        "price": "change: sales.price.set",
    }
    assert [one for one in auth.verify() if "region" in one] == [
        "the record rule one region names region, which SalesOrder does not have"
    ]


def test_a_rule_that_names_nothing_or_no_field_is_refused_where_it_is_declared():
    auth = AccessControl[SalesPermission]()

    with pytest.raises(ProgrammingError, match="names the records it keeps"):
        auth.record_rule(SalesOrder)
    with pytest.raises(ProgrammingError, match="read= or write="):
        auth.field_rule(SalesOrder)
    with pytest.raises(ProgrammingError, match="mragin"):
        auth.field_rule(SalesOrder, read=lambda o: {o.mragin: SalesPermission.READ_MARGIN})


@dataclass
class Quote(Entity):
    margin: Decimal = Decimal("0")
    discount: Decimal = Decimal("0")

    presentation = Presentation["Quote"](
        visible_when=lambda q: When(q.margin > 0, q.discount),
    )


def test_verify_names_a_form_hint_over_a_field_more_restricted_than_the_one_it_covers():
    auth = AccessControl[SalesPermission]()
    auth.field_rule(Quote, read=lambda q: {q.margin: SalesPermission.READ_MARGIN})

    assert auth.verify() == [
        "Quote.discount is visible_when over margin, which takes sales.margin.read to read "
        "and discount does not: a caller who reads discount without it cannot tell when the "
        "hint holds"
    ]


# --- field rules ----------------------------------------------------------------------------


def test_a_field_the_caller_may_not_read_is_left_out_of_every_answer(bus):
    first = id_of(bus, "O-1")

    with ana():
        got = bus(QueryGetOrder(id=first), ResponseOrder)
        listed = bus(QueryListOrders(), ResponseOrders)
        masked = bus(
            QueryListOrders(
                criteria=Criteria(
                    specification=Specification({"number": Criteria(), "margin": Criteria()})
                )
            ),
            ResponseOrders,
        )
        preview = bus(
            QueryPreviewOrder(id=first, values={"number": "O-1"}), ResponsePreviewOrder
        )
    with boss():
        seen = bus(QueryGetOrder(id=first), ResponseOrder)

    assert got is not None and "margin" not in got.model_dump(mode="json")["order"]
    assert listed is not None
    assert all("margin" not in one for one in listed.model_dump(mode="json")["orders"])
    assert masked is not None
    assert [sorted(one) for one in masked.model_dump(mode="json")["orders"]] == [
        ["id", "number"]
    ]
    assert preview is not None and "margin" not in preview.values
    assert seen is not None
    assert Decimal(seen.model_dump(mode="json")["order"]["margin"]) == Decimal("10")


def test_a_filter_on_it_is_dropped_an_order_or_a_fold_by_it_refused(bus):
    folded = Criteria.model_validate(
        {
            "grouping": {
                "group_by": [{"field": "number"}],
                "measures": {"m": ["sum", "margin"]},
            }
        }
    )
    by_margin = Criteria.model_validate({"grouping": {"group_by": [{"field": "margin"}]}})

    with ana():
        filtered = bus(
            QueryListOrders(
                criteria=Criteria(
                    selection=Condition(field="margin", operator=Operator.GT, value="50")
                )
            ),
            ResponseOrders,
        )
        for refused in (
            Criteria(order=(Sort(field="margin"),)),
            folded,
            by_margin,
        ):
            with pytest.raises(auth_exceptions.PermissionDenied, match="sales.margin.read"):
                bus(QueryListOrders(criteria=refused))
    with boss():
        grouped = bus(QueryListOrders(criteria=folded), ResponseOrders)

    assert filtered is not None and [one.number for one in filtered.orders] == ["O-1"]
    assert [(one.field, one.reason) for one in filtered.dropped] == [
        ("margin", "not_readable")
    ]
    assert grouped is not None and grouped.groups is not None and len(grouped.groups) == 2


def test_what_the_code_reads_is_the_code_s(bus):
    """A field rule judges what a caller sends and what it is answered — the code's own reads
    are the code's: one that answers margins says so in what it declares."""
    with ana():
        plucked = bus(QueryMargins(), ResponseValues)

    assert plucked is not None and [Decimal(one) for one in plucked.values] == [Decimal("10")]


def test_a_new_record_s_defaults_leave_out_what_the_caller_may_not_read(bus):
    with ana():
        hers = bus(QueryPreviewOrder(), ResponsePreviewOrder)
    with boss():
        his = bus(QueryPreviewOrder(), ResponsePreviewOrder)

    assert hers is not None and his is not None
    assert "margin" not in hers.values and "margin" in his.values


def test_a_new_record_never_sets_a_field_the_caller_may_not_change(bus):
    opened = {"number": "O-9", "seller_id": "user:ana"}

    with ana():
        with pytest.raises(auth_exceptions.PermissionDenied, match="sales.price.set"):
            bus(CommandEditOrder(values={**opened, "price": "5"}))
        created = bus(CommandEditOrder(values=opened), ResponseEditOrder)

    assert created is not None and created.order.price == Decimal("0")


def test_a_form_never_changes_a_field_the_caller_may_not_change_nor_read(bus):
    first = id_of(bus, "O-1")

    with ana():
        with pytest.raises(auth_exceptions.PermissionDenied, match="sales.price.set"):
            bus(CommandEditOrder(id=first, values={"price": "150"}))
        with pytest.raises(auth_exceptions.PermissionDenied, match="sales.margin.read"):
            bus(CommandEditOrder(id=first, values={"margin": "99"}))
        unchanged = bus(
            CommandEditOrder(id=first, values={"price": "100"}), ResponseEditOrder
        )
    with boss():
        changed = bus(CommandEditOrder(id=first, values={"price": "150"}), ResponseEditOrder)

    assert unchanged is not None and changed is not None
    assert changed.order.price == Decimal("150")


# --- the caller's input, never the framework's own --------------------------------------------


def test_a_rule_over_a_field_the_caller_may_not_read_still_narrows_its_reads(repository):
    """The framework's own conditions — a record rule, a key — read every field; only what the
    caller sends is held to what it may read."""
    auth = with_rules()
    auth.field_rule(SalesOrder, read=lambda o: {o.seller_id: SalesPermission.SUPERVISE})
    bus = guarded(auth, repository)

    with ana():
        listed = bus(QueryListOrders(), ResponseOrders)

    assert listed is not None and [one.number for one in listed.orders] == ["O-1"]
    assert "seller_id" not in listed.model_dump(mode="json")["orders"][0]


@dataclass
class Badge(Entity):
    code: str = ""
    holder: str = ""

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "code"


class ResponseBadge(ResponseRecord):
    badge: Badge


class QueryGetBadge(Get[Badge, ResponseBadge]):
    pass


def test_a_key_the_caller_may_not_read_still_finds_the_record_it_names_and_verify_says_so():
    auth = AccessControl[SalesPermission]()
    auth.field_rule(Badge, read=lambda b: {b.code: SalesPermission.SUPERVISE})
    bus = UseFramework("badges", log_after_execution=False)
    bus.add_dependency(
        "repository",
        MemoryRepository().add(
            Badge(code="B-1", holder="ana"), Badge(code="B-2", holder="bea")
        ),
    )

    @bus.feature(QueryGetBadge)
    class Badges(EntityReads[Badge]):
        pass

    auth.on(bus)
    with ana():
        found = bus(QueryGetBadge(id="B-2"), ResponseBadge)
        with pytest.raises(AggregateNotFound):
            bus(QueryGetBadge(id="B-9"))

    assert found is not None and found.badge.holder == "bea"
    assert "code" not in found.model_dump(mode="json")["badge"]
    assert any("Badge is found by code (DEFAULT_GET_ID)" in one for one in auth.verify())


def test_a_field_the_caller_may_not_read_is_refused_whatever_value_it_is_sent_with(bus):
    """Refused only when it differs, the answer would tell which value is held."""
    first = id_of(bus, "O-1")

    with ana():
        for guess in ("5", "10"):
            with pytest.raises(auth_exceptions.PermissionDenied, match="sales.margin.read"):
                bus(QueryPreviewOrder(id=first, values={"margin": guess}))


@dataclass
class BasketLine(Entity):
    qty: int = 0
    note: str = ""


@dataclass
class Basket(Entity):
    lines: list[BasketLine] = field(default_factory=list)


class FixedQuantities(FieldAccess):
    def unwritable(self, aggregate: type) -> frozenset[str]:
        return frozenset({"qty"}) if aggregate is BasketLine else frozenset()


def test_a_line_built_new_never_sets_a_field_the_caller_may_not_change():
    basket = Basket()

    with FieldAccess.applied(FixedQuantities()):
        with pytest.raises(InvalidValue, match="qty"):
            apply_values(basket, {"lines": [{"qty": 500}]})
        apply_values(basket, {"lines": [{"note": "as it comes", "qty": 0}]})

    assert [(line.qty, line.note) for line in basket.lines] == [(0, "as it comes")]


# --- a record's history -----------------------------------------------------------------------


@dataclass
class Deal(ArchivableMixin, ChangeTrackingMixin, Entity):
    title: str = ""
    margin: Decimal = Decimal("0")


class ResponseDealEvents(ResponsePaginatedQuery):
    events: list[DomainEvent]


class QueryDealEvents(DomainEvents[Deal, ResponseDealEvents]):
    pass


def deals(auth: AccessControl[SalesPermission]) -> tuple[UseFramework, MemoryRepository]:
    repository = MemoryRepository()
    bus = UseFramework("deals", log_after_execution=False)
    bus.add_dependency("repository", repository)

    @bus.feature(QueryDealEvents)
    class Deals(EntityReads[Deal]):
        pass

    auth.on(bus)
    return bus, repository


def changes_told(page: ResponseDealEvents) -> list[dict[str, Any]]:
    return [
        one["changes"] for one in page.model_dump(mode="json")["events"] if "changes" in one
    ]


def test_a_history_never_tells_a_field_the_caller_may_not_read():
    auth = AccessControl[SalesPermission]()
    auth.field_rule(Deal, read=lambda d: {d.margin: SalesPermission.READ_MARGIN})
    bus, repository = deals(auth)
    deal = Deal(title="first", margin=Decimal("10"))
    repository.save(deal)
    deal.title, deal.margin = "second", Decimal("12")
    repository.save(deal)

    with ana():
        hers = bus(QueryDealEvents(id=deal.id), ResponseDealEvents)
    with boss():
        his = bus(QueryDealEvents(id=deal.id), ResponseDealEvents)

    assert hers is not None and his is not None
    assert [sorted(one) for one in changes_told(hers)] == [["title"]]
    assert [sorted(one) for one in changes_told(his)] == [["margin", "title"]]


@dataclass
class FreightDeal(Deal):
    """The deal of a module that adds its freight, and names it by the carrier's code."""

    cost: Decimal = Decimal("0")
    carrier_code: str = ""

    @classmethod
    def DEFAULT_DISPLAY(cls) -> str:
        return "carrier_code"


def test_a_history_never_tells_a_field_guarded_by_the_module_that_adds_it():
    auth = AccessControl[SalesPermission]()
    auth.field_rule(
        FreightDeal,
        read=lambda d: {
            d.cost: SalesPermission.READ_MARGIN,
            d.carrier_code: SalesPermission.READ_MARGIN,
        },
    )
    bus, repository = deals(auth)
    repository.extended(Deal, FreightDeal)
    deal = FreightDeal(title="first", cost=Decimal("10"), carrier_code="DHL-7")
    repository.save(deal)
    deal.title, deal.cost = "second", Decimal("12")
    repository.save(deal)

    with ana():
        hers = bus(QueryDealEvents(id=deal.id), ResponseDealEvents)
    with boss():
        his = bus(QueryDealEvents(id=deal.id), ResponseDealEvents)

    assert hers is not None and his is not None
    assert [sorted(one) for one in changes_told(hers)] == [["title"]]
    assert [one.entity_display for one in hers.events] == [""]
    assert [sorted(one) for one in changes_told(his)] == [["cost", "title"]]
    assert [one.entity_display for one in his.events] == ["DHL-7"]


def test_a_history_is_read_within_reach_in_the_trash_too_never_past_it():
    auth = AccessControl[SalesPermission]()
    auth.record_rule(
        Deal,
        Condition(field="title", operator=Operator.NE, value="secret"),
        name="no secrets",
    )
    bus, repository = deals(auth)
    trashed, secret, gone = Deal(title="plain"), Deal(title="secret"), Deal(title="gone")
    repository.save([trashed, secret, gone])
    repository.archive(trashed)
    repository.remove(gone)

    with ana():
        history = bus(QueryDealEvents(id=trashed.id), ResponseDealEvents)
        for hidden in (secret, gone):
            with pytest.raises(AggregateNotFound):
                bus(QueryDealEvents(id=hidden.id))
    with security.as_system("an audit reads what was deleted"):
        deleted = bus(QueryDealEvents(id=gone.id), ResponseDealEvents)

    assert history is not None and history.events
    assert deleted is not None and deleted.events


# --- drafts ---------------------------------------------------------------------------------


class CommandShareOrder(Edit[SalesOrder, ResponseEditOrder]):
    action: EditAction = EditAction.SAVE_DRAFT


class QueryListSharedOrders(Search[SalesOrder, ResponseOrders]):
    pass


def test_a_draft_shared_with_others_never_tells_a_record_their_reads_hide():
    auth = with_rules()
    bus = UseFramework("shared-drafts", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository().add(*orders()))

    @bus.feature([CommandShareOrder, QueryListSharedOrders, QueryListOrders])
    class SharedForms(EntityEdits[SalesOrder]):
        drafts_by = ()

    auth.on(bus)
    second = id_of(bus, "O-2")
    with granting(SalesPermission.SELL, subject="user:bea"):
        bus(CommandShareOrder(id=second, values={"number": "O-2 draft"}))
        hers = bus(QueryListSharedOrders(drafts=True), ResponseOrders)
    with ana():
        theirs = bus(
            QueryListSharedOrders(
                drafts=True,
                criteria=Criteria(
                    selection=Condition(field="margin", operator=Operator.GT, value="9")
                ),
            ),
            ResponseOrders,
        )

    assert hers is not None and [one.number for one in hers.orders] == ["O-2 draft"]
    assert theirs is not None and theirs.orders == []
    assert [(one.field, one.reason) for one in theirs.dropped] == [("margin", "not_readable")]


# --- Resolve --------------------------------------------------------------------------------


class QueryResolveOrders(Resolve):
    pass


def test_resolve_writes_a_record_as_its_own_read_answers_it(repository):
    sales = guarded(with_rules(), repository)
    platform = UseFramework("platform", log_after_execution=False)
    platform.add_dependency("refs", EntityRefs([sales]))

    @platform.feature(QueryResolveOrders)
    class Resolution(EntityRefResolution):
        pass

    first = id_of(sales, "O-1")
    with ana():
        answer = platform(
            QueryResolveOrders.model_validate({"refs": [f"{sales.name}.SalesOrder:{first}"]}),
            ResponseResolve,
        )

    assert answer is not None and answer.records[0].record is not None
    assert answer.records[0].record["number"] == "O-1"
    assert "margin" not in answer.records[0].record


# --- a cached answer --------------------------------------------------------------------------


class QueryCachedNumbers(ReadOnly):
    pass


class QueryFirstOrder(ReadOnly):
    pass


def with_field_rules_only() -> AccessControl[SalesPermission]:
    auth = AccessControl[SalesPermission]()
    auth.field_rule(SalesOrder, read=lambda o: {o.margin: SalesPermission.READ_MARGIN})
    return auth


def cached(
    auth: AccessControl[SalesPermission], repository: Any
) -> tuple[UseFramework, list[str | None]]:
    bus = guarded(auth, repository)
    executions: list[str | None] = []

    @bus.feature(QueryCachedNumbers)
    class CachedNumbers(Feature):
        def execute(self, dto: QueryCachedNumbers) -> ResponseValues:
            executions.append(use_context().get("user_id"))
            found = self.repository.search(
                SalesOrder, Criteria(order=(Sort(field="number"),))
            )
            return ResponseValues(values=[one.number for one in found.items])

    @bus.feature(QueryFirstOrder)
    class FirstOrder(Feature):
        def execute(self, dto: QueryFirstOrder) -> ResponseOrder:
            executions.append(use_context().get("user_id"))
            found = self.repository.search(
                SalesOrder, Criteria(order=(Sort(field="number"),))
            )
            return ResponseOrder(order=found.items[0])

    caching = QueryCaching(InMemoryKeyValue())
    caching.on(bus, QueryCachedNumbers, QueryCachePolicy(ttl=timedelta(minutes=1)))
    caching.on(bus, QueryFirstOrder, QueryCachePolicy(ttl=timedelta(minutes=1)))
    return bus, executions


def test_a_cached_answer_is_never_served_to_a_caller_of_another_reach(repository):
    bus, executions = cached(with_rules(), repository)

    with boss():
        supervised = bus(QueryCachedNumbers(), ResponseValues)
    with ana():
        own = bus(QueryCachedNumbers(), ResponseValues)
        again = bus(QueryCachedNumbers(), ResponseValues)

    assert supervised is not None and supervised.values == ["O-1", "O-2"]
    assert own is not None and own.values == ["O-1"]
    assert again == own
    assert executions == ["user:boss", "user:ana"]


def test_a_cached_answer_carries_the_fields_its_own_caller_may_read(repository):
    bus, executions = cached(with_field_rules_only(), repository)

    with ana():
        hers = bus(QueryFirstOrder(), ResponseOrder)
    with boss():
        his = bus(QueryFirstOrder(), ResponseOrder)

    assert hers is not None and "margin" not in hers.model_dump(mode="json")["order"]
    assert his is not None
    assert Decimal(his.model_dump(mode="json")["order"]["margin"]) == Decimal("10")
    assert executions == ["user:ana", "user:boss"]


# --- decisions per tenant, and what applies them ------------------------------------------------


class TenantGrants(AuthProvider):
    """Supervision granted in `bo` only — what a person of several companies holds per tenant."""

    name = "tenant-grants"

    def authenticate(self, credentials: Credentials) -> Identity | None:
        return None

    def has_permission(
        self,
        identity: Identity,
        permission: str,
        resource: Any = None,
        context: Any = None,
    ) -> bool:
        return permission == SalesPermission.SELL or (context or {}).get("tenant_id") == "bo"


class QueryCountAcross(ReadOnly):
    pass


def test_a_grant_is_decided_again_in_another_tenant_of_the_same_call():
    auth = AccessControl[SalesPermission](providers=[TenantGrants()])
    auth.record_rule(
        SalesOrder,
        lambda me: Condition(field="seller_id", value=me.subject),
        granted_by=SalesPermission.SELL,
    )
    auth.record_rule(SalesOrder, granted_by=SalesPermission.SUPERVISE)
    bus = guarded(auth, MemoryRepository().add(*orders()))

    @bus.feature(QueryCountAcross)
    class CountAcross(Feature):
        def execute(self, dto: QueryCountAcross) -> ResponseValues:
            here = len(self.repository.search(SalesOrder).items)
            with use_context().scoped({"tenant_id": "pe"}):
                there = len(self.repository.search(SalesOrder).items)
            return ResponseValues(values=[here, there])

    boss_of_bo = Identity.user("user:boss").model_copy(update={"provider": "tenant-grants"})
    with bus.context({"tenant_id": "bo"}), security.as_identity(boss_of_bo):
        counted = bus(QueryCountAcross(), ResponseValues)

    assert counted is not None and counted.values == [3, 0]


class Scopeless(AuthProvider):
    name = "scopeless"

    def authenticate(self, credentials: Credentials) -> Identity | None:
        return None


def test_only_a_provider_that_scopes_has_its_scope_applied_through_any_delegation():
    assert not scopes(Scopeless())
    assert not scopes(ResolvingProvider(StaticProvider({})))
    assert scopes(ResolvingProvider(Scoping()))


def test_each_rule_keeps_the_line_of_the_project_that_declared_it():
    """What a reader is pointed at: the project's call, never a line of the framework."""
    auth = with_rules()

    declared = [rule.declared_at for rule in auth.record_rules[SalesOrder]]
    (field_rule,) = auth.field_rules[SalesOrder]

    assert all(at.rsplit(":", 1)[0] == __file__ for at in declared)
    assert len(set(declared)) == 3
    assert field_rule.declared_at.rsplit(":", 1)[0] == __file__
