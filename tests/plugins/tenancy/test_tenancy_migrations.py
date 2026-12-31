"""Each tenant's own stores migrated tenant by tenant — `tenancy.migrations(migrations_of)` — for
a service with a database per tenant:

- every active tenant is moved to the last step, each answering what it applied; a suspended one
  is not touched;
- a tenant that stops — a step that failed, a dirty store, a tenant not served in that status —
  is that tenant's answer: the others go on, one at a time or several at once;
- a `ProgrammingError` of the code is the same in every tenant: nothing starts after it;
- where each tenant stands is one call; a tenant being set up is migrated before it is served;
- the migrations command line reaches them with `--tenant` and `--every-tenant`;
- on Alembic, each tenant's database gets the tables and a position of its own.

Each tenant's store is an `InMemoryEngine` of its own; the steps are the same files for all.
"""

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, inspect

from sincpro_framework.data_layer.migrations import (
    BoundedContextMigrations,
    ChainState,
    MigrationFailed,
    MigrationRefused,
    Migrations,
    command_line,
)
from sincpro_framework.data_layer.migrations.adapters.in_memory import InMemoryEngine
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.tenancy import Tenancy, Tenant, TenantNotAllowed, TenantStatus
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryTenantCatalog


class Stores:
    """Each tenant's own store, and the `Migrations` of one tenant built on it."""

    def __init__(self, folder: Path, *tenants: str) -> None:
        self.folder = folder
        self.engines = {one: InMemoryEngine() for one in tenants}
        self.seen: list[tuple[str, TenantStatus]] = []

    def migrations_of(self, tenant: Tenant) -> Migrations:
        self.seen.append((tenant.id, tenant.status))
        billing = BoundedContextMigrations("billing", self.folder)
        billing.store("main", self.engines.setdefault(tenant.id, InMemoryEngine()))
        return Migrations([billing])


@pytest.fixture
def stores(tmp_path) -> Stores:
    stores = Stores(tmp_path / "billing", "acme", "globex", "initech")
    authoring = stores.migrations_of(Tenant("author"))
    authoring.revision("billing", "main", "create invoice")
    authoring.revision("billing", "main", "add due date")
    stores.seen.clear()
    return stores


@pytest.fixture
def tenancy() -> Tenancy:
    return Tenancy(
        catalog=InMemoryTenantCatalog(
            Tenant("acme"),
            Tenant("globex"),
            Tenant("initech"),
            Tenant("hooli", status=TenantStatus.SUSPENDED),
        )
    )


def messages(answered, tenant: str) -> list[str]:
    return [step.message for step in answered[tenant].applied]


def test_every_active_tenant_is_moved_to_the_last_step_and_says_what_it_applied(
    tenancy, stores
):
    tenants = tenancy.migrations(stores.migrations_of)

    answered = tenants.upgrade()

    assert list(answered) == ["acme", "globex", "initech"]
    assert all(one.failure is None for one in answered.values())
    assert messages(answered, "acme") == ["create invoice", "add due date"]
    assert "hooli" not in stores.engines
    assert all(one.applied == () for one in tenants.upgrade().values())


@pytest.mark.parametrize("concurrency", [1, 3])
def test_a_tenant_that_stops_is_its_own_answer_and_the_others_go_on(
    tenancy, stores, concurrency
):
    second = stores.migrations_of(Tenant("author")).status().timeline[1][0]
    stores.engines["globex"] = InMemoryEngine(transactional=False)
    stores.engines["globex"].fail_on(second.id)
    tenants = tenancy.migrations(stores.migrations_of)

    first_run = tenants.upgrade(concurrency=concurrency)

    assert isinstance(first_run["globex"].failure, MigrationFailed)
    assert (
        messages(first_run, "acme")
        == messages(first_run, "initech")
        == [
            "create invoice",
            "add due date",
        ]
    )
    refused = tenants.upgrade(concurrency=concurrency)["globex"].failure
    assert isinstance(refused, MigrationRefused) and "is dirty" in str(refused)


def test_with_no_catalog_the_tenants_named_are_migrated(stores):
    tenants = Tenancy().migrations(stores.migrations_of)

    answered = tenants.upgrade(tenants=["acme"])

    assert messages(answered, "acme") == ["create invoice", "add due date"]
    assert stores.seen == [("acme", TenantStatus.ACTIVE)]


def test_a_tenant_named_twice_is_migrated_once(tenancy, stores):
    tenants = tenancy.migrations(stores.migrations_of)

    answered = tenants.upgrade(tenants=["acme", "acme"], concurrency=2)

    assert list(answered) == ["acme"]
    assert stores.seen == [("acme", TenantStatus.ACTIVE)]


def test_a_tenant_not_served_in_that_status_is_its_own_answer(tenancy, stores):
    tenants = tenancy.migrations(stores.migrations_of)

    answered = tenants.upgrade(tenants=["acme", "hooli"])

    assert messages(answered, "acme") == ["create invoice", "add due date"]
    assert isinstance(answered["hooli"].failure, TenantNotAllowed)


def test_a_programming_error_of_the_code_stops_every_tenant(tenancy, stores):
    def broken(tenant: Tenant) -> Migrations:
        stores.seen.append((tenant.id, tenant.status))
        raise ProgrammingError("the same in every tenant")

    with pytest.raises(ProgrammingError):
        tenancy.migrations(broken).upgrade()

    assert stores.seen == [("acme", TenantStatus.ACTIVE)]


def test_where_each_tenant_stands_is_one_call(tenancy, stores):
    tenants = tenancy.migrations(stores.migrations_of)
    tenants.upgrade(tenants=["acme"])

    answered = tenants.status()

    states = {
        tenant: one.status.chains["billing/main"].state
        for tenant, one in answered.items()
        if one.status is not None
    }
    assert states == {
        "acme": ChainState.UP_TO_DATE,
        "globex": ChainState.BEHIND,
        "initech": ChainState.BEHIND,
    }


def test_a_tenant_being_set_up_is_migrated_before_it_is_served(tenancy, stores):
    tenancy.put_tenant(Tenant("nuevo", status=TenantStatus.PROVISIONING))
    tenants = tenancy.migrations(stores.migrations_of)

    migrated = tenants.upgrade(tenants=["nuevo"], status=TenantStatus.PROVISIONING)["nuevo"]
    assert tenancy.catalog is not None
    found = tenancy.catalog.get("nuevo")
    assert found is not None
    tenancy.put_tenant(replace(found, status=TenantStatus.ACTIVE))

    assert migrated.failure is None and len(migrated.applied) == 2
    assert stores.seen == [("nuevo", TenantStatus.PROVISIONING)]
    assert "nuevo" in tenancy.catalog.ids()


def test_the_command_line_reaches_each_tenant_by_name_or_all_at_once(tenancy, stores, capsys):
    shared = stores.migrations_of(Tenant("shared"))
    tenants = tenancy.migrations(stores.migrations_of)

    assert command_line(shared, ["upgrade", "--tenant", "acme"], tenants=tenants) == 0
    assert "acme" in capsys.readouterr().out
    assert command_line(shared, ["status", "--every-tenant"], tenants=tenants) == 0
    printed = capsys.readouterr().out
    assert "acme" in printed and "up to date" in printed and "behind" in printed

    second = shared.status().timeline[1][0]
    stores.engines["globex"].fail_on(second.id)
    assert command_line(shared, ["upgrade", "--every-tenant"], tenants=tenants) == 1
    failed = capsys.readouterr()
    assert "globex" in failed.err and "initech" in failed.out


def test_a_tenant_named_on_a_command_line_with_no_tenants_is_refused(stores):
    shared = stores.migrations_of(Tenant("shared"))

    with pytest.raises(SystemExit) as refused:
        command_line(shared, ["upgrade", "--every-tenant"])

    assert refused.value.code == 2


def test_on_alembic_each_tenant_s_database_gets_the_tables_and_a_position_of_its_own(
    tmp_path,
):
    tables = MetaData()
    Table(
        "invoice",
        tables,
        Column("id", Integer, primary_key=True),
        Column("number", String(20)),
    )
    databases = {
        one: Database(f"sqlite:///{tmp_path / f'{one}.sqlite3'}")
        for one in ("author", "acme", "globex")
    }

    def migrations_of(tenant: Tenant) -> Migrations:
        billing = BoundedContextMigrations("billing", tmp_path / "billing")
        billing.store("main", AlembicEngine(tables, databases[tenant.id]))
        return Migrations([billing])

    migrations_of(Tenant("author")).revision("billing", "main", "create invoice")
    tenancy = Tenancy(catalog=InMemoryTenantCatalog.of("acme", "globex"))

    answered = tenancy.migrations(migrations_of).upgrade()

    assert all(len(one.applied) == 1 and one.failure is None for one in answered.values())
    for tenant in ("acme", "globex"):
        assert "invoice" in inspect(databases[tenant].engine).get_table_names()
    states = tenancy.migrations(migrations_of).status()
    assert {
        tenant: one.status.chains["billing/main"].state
        for tenant, one in states.items()
        if one.status is not None
    } == {"acme": ChainState.UP_TO_DATE, "globex": ChainState.UP_TO_DATE}
