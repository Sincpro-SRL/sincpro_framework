"""A transaction between two companies of one group, composed in the application layer as the guide
writes it: acme confirms a sale to globex, and globex's purchase is created in the same unit of
work — both or neither. The buyer is the company the stored sale names (the code's decision, the
user a member of acme only); the purchase names the sale it came from, an inter-company link.
"""

from dataclasses import dataclass

import pytest

from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
from sincpro_framework.context import EntrypointKind
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, EntityID
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.plugins.tenancy import Tenancy
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)


@dataclass
class Sale(Entity):
    number: str = ""
    buyer_company: str = ""
    posted: bool = False
    tenant_id: str | None = None


@dataclass
class Purchase(Entity):
    number: str = ""
    source_sale_id: EntityID[Sale] | None = None
    tenant_id: str | None = None


class CommandConfirmSale(DataTransferObject):
    sale_id: str
    purchase_fails: bool = False


class ResponseConfirmSale(DataTransferObject):
    sale_id: str


class CommandPostSale(DataTransferObject):
    sale_id: str


class ResponsePostSale(DataTransferObject):
    id: str
    buyer_company: str


class CommandCreatePurchase(DataTransferObject):
    source_sale_id: str
    fails: bool = False


class ResponseCreatePurchase(DataTransferObject):
    id: str


def group(tenancy: Tenancy, repository: MemoryRepository) -> UseFramework:
    bus = UseFramework("intercompany", log_after_execution=False)
    bus.add_dependency("repository", repository)
    tenancy.on(bus)

    @bus.feature(CommandPostSale)
    @tenancy.isolated
    class PostSale(Feature):
        def execute(self, dto: CommandPostSale) -> ResponsePostSale:
            sale = self.repository.get(Sale, dto.sale_id)
            if sale is None:
                raise ddd_exceptions.AggregateNotFound(dto.sale_id)
            sale.posted = True
            self.repository.save(sale)
            return ResponsePostSale(id=sale.id, buyer_company=sale.buyer_company)

    @bus.feature(CommandCreatePurchase)
    @tenancy.isolated
    class CreatePurchase(Feature):
        def execute(self, dto: CommandCreatePurchase) -> ResponseCreatePurchase:
            purchase = Purchase(number="C-1", source_sale_id=dto.source_sale_id)
            self.repository.save(purchase)
            if dto.fails:
                raise ddd_exceptions.DomainError("the buyer's purchasing is closed")
            return ResponseCreatePurchase(id=purchase.id)

    @bus.app_service(CommandConfirmSale)
    @tenancy.isolated
    class ConfirmSale(ApplicationService):
        def execute(self, dto: CommandConfirmSale) -> ResponseConfirmSale:
            with self.repository.context():
                sale = self.feature_bus(
                    CommandPostSale(sale_id=dto.sale_id), ResponsePostSale
                )
                assert sale is not None
                with self.tenancy.with_tenant(sale.buyer_company):
                    self.feature_bus(
                        CommandCreatePurchase(
                            source_sale_id=sale.id, fails=dto.purchase_fails
                        ),
                        ResponseCreatePurchase,
                    )
            return ResponseConfirmSale(sale_id=sale.id)

    return bus


@pytest.fixture
def repository() -> MemoryRepository:
    return MemoryRepository()


@pytest.fixture
def bus(repository) -> UseFramework:
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}),
        catalog=InMemoryTenantCatalog.of("acme", "globex"),
    )
    tenancy.discriminator(Sale)
    tenancy.discriminator(Purchase, refers_across=["source_sale_id"])
    return group(tenancy, repository)


def _confirm(bus: UseFramework, repository: MemoryRepository, fails: bool = False) -> Sale:
    sale = Sale(number="V-1", buyer_company="globex", tenant_id="acme")
    repository.add(sale)
    with bus.context({"user_id": "ana"}, kind=EntrypointKind.REST):
        bus(CommandConfirmSale(sale_id=sale.id, purchase_fails=fails), ResponseConfirmSale)
    return sale


def test_a_sale_confirmed_in_one_company_creates_the_purchase_in_the_other(bus, repository):
    sale = _confirm(bus, repository)

    (purchase,) = repository.fetch_all(Purchase).items
    assert (purchase.tenant_id, purchase.source_sale_id) == ("globex", sale.id)
    held = repository.get(Sale, sale.id)
    assert held is not None and held.posted


def test_a_purchase_refused_undoes_the_sale_too(bus, repository):
    with pytest.raises(ddd_exceptions.DomainError, match="purchasing is closed"):
        sale = _confirm(bus, repository, fails=True)

    assert not repository.fetch_all(Purchase, Criteria()).items
    (sale,) = repository.fetch_all(Sale).items
    assert not sale.posted
