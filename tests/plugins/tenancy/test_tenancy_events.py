"""What tenancy tells the publisher it was given:

- a tenant added, and each move in its lifecycle — what a provisioning listens to — whether the
  built-in `PutTenant` or `self.tenancy.put_tenant` wrote it; the catalog's port written by hand
  tells nobody;
- a caller let into a tenant it is no member of by `cross_tenant` — support, a platform —, with
  who it was; a member, the code, and a tenant of its own are never recorded.

A publisher that fails never undoes what was written: the event is logged whole.
"""

import json
from dataclasses import dataclass
from typing import Any

import pytest
from structlog.testing import capture_logs

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import ContextKey, EntrypointKind, use_context
from sincpro_framework.plugins.tenancy import (
    PutTenant,
    Tenancy,
    Tenant,
    TenantAdded,
    TenantEnteredAcross,
    TenantStatus,
    TenantStatusChanged,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)

CALLER = EntrypointKind.REST


@dataclass
class Told:
    """A publisher that keeps what it was handed — or fails, when asked to."""

    fails: bool = False

    def __post_init__(self) -> None:
        self.events: list[Any] = []

    def publish(self, event: Any) -> None:
        if self.fails:
            raise ConnectionError("the broker is down")
        self.events.append(event)


class CommandPutTenant(PutTenant):
    pass


class QueryWhere(DataTransferObject):
    pass


class ResponseWhere(DataTransferObject):
    active: str | None = None


def accounts(tenancy: Tenancy) -> BoundedContext:
    bus = BoundedContext("tenancy-events", log_after_execution=False)
    tenancy.on(bus)

    @bus.feature(CommandPutTenant)
    class Tenants(TenantUseCases):
        pass

    @bus.feature(QueryWhere)
    class Where(Feature):
        def execute(self, dto: QueryWhere) -> ResponseWhere:
            return ResponseWhere(active=self.tenancy.active)

    return bus


# --- a tenant's lifecycle -----------------------------------------------------------------------
def test_a_tenant_added_and_each_move_of_its_status_are_told_once_written():
    told = Told()
    tenancy = Tenancy(catalog=InMemoryTenantCatalog(), publisher=told)

    assert tenancy.put_tenant(Tenant("newco", status=TenantStatus.PROVISIONING)) is None
    assert (
        tenancy.put_tenant(Tenant("newco", "NewCo", status=TenantStatus.PROVISIONING))
        is TenantStatus.PROVISIONING
    )
    assert tenancy.put_tenant(Tenant("newco", "NewCo")) is TenantStatus.PROVISIONING

    added, activated = told.events
    assert isinstance(added, TenantAdded)
    assert (added.name, added.entity_type, added.entity_id, added.status) == (
        "tenancy.tenant.v1.added",
        "tenancy.tenant",
        "newco",
        TenantStatus.PROVISIONING,
    )
    assert isinstance(activated, TenantStatusChanged)
    assert (activated.previous, activated.status, activated.entity_display) == (
        TenantStatus.PROVISIONING,
        TenantStatus.ACTIVE,
        "NewCo",
    )


def test_the_built_in_put_tells_who_changed_a_tenant_and_the_flow_it_belongs_to():
    told = Told()
    catalog = InMemoryTenantCatalog.of("acme")
    bus = accounts(Tenancy(catalog=catalog, publisher=told))

    with bus.context({"user_id": "admin"}):
        bus(CommandPutTenant(id="acme", status=TenantStatus.SUSPENDED))

    (suspended,) = told.events
    assert isinstance(suspended, TenantStatusChanged)
    assert (suspended.previous, suspended.status, suspended.actor) == (
        TenantStatus.ACTIVE,
        TenantStatus.SUSPENDED,
        "admin",
    )
    assert suspended.correlation_id
    held = catalog.get("acme")
    assert held is not None and held.status is TenantStatus.SUSPENDED


def test_a_publisher_that_fails_never_undoes_the_tenant_written():
    catalog = InMemoryTenantCatalog()
    tenancy = Tenancy(catalog=catalog, publisher=Told(fails=True))

    with capture_logs() as logs:
        assert tenancy.put_tenant(Tenant("newco")) is None

    assert catalog.get("newco") is not None
    (failed,) = [one for one in logs if "was not published" in one["event"]]
    assert json.loads(failed["published"])["entity_id"] == "newco"


def test_the_catalog_written_through_its_port_tells_nobody():
    told = Told()
    tenancy = Tenancy(catalog=InMemoryTenantCatalog(), publisher=told)

    assert tenancy.catalog is not None
    tenancy.catalog.put(Tenant("quiet"))

    assert told.events == []


# --- support access -----------------------------------------------------------------------------
@pytest.fixture
def supported() -> tuple[BoundedContext, Tenancy, Told]:
    told = Told()
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"user:support": ["platform"], "ana": ["acme"]}),
        catalog=InMemoryTenantCatalog.of("acme", "globex", "platform"),
        cross_tenant=lambda: use_context().get(ContextKey.USER_ID) == "user:support",
        publisher=told,
    )
    return accounts(tenancy), tenancy, told


def test_support_let_into_a_tenant_by_cross_tenant_is_recorded_with_who_it_was(supported):
    bus, _, told = supported

    with capture_logs() as logs:
        with bus.context({"user_id": "user:support", "tenant_id": "acme"}, kind=CALLER):
            assert bus(QueryWhere(), ResponseWhere).active == "acme"

    (entered,) = told.events
    assert isinstance(entered, TenantEnteredAcross)
    assert (entered.entity_id, entered.tenants, entered.actor) == (
        "acme",
        ["acme"],
        "user:support",
    )
    assert [
        one["tenants"] for one in logs if one["event"] == "tenants entered across tenants"
    ] == [["acme"]]


def test_a_member_the_code_and_a_tenant_of_its_own_are_never_recorded(supported):
    bus, _, told = supported

    with bus.context({"user_id": "ana", "tenant_id": "acme"}, kind=CALLER):
        bus(QueryWhere())
    with bus.context({"user_id": "user:support", "tenant_id": "platform"}, kind=CALLER):
        bus(QueryWhere())
    with bus.context({"user_id": "user:support", "tenant_id": "globex"}):
        bus(QueryWhere())

    assert told.events == []


def test_support_switching_into_a_tenant_it_sent_is_recorded_as_an_entrance(supported):
    _, tenancy, told = supported

    with tenancy.with_tenant("platform"):
        with use_context().scoped({ContextKey.USER_ID: "user:support"}):
            with tenancy.with_tenant("globex", validated=True):
                pass

    (entered,) = told.events
    assert (entered.entity_id, entered.tenants) == ("globex", ["globex"])
