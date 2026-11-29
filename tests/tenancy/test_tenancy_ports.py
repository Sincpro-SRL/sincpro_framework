"""The ports of tenancy shipped in memory and on a database, each proven by the contract a
project's own adapter inherits."""

import pytest
from sqlalchemy import MetaData

from sincpro_framework.data_layer.orm import DatabaseMemberships, DatabaseTenantCatalog
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    membership_table,
    tenant_table,
)
from sincpro_framework.runtime.testing import MembershipsContract, TenantCatalogContract
from sincpro_framework.tenancy import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
    TenantCatalog,
)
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
