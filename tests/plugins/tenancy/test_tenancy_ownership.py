"""Who reads a record, who writes it, and who owns it — what an ERP's companies and a SaaS's
customers need of the same isolation:

- a catalog every tenant reads and none writes (`Shared.READ_ONLY_WHEN_EMPTY`), beside the master
  data an ERP's companies all read and write (`Shared.WHEN_EMPTY`);
- a company's records read in the branches under it, written only by it (`read_by_branches`);
- a stored record keeps its tenant inside an isolation — moved across tenants, or declared
  `mutable`;
- a record points only at what its tenant reaches — its own, a shared one, its company's —,
  unless the field is an inter-company link (`refers_across`): Odoo's `check_company`, derived
  from `EntityID[X]`.

In memory and on a real engine, through every door a write takes: a save, a removal, a write by
criteria. The store in memory hands back the record it holds, so what it held is known when a copy
is saved over it — the tests hold copies there, as its guide says.
"""

import copy
from dataclasses import dataclass

import pytest
from sqlalchemy import Column, MetaData, Text
from sqlalchemy.orm import registry

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.data_layer.orm import map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, EntityID
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.exceptions import InvalidValue
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.tenancy import (
    Shared,
    Tenancy,
    Tenant,
    TenantNotAllowed,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryTenantCatalog
from sincpro_framework.plugins.tenancy.adapters.tables import tenant_columns
from tests.data_layer.orm.engines import ENGINES, fresh


@dataclass
class Currency(Entity):
    """The platform's catalog: every tenant reads it, none changes it."""

    code: str = ""
    rate: str = "1"
    tenant_id: str | None = None


@dataclass
class Partner(Entity):
    """An ERP's master data: shared by every company, written by any."""

    name: str = ""
    tenant_id: str | None = None


@dataclass
class Account(Entity):
    """A chart of accounts: a company's, read in its branches."""

    code: str = ""
    company_id: str | None = None


@dataclass
class Asset(Entity):
    name: str = ""
    tenant_id: str | None = None


@dataclass
class Vehicle(Entity):
    """Moved between an ERP's companies by a user who works in both."""

    plate: str = ""
    tenant_id: str | None = None


@dataclass
class Customer(Entity):
    """Shared when it has no company, as a partner in Odoo."""

    name: str = ""
    tenant_id: str | None = None


@dataclass
class Invoice(Entity):
    number: str = ""
    customer_id: EntityID[Customer] | None = None
    account_id: EntityID[Account] | None = None
    tenant_id: str | None = None


@dataclass
class Sale(Entity):
    number: str = ""
    tenant_id: str | None = None


@dataclass
class Purchase(Entity):
    """Globex's purchase names the sale of acme it came from — an inter-company link."""

    number: str = ""
    source_sale_id: EntityID[Sale] | None = None
    tenant_id: str | None = None


tables = registry(metadata=MetaData())
map_aggregates(
    tables,
    {
        Currency: entity_table(
            "own_currency",
            tables.metadata,
            Column("code", Text),
            Column("rate", Text),
            *tenant_columns(),
        ),
        Partner: entity_table(
            "own_partner", tables.metadata, Column("name", Text), *tenant_columns()
        ),
        Account: entity_table(
            "own_account",
            tables.metadata,
            Column("code", Text),
            *tenant_columns("company_id"),
        ),
        Asset: entity_table(
            "own_asset", tables.metadata, Column("name", Text), *tenant_columns()
        ),
        Vehicle: entity_table(
            "own_vehicle", tables.metadata, Column("plate", Text), *tenant_columns()
        ),
        Customer: entity_table(
            "own_customer", tables.metadata, Column("name", Text), *tenant_columns()
        ),
        Invoice: entity_table(
            "own_invoice",
            tables.metadata,
            Column("number", Text),
            Column("customer_id", Text),
            Column("account_id", Text),
            *tenant_columns(),
        ),
        Sale: entity_table(
            "own_sale", tables.metadata, Column("number", Text), *tenant_columns()
        ),
        Purchase: entity_table(
            "own_purchase",
            tables.metadata,
            Column("number", Text),
            Column("source_sale_id", Text),
            *tenant_columns(),
        ),
    },
)

CATALOG = InMemoryTenantCatalog(
    Tenant("acme"),
    Tenant("acme-sur", parent="acme"),
    Tenant("acme-sur-1", parent="acme-sur"),
    Tenant("globex"),
    Tenant("dormant", status=TenantStatus.SUSPENDED),
    Tenant("dormant-branch", parent="dormant"),
)


@pytest.fixture
def tenancy() -> Tenancy:
    tenancy = Tenancy(catalog=CATALOG)
    tenancy.discriminator(Currency, shared=Shared.READ_ONLY_WHEN_EMPTY)
    tenancy.discriminator(Partner, shared=Shared.WHEN_EMPTY)
    tenancy.discriminator(Account, field="company_id", read_by_branches=True)
    tenancy.discriminator(Asset)
    tenancy.discriminator(Vehicle, mutable=True)
    tenancy.discriminator(Customer, shared=Shared.WHEN_EMPTY)
    tenancy.discriminator(Invoice)
    tenancy.discriminator(Sale)
    tenancy.discriminator(Purchase, refers_across=["source_sale_id"])
    return tenancy


@pytest.fixture(params=["memory", *ENGINES])
def store(request) -> MemoryRepository | Repository:
    if request.param == "memory":
        return MemoryRepository()
    return Repository(fresh(request.param, tables.metadata))


def editable[T](store: MemoryRepository | Repository, record: T | None) -> T:
    """The record to change before saving it — a copy of what the store in memory holds, the
    engine's own instance otherwise."""
    assert record is not None
    return copy.deepcopy(record) if isinstance(store, MemoryRepository) else record


# --- a catalog every tenant reads and none writes ---------------------------------------------
def test_a_catalog_every_tenant_reads_is_written_only_across_tenants(tenancy, store):
    with tenancy.without_tenant(reason="the platform's catalog"):
        usd = Currency(code="USD", rate="6.96")
        store.save(usd)

    with tenancy.with_tenant("acme"), tenancy.isolated():
        found = editable(store, store.get(Currency, usd.id))
        assert found.code == "USD"
        found.rate = "999"
        with pytest.raises(TenantNotAllowed, match="shared by every tenant"):
            store.save(found)
        with pytest.raises(TenantNotAllowed, match="shared by every tenant"):
            store.remove(found)
        assert store.update_all(Currency, Criteria(), {"rate": "0"}) == 0
        assert store.remove_all(Currency, Criteria()) == 0

    with tenancy.with_tenant("globex"), tenancy.isolated():
        held = store.get(Currency, usd.id)
        assert held is not None and held.rate == "6.96"
    with tenancy.without_tenant(reason="the platform publishes a rate"):
        changed = editable(store, store.get(Currency, usd.id))
        changed.rate = "6.97"
        store.save(changed)


def test_master_data_every_company_shares_is_read_and_written_by_each(tenancy, store):
    """`Shared.WHEN_EMPTY` is Odoo's `company_id = False`: every company edits it."""
    with tenancy.without_tenant(reason="a partner every company trades with"):
        partner = Partner(name="Bank")
        store.save(partner)

    with tenancy.with_tenant("acme"), tenancy.isolated():
        found = editable(store, store.get(Partner, partner.id))
        found.name = "Bank of Acme's region"
        store.save(found)
        assert store.update_all(Partner, Criteria(), {"name": "Bank"}) == 1


# --- a company's records, read in its branches --------------------------------------------------
def test_a_company_s_records_are_read_in_its_branches_and_written_only_by_it(tenancy, store):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        cash = Account(code="1101")
        store.save(cash)
    with tenancy.with_tenant("acme-sur"), tenancy.isolated():
        store.save(Account(code="1101-S"))
    with tenancy.with_tenant("globex"), tenancy.isolated():
        store.save(Account(code="G-1101"))

    with tenancy.with_tenant("acme-sur-1"), tenancy.isolated():
        assert sorted(one.code for one in store.fetch_all(Account).items) == [
            "1101",
            "1101-S",
        ]
    with tenancy.with_tenant("acme"), tenancy.isolated():
        assert [one.code for one in store.fetch_all(Account).items] == ["1101"]

    with tenancy.with_tenant("acme-sur"), tenancy.isolated():
        company_s = editable(store, store.get(Account, cash.id))
        company_s.code = "1101 changed by a branch"
        with pytest.raises(TenantNotAllowed, match="written to the tenant 'acme'"):
            store.save(company_s)
        assert store.update_all(Account, Criteria(), {"code": "renumbered"}) == 1
    with tenancy.with_tenant("acme"), tenancy.isolated():
        held = store.get(Account, cash.id)
        assert held is not None and held.code == "1101"


def test_a_suspended_company_s_records_are_read_by_none_of_its_branches(tenancy, store):
    with tenancy.with_tenant("dormant", status=TenantStatus.SUSPENDED), tenancy.isolated():
        store.save(Account(code="D-1101"))
    with tenancy.with_tenant("dormant-branch"), tenancy.isolated():
        store.save(Account(code="DB-1101"))
        assert [one.code for one in store.fetch_all(Account).items] == ["DB-1101"]


def test_records_read_by_branches_are_asked_of_the_catalog():
    with pytest.raises(ProgrammingError, match="catalog"):
        Tenancy().discriminator(Account, field="company_id", read_by_branches=True)


# --- a stored record keeps its tenant -----------------------------------------------------------
def test_a_stored_record_keeps_its_tenant_inside_an_isolation(tenancy, store):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        truck = Asset(name="truck")
        store.save(truck)

    with tenancy.with_tenants(["acme", "globex"], active="acme"), tenancy.isolated():
        moved = editable(store, store.get(Asset, truck.id))
        moved.tenant_id = "globex"
        with pytest.raises(TenantNotAllowed, match="does not change inside an isolation"):
            store.save(moved)
        with pytest.raises(TenantNotAllowed, match="does not change inside an isolation"):
            store.update_all(Asset, Criteria(), {"tenant_id": "globex"})

    with tenancy.with_tenant("globex"), tenancy.isolated():
        assert store.get(Asset, truck.id) is None
    with tenancy.without_tenant(reason="the truck is sold to globex"):
        sold = editable(store, store.get(Asset, truck.id))
        sold.tenant_id = "globex"
        store.save(sold)
    with tenancy.with_tenant("globex"), tenancy.isolated():
        assert store.get(Asset, truck.id) is not None


def test_a_record_declared_mutable_moves_between_the_tenants_selected(tenancy, store):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        van = Vehicle(plate="1234-ABC")
        store.save(van)

    with tenancy.with_tenants(["acme", "globex"], active="acme"), tenancy.isolated():
        moved = editable(store, store.get(Vehicle, van.id))
        moved.tenant_id = "globex"
        store.save(moved)
    with tenancy.with_tenant("globex"), tenancy.isolated():
        outside = editable(store, store.get(Vehicle, van.id))
        outside.tenant_id = "initech"
        with pytest.raises(TenantNotAllowed, match="written to the tenant 'initech'"):
            store.save(outside)


# --- a record points only at what its tenant reaches ------------------------------------------
def test_a_record_points_only_at_what_its_tenant_reaches(tenancy, store):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        ours = Customer(name="ours")
        store.save(ours)
    with tenancy.with_tenant("globex"), tenancy.isolated():
        theirs = Customer(name="theirs")
        store.save(theirs)
    with tenancy.without_tenant(reason="a customer every company trades with"):
        everyone_s = Customer(name="everyone's")
        store.save(everyone_s)
    nowhere = new_entity_id()

    with tenancy.with_tenant("acme"), tenancy.isolated():
        store.save(Invoice(number="F-1", customer_id=ours.id))
        store.save(Invoice(number="F-2", customer_id=everyone_s.id))
        with pytest.raises(InvalidValue, match="Invoice.customer_id names Customer") as other:
            store.save(Invoice(number="F-3", customer_id=theirs.id))
        with pytest.raises(InvalidValue) as missing:
            store.save(Invoice(number="F-4", customer_id=nowhere))

    assert str(other.value).replace(theirs.id, "<id>") == str(missing.value).replace(
        nowhere, "<id>"
    )
    with tenancy.with_tenant("acme"), tenancy.isolated():
        assert sorted(one.number for one in store.fetch_all(Invoice).items) == ["F-1", "F-2"]


def test_a_branch_points_at_its_company_s_records_and_at_one_its_write_creates(
    tenancy, store
):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        cash = Account(code="1101")
        store.save(cash)

    with tenancy.with_tenant("acme-sur"), tenancy.isolated():
        store.save(Invoice(number="S-1", account_id=cash.id))
        newcomer = Customer(name="a customer met today")
        store.save([Invoice(number="S-2", customer_id=newcomer.id), newcomer])
        assert {one.number for one in store.fetch_all(Invoice).items} == {"S-1", "S-2"}
    with tenancy.with_tenant("globex"), tenancy.isolated():
        with pytest.raises(InvalidValue, match="Invoice.account_id"):
            store.save(Invoice(number="G-1", account_id=cash.id))


def test_an_inter_company_link_is_declared_and_points_across_tenants(tenancy, store):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        sale = Sale(number="V-1")
        store.save(sale)

    with tenancy.with_tenant("globex"), tenancy.isolated():
        store.save(Purchase(number="C-1", source_sale_id=sale.id))
        assert [one.number for one in store.fetch_all(Purchase).items] == ["C-1"]


def test_a_stored_record_is_judged_on_the_references_it_changes(tenancy, store):
    """An old import pointed across tenants: editing anything else of the record stands."""
    with tenancy.with_tenant("globex"), tenancy.isolated():
        theirs = Customer(name="theirs")
        store.save(theirs)
    with tenancy.without_tenant(reason="an old import pointed across tenants"):
        legacy = Invoice(number="OLD", customer_id=theirs.id, tenant_id="acme")
        store.save(legacy)

    with tenancy.with_tenant("acme"), tenancy.isolated():
        renumbered = editable(store, store.get(Invoice, legacy.id))
        renumbered.number = "OLD-2"
        store.save(renumbered)


def test_a_unit_of_work_is_judged_when_it_commits_as_a_deferred_foreign_key(tenancy, store):
    """The invoice saved before the customer it names, in two saves of one unit: judged at the
    commit. A unit that points out of reach writes nothing at all."""
    with tenancy.with_tenant("globex"), tenancy.isolated():
        theirs = Customer(name="theirs")
        store.save(theirs)

    with tenancy.with_tenant("acme"), tenancy.isolated():
        newcomer = Customer(name="met today")
        with store.context() as unit:
            unit.save(Invoice(number="U-1", customer_id=newcomer.id))
            unit.save(newcomer)
        with pytest.raises(InvalidValue, match="Invoice.customer_id"):
            with store.context() as unit:
                unit.save(Customer(name="saved beside it"))
                unit.save(Invoice(number="U-2", customer_id=theirs.id))

        assert [one.number for one in store.fetch_all(Invoice).items] == ["U-1"]
        assert sorted(one.name for one in store.fetch_all(Customer).items) == ["met today"]
