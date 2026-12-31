"""The tenancy ports read through a cache — `CachedMemberships` and `CachedTenantCatalog` — for a
service that asks them on every request:

- each is still the port: the contract every memberships and catalog answers, in this process
  and on a store every replica shares;
- the port is asked once per expiry, and again once the entry expires;
- a change made through the cached port — the built-in use cases, `put_tenant`, `join`,
  `leave` — is seen at once, by every replica sharing the store: a member who left, or a tenant
  suspended, is refused on the next request;
- what another system writes behind the port is seen once the entry expires;
- an administration read (`members_of`) is never cached.
"""

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from sincpro_framework import BoundedContext
from sincpro_framework.context import EntrypointKind
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.tenancy import (
    GetTenantContext,
    LeaveTenant,
    PutTenant,
    ResponseTenantContext,
    Tenancy,
    Tenant,
    TenantNotAllowed,
    TenantStatus,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.cached import (
    CachedMemberships,
    CachedTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)
from sincpro_framework.test_environment.unit import (
    ManualClock,
    MembershipsContract,
    TenantCatalogContract,
)

CALLER = EntrypointKind.REST


class TestCachedMemberships(MembershipsContract):
    def make_memberships(self):
        return CachedMemberships(InMemoryMemberships())


class TestCachedMembershipsOnASharedStore(MembershipsContract):
    def make_memberships(self):
        return CachedMemberships(InMemoryMemberships(), cache=Cache(InMemoryKeyValue()))


class TestCachedTenantCatalog(TenantCatalogContract):
    def make_catalog(self):
        return CachedTenantCatalog(InMemoryTenantCatalog())


class TestCachedTenantCatalogOnASharedStore(TenantCatalogContract):
    def make_catalog(self):
        return CachedTenantCatalog(InMemoryTenantCatalog(), cache=Cache(InMemoryKeyValue()))


class CountedMemberships(InMemoryMemberships):
    """Memberships that count what they are asked."""

    def __init__(self, held: dict[str, list[str]]) -> None:
        super().__init__(held)
        self.asked: Counter[str] = Counter()

    def tenants_of(self, subject):
        self.asked["tenants_of"] += 1
        return super().tenants_of(subject)

    def members_of(self, tenant):
        self.asked["members_of"] += 1
        return super().members_of(tenant)


class CountedCatalog(InMemoryTenantCatalog):
    """A catalog that counts what it is asked."""

    def __init__(self, *tenants: Tenant) -> None:
        super().__init__(*tenants)
        self.asked: Counter[str] = Counter()

    def get(self, tenant_id):
        self.asked["get"] += 1
        return super().get(tenant_id)

    def ids(self, status=TenantStatus.ACTIVE):
        self.asked["ids"] += 1
        return super().ids(status)

    def children(self, tenant_id):
        self.asked["children"] += 1
        return super().children(tenant_id)

    def descendants(self, tenant_id):
        self.asked["descendants"] += 1
        return super().descendants(tenant_id)


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(datetime(2026, 11, 30, 12, 0, tzinfo=UTC))


def test_memberships_are_asked_once_per_expiry_and_a_change_behind_the_port_waits_for_it(
    clock,
):
    port = CountedMemberships({"ana": ["acme", "globex"]})
    memberships = CachedMemberships(
        port, ttl=timedelta(seconds=30), cache=Cache(now=clock.now)
    )

    for _ in range(3):
        assert set(memberships.tenants_of("ana")) == {"acme", "globex"}
    assert port.asked["tenants_of"] == 1

    port.leave("ana", "globex")
    clock.advance(seconds=29)
    assert set(memberships.tenants_of("ana")) == {"acme", "globex"}
    clock.advance(seconds=2)
    assert set(memberships.tenants_of("ana")) == {"acme"}
    assert port.asked["tenants_of"] == 2


def test_joining_and_leaving_through_the_cached_port_is_seen_at_once(clock):
    port = CountedMemberships({"ana": ["acme"]})
    memberships = CachedMemberships(port, cache=Cache(now=clock.now))
    assert set(memberships.tenants_of("ana")) == {"acme"}

    memberships.join("ana", "globex", "admin")
    assert {tenant: one.role for tenant, one in memberships.tenants_of("ana").items()} == {
        "acme": None,
        "globex": "admin",
    }
    memberships.leave("ana", "acme")
    assert set(memberships.tenants_of("ana")) == {"globex"}


def test_an_administration_read_is_asked_of_the_port_every_time():
    port = CountedMemberships({"ana": ["acme"], "bea": ["acme"]})
    memberships = CachedMemberships(port)

    memberships.members_of("acme")
    port.join("carla", "acme")
    assert memberships.members_of("acme") == {"ana": None, "bea": None, "carla": None}
    assert port.asked["members_of"] == 2


def test_a_member_who_left_on_one_replica_is_refused_by_every_replica_sharing_the_store():
    store = InMemoryKeyValue()
    port = InMemoryMemberships({"ana": ["acme", "globex"]})
    replica_a = CachedMemberships(port, cache=Cache(store, namespace="billing"))
    replica_b = CachedMemberships(port, cache=Cache(store, namespace="billing"))
    assert set(replica_b.tenants_of("ana")) == {"acme", "globex"}

    replica_a.leave("ana", "globex")

    assert set(replica_b.tenants_of("ana")) == {"acme"}


def test_a_tenant_its_ids_and_its_branches_are_asked_once_per_expiry(clock):
    port = CountedCatalog(Tenant("acme"), Tenant("acme-sur", parent="acme"), Tenant("globex"))
    catalog = CachedTenantCatalog(port, cache=Cache(now=clock.now))

    for _ in range(3):
        assert catalog.get("acme") == Tenant("acme")
        assert catalog.get("nobody") is None
        assert catalog.ids() == ["acme", "acme-sur", "globex"]
        assert catalog.children("acme") == ["acme-sur"]
        assert [one.id for one in catalog.descendants("acme")] == ["acme-sur"]
    assert port.asked == Counter(get=2, ids=1, children=1, descendants=1)

    clock.advance(seconds=31)
    catalog.ids()
    assert port.asked["ids"] == 2


def test_a_branch_moved_through_the_cached_catalog_is_seen_under_both_parents_at_once():
    """Its record, its old parent's branches and subtree, its new parent's — and every tenant
    above either, whose subtree it left or entered."""
    catalog = CachedTenantCatalog(
        InMemoryTenantCatalog(
            Tenant("holding"),
            Tenant("acme", parent="holding"),
            Tenant("globex"),
            Tenant("acme-sur", parent="acme"),
            Tenant("acme-sur-1", parent="acme-sur"),
        )
    )

    def subtree(tenant: str) -> list[str]:
        return sorted(one.id for one in catalog.descendants(tenant))

    assert catalog.children("acme") == ["acme-sur"]
    assert subtree("holding") == ["acme", "acme-sur", "acme-sur-1"]
    assert (catalog.children("globex"), subtree("globex")) == ([], [])

    catalog.put(Tenant("acme-sur", parent="globex"))

    found = catalog.get("acme-sur")
    assert found is not None and found.parent == "globex"
    assert (catalog.children("acme"), subtree("acme")) == ([], [])
    assert subtree("holding") == ["acme"]
    assert catalog.children("globex") == ["acme-sur"]
    assert subtree("globex") == ["acme-sur", "acme-sur-1"]


def test_a_status_put_through_the_cached_catalog_moves_the_tenant_between_its_ids_at_once():
    catalog = CachedTenantCatalog(
        InMemoryTenantCatalog(Tenant("acme"), Tenant("acme-sur", parent="acme"))
    )
    assert catalog.ids() == ["acme", "acme-sur"]
    assert catalog.ids(TenantStatus.SUSPENDED) == []
    assert [one.status for one in catalog.descendants("acme")] == [TenantStatus.ACTIVE]

    catalog.put(Tenant("acme-sur", parent="acme", status=TenantStatus.SUSPENDED))

    assert catalog.ids() == ["acme"]
    assert catalog.ids(TenantStatus.SUSPENDED) == ["acme-sur"]
    assert [one.status for one in catalog.descendants("acme")] == [TenantStatus.SUSPENDED]


class QueryMe(GetTenantContext):
    pass


class CommandLeave(LeaveTenant):
    pass


class CommandSuspend(PutTenant):
    pass


def admin(name: str, tenancy: Tenancy) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)
    tenancy.on(bus)

    @bus.feature([QueryMe, CommandLeave, CommandSuspend])
    class Tenants(TenantUseCases):
        pass

    return bus


def test_a_member_who_left_by_the_built_in_is_refused_on_the_next_request():
    bus = admin(
        "tenancy-cached-members",
        Tenancy(
            memberships=CachedMemberships(InMemoryMemberships({"ana": ["acme", "globex"]}))
        ),
    )
    with bus.context({"user_id": "ana", "tenant_id": "globex"}, kind=CALLER):
        me = bus(QueryMe(), ResponseTenantContext)
    assert me is not None and me.active == "globex"

    bus(CommandLeave(subject="ana", tenant="globex"))

    with bus.context({"user_id": "ana", "tenant_id": "globex"}, kind=CALLER):
        with pytest.raises(TenantNotAllowed):
            bus(QueryMe())


def test_a_tenant_suspended_by_the_built_in_is_refused_on_the_next_request():
    bus = admin(
        "tenancy-cached-catalog",
        Tenancy(catalog=CachedTenantCatalog(InMemoryTenantCatalog.of("acme", "globex"))),
    )
    with bus.context({"tenant_id": "globex"}):
        me = bus(QueryMe(), ResponseTenantContext)
    assert me is not None and me.active == "globex"

    bus(CommandSuspend(id="globex", status=TenantStatus.SUSPENDED))

    with bus.context({"tenant_id": "globex"}):
        with pytest.raises(TenantNotAllowed, match="suspended"):
            bus(QueryMe())
