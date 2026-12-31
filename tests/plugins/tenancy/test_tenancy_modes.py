"""The modes of tenancy beyond one shared table: the tenant identified by the request or the
deployment, a resource per tenant (the silo and the bridge — a database or an Odoo per
customer), a company and its branches, and the settings of each tenant.
"""

from dataclasses import dataclass
from decimal import Decimal

import pytest
from pydantic import BaseModel
from sqlalchemy import Column, MetaData, Numeric
from sqlalchemy.orm import registry
from starlette.testclient import TestClient

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import EntrypointKind
from sincpro_framework.data_layer.orm import Database, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Entity,
    EntityReads,
    Get,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
)
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.entrypoints import Profile, RestGateway
from sincpro_framework.plugins.auth import Credentials, security
from sincpro_framework.plugins.tenancy import (
    Tenancy,
    Tenant,
    TenantNotAllowed,
    TenantOwnedMixin,
    TenantRequired,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.adapters.identification import (
    ByDeployment,
    ByHeader,
    ByHost,
    BySubdomain,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.tables import tenant_columns


class ResponseWhere(DataTransferObject):
    active: str | None = None
    selected: list[str] = []


class CommandWhere(DataTransferObject):
    pass


def _where_bus(tenancy: Tenancy) -> BoundedContext:
    bus = BoundedContext("tenancy-modes", log_after_execution=False)
    tenancy.on(bus)

    @bus.feature(CommandWhere)
    class Where(Feature):
        def execute(self, dto: CommandWhere) -> ResponseWhere:
            return ResponseWhere(
                active=self.tenancy.active, selected=list(self.tenancy.selected)
            )

    return bus


def _arrived(bus: BoundedContext, headers: dict[str, str], context: dict | None = None):
    """A call as a wire hands it: what arrived, and the caller's context."""
    with security.authenticated_as(bus, Credentials(transport="http", headers=headers)):
        with bus.context(context or {}, kind=EntrypointKind.REST):
            return bus(CommandWhere(), ResponseWhere)


# identification ------------------------------------------------------------------------------
def test_a_header_names_the_tenant_when_the_context_names_none():
    bus = _where_bus(Tenancy(identifiers=[ByHeader()]))
    assert _arrived(bus, {"x-tenant-id": "acme"}).active == "acme"
    assert _arrived(bus, {"x-tenant-id": "acme"}, {"tenant_id": "globex"}).active == "globex"


def test_a_subdomain_names_the_tenant_and_the_caller_is_judged_for_it():
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}),
        identifiers=[BySubdomain("app.sincpro.com")],
    )
    bus = _where_bus(tenancy)
    host = {"host": "acme.app.sincpro.com:443"}
    assert _arrived(bus, host, {"user_id": "ana"}).active == "acme"
    with pytest.raises(TenantNotAllowed):
        _arrived(bus, {"host": "globex.app.sincpro.com"}, {"user_id": "ana"})
    assert _arrived(bus, {"host": "app.sincpro.com"}, {"user_id": "ana"}).active == "acme"


def test_a_request_that_names_its_tenant_for_nobody_is_in_it_when_the_catalog_serves_it():
    """A sign-in, a public page on the tenant's subdomain: nobody to judge against memberships —
    the catalog judges, auth decides what the call may do. Named in the context, it is judged.
    """
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}),
        catalog=InMemoryTenantCatalog(
            Tenant("acme"), Tenant("globex", status=TenantStatus.SUSPENDED)
        ),
        identifiers=[BySubdomain("app.sincpro.com")],
    )
    bus = _where_bus(tenancy)
    assert _arrived(bus, {"host": "acme.app.sincpro.com"}).active == "acme"
    with pytest.raises(TenantNotAllowed, match="suspended"):
        _arrived(bus, {"host": "globex.app.sincpro.com"})
    with pytest.raises(TenantNotAllowed, match="not a member"):
        _arrived(bus, {}, {"tenant_id": "acme"})


def test_a_host_the_catalog_does_not_hold_names_no_tenant():
    tenancy = Tenancy(
        catalog=InMemoryTenantCatalog.of("acme"),
        identifiers=[BySubdomain("app.sincpro.com"), ByHeader()],
    )
    bus = _where_bus(tenancy)
    assert _arrived(bus, {"host": "www.app.sincpro.com"}).active is None
    on_www_for_acme = {"host": "www.app.sincpro.com", "x-tenant-id": "acme"}
    assert _arrived(bus, on_www_for_acme).active == "acme"


def test_a_host_pattern_names_its_tenant_group_and_ignores_case():
    from sincpro_framework.exceptions import ProgrammingError

    with pytest.raises(ProgrammingError, match="tenant"):
        ByHost(r"([a-z]+)\.sincpro\.app")
    bus = _where_bus(Tenancy(identifiers=[ByHost(r"(?P<tenant>[a-z]+)\.Sincpro\.app")]))
    assert _arrived(bus, {"host": "Acme.sincpro.app"}).active == "acme"


def test_a_door_read_outside_every_execution_keeps_nothing_on_the_process():
    """A project's own route behind `IdentityMiddleware` opens no node: the process's is in
    play, which every request shares — what one request identified is answered to it, never
    kept for the next."""
    from sincpro_framework.plugins.auth import Identity

    tenancy = Tenancy(identifiers=[ByHeader()], catalog=InMemoryTenantCatalog.of("a", "b"))
    clients = tenancy.per_tenant(lambda t: Client(t.id))
    for tenant in ("a", "b"):
        arrived = Credentials(transport="http", headers={"x-tenant-id": tenant})
        with security.as_authenticated(Identity.anonymous(), arrived):
            assert (clients.current.url, tenancy.active) == (tenant, tenant)
    assert tenancy.tenants.is_empty


def test_a_tenant_refused_stays_refused_on_the_node_that_asked():
    """Nothing is written before the tenant passed: a caller that catches the refusal and asks
    again is refused again."""
    from sincpro_framework.context import use_context

    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}), identifiers=[ByHeader()]
    )
    bus = BoundedContext("tenancy-refused-twice", log_after_execution=False)
    arrived = Credentials(transport="http", headers={"x-tenant-id": "globex"})
    with security.authenticated_as(bus, arrived):
        with bus.context({"user_id": "ana"}, kind=EntrypointKind.REST):
            with use_context().scoped():
                for _ in range(2):
                    with pytest.raises(TenantNotAllowed):
                        tenancy.tenants


def test_a_suspended_company_takes_its_branches_out_with_it():
    catalog = InMemoryTenantCatalog(
        Tenant("acme", status=TenantStatus.OFFBOARDED), Tenant("acme-sur", parent="acme")
    )
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}), catalog=catalog, hierarchy=True
    )
    bus = _where_bus(tenancy)
    with pytest.raises(TenantNotAllowed):
        _arrived(bus, {}, {"user_id": "ana", "tenant_id": "acme-sur"})


def test_a_request_s_tenant_for_nobody_with_no_catalog_to_judge_it_is_refused():
    """Nobody to judge against memberships and no catalog to judge the tenant: refused, as a
    tenant named in the context is."""
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}), identifiers=[ByHeader()]
    )
    bus = _where_bus(tenancy)
    with pytest.raises(TenantNotAllowed):
        _arrived(bus, {"x-tenant-id": "globex"})


def test_a_header_naming_a_tenant_the_catalog_does_not_hold_is_refused():
    """A header names a tenant — a typo is an error, never the next identifier's tenant; a host
    the catalog does not hold is no tenant."""
    tenancy = Tenancy(
        catalog=InMemoryTenantCatalog.of("acme"),
        identifiers=[ByHeader(), BySubdomain("app.sincpro.com")],
    )
    bus = _where_bus(tenancy)
    with pytest.raises(TenantNotAllowed, match="unknown"):
        _arrived(bus, {"x-tenant-id": "acme-surr", "host": "acme.app.sincpro.com"})


def test_isolation_outside_every_execution_works_in_the_tenant_the_doors_read():
    """A script of a deployment per customer: no execution, no node to write on — the isolated
    block names the tenant every other door reads."""
    tenancy = Tenancy(identifiers=[ByDeployment("acme")])
    store = MemoryRepository()
    assert tenancy.active == "acme"
    with tenancy.isolated():
        store.save(Sale(total=Decimal("1")))
    assert [one.tenant_id for one in store.fetch_all(Sale).items] == ["acme"]


class CommandEveryCustomer(DataTransferObject):
    pass


class CommandNightly(DataTransferObject):
    pass


def test_a_use_case_that_names_its_own_tenants_runs_without_one_the_caller_may_not_use():
    """Across tenants, or once per tenant: the caller's tenant is not where it works — one it
    may not use is dropped for it, never a refusal; a use case that works in it is refused."""
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["globex"]}),
        catalog=InMemoryTenantCatalog.of("acme", "globex"),
        identifiers=[BySubdomain("app.sincpro.com")],
    )
    bus = _where_bus(tenancy)
    ran: list[str | None] = []

    @bus.feature(CommandEveryCustomer)
    @tenancy.without_tenant(reason="a report of every customer")
    class EveryCustomer(Feature):
        def execute(self, dto: CommandEveryCustomer) -> ResponseWhere:
            return ResponseWhere(
                active=self.tenancy.active, selected=list(self.tenancy.selected)
            )

    @bus.app_service(CommandNightly)
    @tenancy.each_tenant
    class Nightly(ApplicationService):
        def execute(self, dto: CommandNightly) -> None:
            ran.append(self.tenancy.active)

    on_acme = Credentials(transport="http", headers={"host": "acme.app.sincpro.com"})
    with security.authenticated_as(bus, on_acme):
        with bus.context({"user_id": "ana"}, kind=EntrypointKind.REST):
            assert bus(CommandEveryCustomer(), ResponseWhere) == ResponseWhere()
            bus(CommandNightly())
            with pytest.raises(TenantNotAllowed):
                bus(CommandWhere(), ResponseWhere)
    assert sorted(one or "" for one in ran) == ["acme", "globex"]


def test_the_deployment_names_the_tenant_of_a_deployment_per_customer():
    """One deployment per customer: its tenant is configuration, never the caller's word."""
    tenancy = Tenancy(
        memberships=InMemoryMemberships({}), identifiers=[ByHeader(), ByDeployment("acme")]
    )
    bus = _where_bus(tenancy)
    assert _arrived(bus, {}).active == "acme"


def test_identifiers_reach_every_wire_through_what_arrived_with_the_call():
    bus = _where_bus(Tenancy(identifiers=[ByHeader(), BySubdomain("app.sincpro.com")]))
    app = RestGateway([bus], profile=Profile.RPC).app()
    path = next(iter(app.openapi()["paths"]))
    client = TestClient(app, base_url="https://globex.app.sincpro.com")
    assert client.post(path, json={}).json()["active"] == "globex"
    assert (
        client.post(path, json={}, headers={"X-Tenant-Id": "acme"}).json()["active"] == "acme"
    )


# a resource per tenant: the silo and the bridge -------------------------------------------
class Client:
    def __init__(self, url: str) -> None:
        self.url = url
        self.closed = False


def test_a_resource_per_tenant_is_built_from_its_placement_once():
    catalog = InMemoryTenantCatalog(
        Tenant("acme", placement={"url": "https://acme.odoo.com"}),
        Tenant("globex", placement={"url": "https://globex.odoo.com"}),
    )
    tenancy = Tenancy(catalog=catalog)
    built: list[str] = []

    def odoo_of(tenant: Tenant) -> Client:
        built.append(tenant.id)
        return Client(tenant.placement["url"])

    odoo = tenancy.per_tenant(odoo_of, close=lambda client: setattr(client, "closed", True))
    with tenancy.with_tenant("acme"):
        first = odoo.current
        assert odoo.current is first and first.url == "https://acme.odoo.com"
        assert odoo.routed().url == "https://acme.odoo.com"
    with tenancy.with_tenant("globex"):
        assert odoo.current.url == "https://globex.odoo.com"
    catalog.put(Tenant("acme", placement={"url": "https://acme-2.odoo.com"}))
    with tenancy.with_tenant("acme"):
        assert odoo.current.url == "https://acme-2.odoo.com"
    assert first.closed and built == ["acme", "globex", "acme"]
    with pytest.raises(TenantRequired):
        odoo.current


def test_the_least_recently_used_resource_is_let_go_past_the_bound():
    tenancy = Tenancy()
    clients = tenancy.per_tenant(
        lambda t: Client(t.id), max_tenants=2, close=lambda c: setattr(c, "closed", True)
    )
    with tenancy.with_tenant("a"):
        a = clients.current
    with tenancy.with_tenant("b"):
        clients.current
    with tenancy.with_tenant("c"):
        clients.current
    assert a.closed and len(clients) == 2
    clients.forget()
    assert len(clients) == 0


@dataclass
class Sale(TenantOwnedMixin, Entity):
    total: Decimal = Decimal("0")


class CommandSell(DataTransferObject):
    total: Decimal


class ResponseSales(DataTransferObject):
    count: int


class CommandCountSales(DataTransferObject):
    pass


sales_tables = registry(metadata=MetaData())
map_aggregates(
    sales_tables,
    {
        Sale: entity_table(
            "mode_sale", sales_tables.metadata, Column("total", Numeric), *tenant_columns()
        )
    },
)


def test_a_database_per_customer_through_one_repository_the_bus_is_given():
    """The silo model: every customer's database, behind the one `repository` the use cases
    already read — nothing in them names a database."""

    def repository_of(tenant: Tenant) -> Repository:
        database = Database(tenant.placement["url"])
        sales_tables.metadata.create_all(database.engine)
        return Repository(database)

    catalog = InMemoryTenantCatalog(
        Tenant("acme", placement={"url": "sqlite://"}),
        Tenant("globex", placement={"url": "sqlite://"}),
    )
    tenancy = Tenancy(catalog=catalog)
    repositories = tenancy.per_tenant(repository_of)
    bus = BoundedContext("tenancy-silo", log_after_execution=False)
    bus.add_dependency("repository", repositories.routed())
    tenancy.on(bus)

    @bus.feature(CommandSell)
    class Sell(Feature):
        def execute(self, dto: CommandSell) -> ResponseSales:
            self.repository.save(Sale(total=dto.total))
            return ResponseSales(count=1)

    @bus.feature(CommandCountSales)
    class CountSales(Feature):
        def execute(self, dto: CommandCountSales) -> ResponseSales:
            return ResponseSales(count=self.repository.count(Sale, Criteria()).value)

    for tenant, sold in (("acme", 2), ("globex", 1)):
        with bus.context({"tenant_id": tenant}):
            for _ in range(sold):
                bus(CommandSell(total=Decimal(1)))
    with bus.context({"tenant_id": "acme"}):
        assert bus(CommandCountSales(), ResponseSales).count == 2
    with bus.context({"tenant_id": "globex"}):
        assert bus(CommandCountSales(), ResponseSales).count == 1


# a company and its branches -------------------------------------------------------------
def test_a_company_selected_brings_its_branches_and_writes_stay_in_it():
    catalog = InMemoryTenantCatalog(
        Tenant("acme"),
        Tenant("acme-norte", parent="acme"),
        Tenant("acme-sur", parent="acme"),
        Tenant("acme-sur-1", parent="acme-sur"),
        Tenant("globex"),
    )
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}), catalog=catalog, hierarchy=True
    )
    bus = _where_bus(tenancy)
    with bus.context({"user_id": "ana", "tenant_id": "acme"}, kind=EntrypointKind.REST):
        where = bus(CommandWhere(), ResponseWhere)
    assert where.active == "acme"
    assert set(where.selected) == {"acme", "acme-norte", "acme-sur", "acme-sur-1"}
    with bus.context({"user_id": "ana", "tenant_id": "acme-sur"}, kind=EntrypointKind.REST):
        assert set(bus(CommandWhere(), ResponseWhere).selected) == {"acme-sur", "acme-sur-1"}
    with bus.context({"user_id": "ana", "tenant_id": "globex"}, kind=EntrypointKind.REST):
        with pytest.raises(TenantNotAllowed):
            bus(CommandWhere())

    store = MemoryRepository(
        Sale(tenant_id="acme-norte"), Sale(tenant_id="acme-sur-1"), Sale(tenant_id="globex")
    )
    with tenancy.with_tenant("acme", branches=True), tenancy.isolated():
        assert store.count(Sale, Criteria()).value == 2
        written = Sale()
        store.save(written)
    assert written.tenant_id == "acme"
    with tenancy.with_tenant("acme"), tenancy.isolated():  # what the code names is exact
        assert store.count(Sale, Criteria()).value == 1


class AskedCatalog(InMemoryTenantCatalog):
    """A catalog that counts what it is asked: each one is a statement on a database."""

    asked = 0

    def get(self, tenant_id: str) -> Tenant | None:
        self.asked += 1
        return super().get(tenant_id)

    def descendants(self, tenant_id: str) -> list[Tenant]:
        self.asked += 1
        return super().descendants(tenant_id)


@pytest.mark.parametrize("named", ["acme", "acme-0"])
def test_a_company_of_many_branches_asks_the_catalog_as_often_as_one_of_two(named):
    asked: list[int] = []
    for branches in (2, 200):
        catalog = AskedCatalog(
            Tenant("acme"),
            *(Tenant(f"acme-{one}", parent="acme") for one in range(branches)),
            *(Tenant(f"acme-0-{one}", parent="acme-0") for one in range(branches)),
        )
        bus = _where_bus(
            Tenancy(
                memberships=InMemoryMemberships({"ana": ["acme"]}),
                catalog=catalog,
                hierarchy=True,
            )
        )
        with bus.context({"user_id": "ana", "tenant_id": named}, kind=EntrypointKind.REST):
            selected = bus(CommandWhere(), ResponseWhere).selected
        assert len(selected) == 1 + branches * (2 if named == "acme" else 1)
        asked.append(catalog.asked)

    assert asked[0] == asked[1]


def test_a_suspended_branch_never_blocks_its_company_and_takes_its_own_branches_out():
    catalog = InMemoryTenantCatalog(
        Tenant("acme"),
        Tenant("acme-norte", parent="acme"),
        Tenant("acme-sur", parent="acme", status=TenantStatus.SUSPENDED),
        Tenant("acme-sur-1", parent="acme-sur"),
    )
    bus = _where_bus(
        Tenancy(
            memberships=InMemoryMemberships({"ana": ["acme"]}),
            catalog=catalog,
            hierarchy=True,
        )
    )
    with bus.context({"user_id": "ana", "tenant_id": "acme"}, kind=EntrypointKind.REST):
        assert set(bus(CommandWhere(), ResponseWhere).selected) == {"acme", "acme-norte"}


def test_a_run_per_tenant_processes_each_tenant_once_under_a_hierarchy():
    """The code names each tenant exactly: a company's run never reaches its branches, which
    run on their own — no record processed twice."""
    catalog = InMemoryTenantCatalog(
        Tenant("acme"), Tenant("acme-norte", parent="acme"), Tenant("acme-sur", parent="acme")
    )
    tenancy = Tenancy(catalog=catalog, hierarchy=True)
    store = MemoryRepository(
        *(Sale(tenant_id=one) for one in ("acme", "acme-norte", "acme-sur"))
    )

    def pending() -> int:
        with tenancy.isolated():
            return store.count(Sale, Criteria()).value

    assert tenancy.each(pending) == {"acme": 1, "acme-norte": 1, "acme-sur": 1}


# the settings of a tenant ---------------------------------------------------------------
class InvoicingSettings(BaseModel):
    series: str = "F"
    copies: int = 1


def test_the_settings_of_the_active_tenant_read_typed_with_their_defaults():
    catalog = InMemoryTenantCatalog(
        Tenant("acme", settings={"invoicing": {"series": "F-ACME", "copies": "2"}}),
        Tenant("globex"),
    )
    tenancy = Tenancy(catalog=catalog)
    with tenancy.with_tenant("acme"):
        settings = tenancy.settings(InvoicingSettings, "invoicing")
        assert (settings.series, settings.copies) == ("F-ACME", 2)
    with tenancy.with_tenant("globex"):
        assert tenancy.settings(InvoicingSettings, "invoicing") == InvoicingSettings()


class CountingCatalog(InMemoryTenantCatalog):
    asked = 0

    def get(self, tenant_id):
        CountingCatalog.asked += 1
        return super().get(tenant_id)


def test_the_record_a_call_validated_is_the_one_its_use_case_reads():
    catalog = CountingCatalog(Tenant("acme", settings={"invoicing": {"series": "F-ACME"}}))
    tenancy = Tenancy(catalog=catalog)
    CountingCatalog.asked = 0
    with tenancy.with_tenant("acme"):
        assert tenancy.tenant() is not None
        tenancy.settings(InvoicingSettings, "invoicing")
    assert CountingCatalog.asked == 1


# every tenant, several at once ------------------------------------------------------------
def test_each_tenant_runs_several_at_once_each_in_its_own_tenant():
    """Four tenants meet at a barrier only when four run at once — one at a time would wait
    there until it gave up."""
    import threading

    catalog = InMemoryTenantCatalog.of(*(f"t{number}" for number in range(8)))
    tenancy = Tenancy(catalog=catalog)
    together = threading.Barrier(4, timeout=5)

    def remind() -> str | None:
        together.wait()
        return tenancy.active

    answers = tenancy.each(remind, concurrency=4)
    assert answers == {f"t{number}": f"t{number}" for number in range(8)}


# a member's role is its role in auth ------------------------------------------------------
def test_roles_held_on_a_company_add_up_on_its_branches():
    """As role assignments on a scope: a membership in a branch never takes away what the
    company grants."""
    from sincpro_framework.plugins.tenancy.adapters.grants import MembershipRoles

    memberships = InMemoryMemberships(
        {"ana": {"acme": "admin", "acme-sur": None, "acme-norte": "viewer"}}
    )
    tenants = InMemoryTenantCatalog(
        Tenant("acme"), Tenant("acme-sur", parent="acme"), Tenant("acme-norte", parent="acme")
    )
    roles = MembershipRoles(memberships, tenants)
    assert roles.grants_of("ana", "acme-sur").roles == {"admin"}
    assert roles.grants_of("ana", "acme-norte").roles == {"admin", "viewer"}
    assert MembershipRoles(memberships).grants_of("ana", "acme-norte").roles == {"viewer"}


def test_a_member_s_role_in_a_tenant_is_its_role_there_and_a_branch_inherits_it():
    from sincpro_framework.plugins.auth import Identity
    from sincpro_framework.plugins.auth.grants import GrantResolver
    from sincpro_framework.plugins.tenancy.adapters.grants import MembershipRoles
    from tests.plugins.auth.test_grants import BillingPermission, catalog

    memberships = InMemoryMemberships({"user:ana": {"acme": "billing.manager"}})
    tenants = InMemoryTenantCatalog(Tenant("acme"), Tenant("acme-sur", parent="acme"))
    resolver = GrantResolver(catalog, MembershipRoles(memberships, tenants))
    assert (
        BillingPermission.ISSUE
        in resolver.resolve(Identity.user("user:ana", tenant="acme")).permissions
    )
    assert (
        BillingPermission.ISSUE
        in resolver.resolve(Identity.user("user:ana", tenant="acme-sur")).permissions
    )
    assert (
        resolver.resolve(Identity.user("user:ana", tenant="globex")).permissions
        == frozenset()
    )


def test_a_schema_per_customer_through_the_same_repository(tmp_path):
    """The schema model: one database, a schema per customer, SQLAlchemy's schema map per
    tenant — SQLite stands for it with a database attached per schema."""
    from sqlalchemy import event

    main = tmp_path / "main.db"

    def repository_of(tenant: Tenant) -> Repository:
        schema = {"schema_translate_map": {None: tenant.placement["schema"]}}
        database = Database(f"sqlite:///{main}", execution_options=schema)

        @event.listens_for(database.engine, "connect")
        def attach(connection, _record):
            for one in ("acme", "globex"):
                connection.execute(f"ATTACH DATABASE '{tmp_path / one}.db' AS {one}")

        sales_tables.metadata.create_all(database.engine)
        return Repository(database)

    catalog = InMemoryTenantCatalog(
        Tenant("acme", placement={"schema": "acme"}),
        Tenant("globex", placement={"schema": "globex"}),
    )
    tenancy = Tenancy(catalog=catalog)
    repository = tenancy.per_tenant(repository_of).routed()
    with tenancy.with_tenant("acme"):
        repository.save(Sale(total=Decimal(1)))
        repository.save(Sale(total=Decimal(2)))
    with tenancy.with_tenant("globex"):
        repository.save(Sale(total=Decimal(3)))
        assert repository.count(Sale, Criteria()).value == 1
    with tenancy.with_tenant("acme"):
        assert repository.count(Sale, Criteria()).value == 2


# the built-in reads over a database per customer -----------------------------------------
@dataclass
class Note(Entity):
    text: str = ""


class ResponseNote(ResponseRecord):
    note: Note


class ResponseNotes(ResponsePaginatedQuery):
    notes: list[Note]


class QueryGetNote(Get[Note, ResponseNote]):
    pass


class QueryListNotes(Search[Note, ResponseNotes]):
    pass


def test_entity_reads_read_the_active_customer_s_database_through_the_routed_repository():
    """`EntityReads` checks it was given a repository: the routed one answers for the active
    tenant's, so the built-in reads work unchanged in the silo model."""
    stores = {"acme": MemoryRepository(), "globex": MemoryRepository()}
    tenancy = Tenancy(catalog=InMemoryTenantCatalog.of("acme", "globex"))

    def repository_of(tenant: Tenant) -> MemoryRepository:
        return stores[tenant.id]

    repositories = tenancy.per_tenant(repository_of)
    bus = BoundedContext("tenancy-silo-reads", log_after_execution=False)
    bus.add_dependency("repository", repositories.routed())
    tenancy.on(bus)

    @bus.feature([QueryGetNote, QueryListNotes])
    class Notes(EntityReads[Note]):
        pass

    acme_note = Note(text="acme")
    stores["acme"].add(acme_note)
    stores["globex"].add(Note(text="globex"), Note(text="globex 2"))
    with bus.context({"tenant_id": "acme"}):
        got = bus(QueryGetNote(id=acme_note.id), ResponseNote)
        assert got is not None and got.note.text == "acme"
        listed = bus(QueryListNotes(), ResponseNotes)
        assert listed is not None and [one.text for one in listed.notes] == ["acme"]
    with bus.context({"tenant_id": "globex"}):
        listed = bus(QueryListNotes(), ResponseNotes)
        assert listed is not None and len(listed.notes) == 2
    with pytest.raises(TenantNotAllowed):
        with bus.context({"tenant_id": "initech"}):
            repositories.of("initech")


def test_a_resource_is_never_built_for_a_tenant_the_catalog_does_not_serve():
    catalog = InMemoryTenantCatalog(
        Tenant("acme"), Tenant("globex", status=TenantStatus.SUSPENDED)
    )
    tenancy = Tenancy(catalog=catalog)
    clients = tenancy.per_tenant(lambda t: Client(t.id))
    with pytest.raises(TenantNotAllowed, match="suspended"):
        clients.of("globex")
    with pytest.raises(TenantNotAllowed, match="unknown"):
        clients.of("initech")
    from sincpro_framework.exceptions import ProgrammingError

    with pytest.raises(ProgrammingError):
        tenancy.per_tenant(lambda t: Client(t.id), max_tenants=0)


# a resource per tenant under load --------------------------------------------------------
def test_a_slow_build_delays_only_its_own_tenant():
    import threading

    tenancy = Tenancy()
    acme_may_finish = threading.Event()

    def build(tenant: Tenant) -> Client:
        if tenant.id == "acme":
            acme_may_finish.wait(timeout=5)
        return Client(tenant.id)

    clients = tenancy.per_tenant(build)
    slow = threading.Thread(target=lambda: clients.of("acme"))
    slow.start()
    try:
        assert clients.of("globex").url == "globex"  # served while acme is still building
    finally:
        acme_may_finish.set()
        slow.join()
    assert clients.of("acme").url == "acme"


def test_a_build_that_asks_for_its_own_tenant_is_refused_never_stuck():
    from sincpro_framework.exceptions import ProgrammingError

    tenancy = Tenancy()
    clients: list = []
    clients.append(tenancy.per_tenant(lambda t: clients[0].of(t.id)))
    with pytest.raises(ProgrammingError, match="asked for"):
        clients[0].of("acme")


def test_a_programming_error_stops_the_tenants_not_started_and_waits_for_the_running():
    """The code's error is the same in every tenant: what has not started never does, what runs
    ends, and then it is raised."""
    import time

    from sincpro_framework.exceptions import ProgrammingError

    names = [f"t{number}" for number in range(1, 9)]
    tenancy = Tenancy(catalog=InMemoryTenantCatalog.of(*names))
    ran: list[str] = []

    def run() -> None:
        tenant = str(tenancy.active)
        ran.append(tenant)
        if tenant == "t2":
            raise ProgrammingError("the same in every tenant")
        time.sleep(0.5 if tenant == "t1" else 0.2)

    with pytest.raises(ProgrammingError):
        tenancy.each(run, concurrency=2)
    assert set(ran) <= {"t1", "t2", "t3"}


def test_builds_that_wait_on_each_other_are_refused_never_stuck():
    """The bridge, twice over: acme's build asks for the shared resource while the shared build
    asks for acme's, on two threads — one of them is refused, neither hangs."""
    import threading

    from sincpro_framework.exceptions import ProgrammingError

    tenancy = Tenancy()
    both_building = threading.Barrier(2)
    first_builds = {"acme", "shared"}
    clients: list = []

    def build(tenant: Tenant) -> Client:
        if tenant.id in first_builds:
            first_builds.discard(tenant.id)
            both_building.wait(timeout=5)
            clients[0].of("shared" if tenant.id == "acme" else "acme")
        return Client(tenant.id)

    clients.append(tenancy.per_tenant(build))
    refused: list[ProgrammingError] = []

    def ask(tenant: str) -> None:
        try:
            clients[0].of(tenant)
        except ProgrammingError as error:
            refused.append(error)

    asking = [
        threading.Thread(target=ask, args=(one,), daemon=True) for one in ("acme", "shared")
    ]
    for one in asking:
        one.start()
    for one in asking:
        one.join(timeout=10)
    assert not any(one.is_alive() for one in asking)
    assert len(refused) == 1 and "circle" in str(refused[0])
    assert {clients[0].of("acme").url, clients[0].of("shared").url} == {"acme", "shared"}


def test_a_resource_per_tenant_is_handed_only_for_a_tenant_the_caller_may_use():
    """`current` validates the tenant itself — on a bus `tenancy.on(...)` never reached too."""
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}),
        catalog=InMemoryTenantCatalog.of("acme", "globex"),
    )
    clients = tenancy.per_tenant(lambda t: Client(t.id))
    bus = BoundedContext("tenancy-unattached", log_after_execution=False)
    with bus.context({"user_id": "ana", "tenant_id": "acme"}, kind=EntrypointKind.REST):
        assert clients.current.url == "acme"
    with bus.context({"user_id": "ana", "tenant_id": "globex"}, kind=EntrypointKind.REST):
        with pytest.raises(TenantNotAllowed):
            clients.current


def test_an_isolated_view_answers_python_itself_without_reaching_the_repository():
    import copy

    view = Tenancy().repository(MemoryRepository())
    assert copy.copy(view) is view and copy.deepcopy(view) is view
    assert not hasattr(view, "__wrapped__")


def test_a_routed_resource_answers_python_itself_without_a_tenant():
    """What Python asks of the object itself — a special name, a copy — is never routed: no
    tenant is needed, nothing is built."""
    import copy

    built: list[str] = []
    tenancy = Tenancy()

    def client_of(tenant: Tenant) -> Client:
        built.append(tenant.id)
        return Client(tenant.id)

    routed = tenancy.per_tenant(client_of).routed()
    assert not hasattr(routed, "__wrapped__") and not hasattr(routed, "__IS_PROVIDER__")
    assert copy.copy(routed) is routed and copy.deepcopy(routed) is routed
    with pytest.raises(TenantRequired):
        routed.url
    with tenancy.with_tenant("acme"):
        assert copy.deepcopy({"client": routed})["client"].url == "acme"
    assert built == ["acme"]


def test_isinstance_on_a_routed_resource_never_builds_nor_raises():
    from sincpro_framework.ddd.repositories import IRepository

    built: list[str] = []
    tenancy = Tenancy(catalog=InMemoryTenantCatalog.of("acme"))

    def repository_of(tenant: Tenant) -> MemoryRepository:
        built.append(tenant.id)
        return MemoryRepository()

    unknown = tenancy.per_tenant(lambda tenant: repository_of(tenant)).routed()
    annotated = tenancy.per_tenant(repository_of).routed()
    declared = tenancy.per_tenant(
        lambda tenant: repository_of(tenant), kind=MemoryRepository
    ).routed()
    assert not isinstance(unknown, IRepository)
    assert isinstance(annotated, IRepository) and isinstance(declared, IRepository)
    assert built == []
    with tenancy.with_tenant("acme"):
        assert unknown.count is not None and built == ["acme"]
        assert not isinstance(unknown, IRepository)  # never learnt from the order of calls
        assert isinstance(tenancy.repository(declared), IRepository)


def test_the_code_asks_for_a_subtree_by_name_hierarchy_on_or_not():
    from sincpro_framework.exceptions import ProgrammingError

    catalog = InMemoryTenantCatalog(Tenant("acme"), Tenant("acme-sur", parent="acme"))
    tenancy = Tenancy(catalog=catalog)
    with tenancy.with_tenant("acme", branches=True) as tenants:
        assert set(tenants.selected) == {"acme", "acme-sur"}
    with tenancy.with_tenants(["acme"], branches=True) as tenants:
        assert tenants.active == "acme" and set(tenants.selected) == {"acme", "acme-sur"}
    with tenancy.with_tenant("acme") as tenants:
        assert tenants.selected == ("acme",)
    with pytest.raises(ProgrammingError, match="catalog"):
        with Tenancy().with_tenant("acme", branches=True):
            pass
    with pytest.raises(ProgrammingError, match="catalog"):
        Tenancy(hierarchy=True)


def test_a_settings_section_cleared_reads_as_its_defaults():
    catalog = InMemoryTenantCatalog(Tenant("acme", settings={"invoicing": None}))
    tenancy = Tenancy(catalog=catalog)
    with tenancy.with_tenant("acme"):
        assert tenancy.settings(InvoicingSettings, "invoicing") == InvoicingSettings()


def test_settings_are_a_tenant_s_own_never_a_default_taken_for_them():
    tenancy = Tenancy(catalog=InMemoryTenantCatalog.of("acme"))
    with pytest.raises(TenantRequired):
        tenancy.settings(InvoicingSettings, "invoicing")


def test_each_answers_in_the_order_the_tenants_were_named():
    import time

    tenancy = Tenancy()

    def run() -> str | None:
        time.sleep(0.2 if tenancy.active == "acme" else 0)
        return tenancy.active

    answers = tenancy.each(run, ["acme", "globex", "initech"], concurrency=3)
    assert list(answers) == ["acme", "globex", "initech"]


def test_a_resource_tenants_share_is_closed_once_none_of_them_holds_it():
    """The bridge: pooled tenants answer one shared resource — letting one tenant go, or
    rebuilding it to the same object, never closes what the others still use."""
    shared = Client("shared")
    catalog = InMemoryTenantCatalog(
        Tenant("acme", placement={"pool": 1}), Tenant("globex"), Tenant("own")
    )
    tenancy = Tenancy(catalog=catalog)
    closed: list[str] = []

    def build(tenant: Tenant) -> Client:
        return Client("own") if tenant.id == "own" else shared

    clients = tenancy.per_tenant(build, max_tenants=2, close=lambda c: closed.append(c.url))
    clients.of("acme")
    catalog.put(Tenant("acme", placement={"pool": 2}))
    clients.of("acme")  # rebuilt to the same object: still held
    clients.of("globex")
    clients.of("own")  # acme let go: globex still holds the shared one
    assert closed == []
    clients.forget("globex")  # the last tenant holding it
    assert closed == ["shared"]


def test_a_close_that_raises_never_stops_the_call_nor_the_other_closes():
    tenancy = Tenancy()
    closed: list[str] = []

    def close(client: Client) -> None:
        if client.url == "a":
            raise ConnectionError("already gone")
        closed.append(client.url)

    evicting = tenancy.per_tenant(lambda t: Client(t.id), max_tenants=1, close=close)
    evicting.of("a")
    assert evicting.of("b").url == "b"
    forgetting = tenancy.per_tenant(lambda t: Client(t.id), close=close)
    for one in ("a", "b", "c"):
        forgetting.of(one)
    forgetting.forget()
    assert closed == ["b", "c"] and len(forgetting) == 0
