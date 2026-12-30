"""The ports of tenancy shipped in memory and on a database, each proven by the contract a
project's own adapter inherits."""

import pytest
from sqlalchemy import MetaData

from sincpro_framework.plugins.tenancy import Tenant, TenantCatalog, TenantStatus
from sincpro_framework.plugins.tenancy.adapters.database_stores import (
    DatabaseMemberships,
    DatabaseTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.tables import membership_table, tenant_table
from sincpro_framework.test_environment.unit import MembershipsContract, TenantCatalogContract
from tests.data_layer.orm.engines import ENGINES, fresh

tables = MetaData()
tenants = tenant_table("port_tenant", tables)
members = membership_table("port_membership", tables)


class TestInMemoryTenantCatalog(TenantCatalogContract):
    def make_catalog(self):
        return InMemoryTenantCatalog()


class TestInMemoryMemberships(MembershipsContract):
    def make_memberships(self):
        return InMemoryMemberships()


@pytest.mark.parametrize("engine_url", ENGINES)
class TestDatabaseTenantCatalog(TenantCatalogContract):
    @pytest.fixture(autouse=True)
    def _engine(self, engine_url):
        self.url = engine_url

    def make_catalog(self):
        return DatabaseTenantCatalog(fresh(self.url, tables), tenants)


@pytest.mark.parametrize("engine_url", ENGINES)
class TestDatabaseMemberships(MembershipsContract):
    @pytest.fixture(autouse=True)
    def _engine(self, engine_url):
        self.url = engine_url

    def make_memberships(self):
        return DatabaseMemberships(fresh(self.url, tables), members)


class ChildrenOnly(InMemoryTenantCatalog):
    """A catalog of the project's own that answers `children` and leaves `descendants` to the
    port's walk."""

    def descendants(self, tenant_id):
        return TenantCatalog.descendants(self, tenant_id)


class TestACatalogThatOnlyKnowsChildren(TenantCatalogContract):
    def make_catalog(self):
        return ChildrenOnly()


class Flat(TenantCatalog):
    """A catalog of no hierarchy — `get` and `ids`, the whole contract to read it."""

    def __init__(self, *tenants: Tenant) -> None:
        self.held = {one.id: one for one in tenants}

    def get(self, tenant_id):
        return self.held.get(tenant_id)

    def ids(self, status=TenantStatus.ACTIVE):
        return [key for key, one in self.held.items() if one.status is status]


def test_a_catalog_of_no_hierarchy_has_no_branches_and_a_loop_ends_the_walk():
    """The port's own walk: no children answered is no branch; a parent written in a circle by
    mistake is walked once."""
    assert Flat(Tenant("acme")).descendants("acme") == []

    looped = ChildrenOnly(Tenant("a", parent="b"), Tenant("b", parent="a"))

    assert [one.id for one in looped.descendants("a")] == ["b"]
