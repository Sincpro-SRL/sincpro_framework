"""`TenantCatalogContract` and `MembershipsContract`: what every catalog and every memberships of
tenancy must do — a project answering them its own way (an identity provider's organizations,
an Odoo's companies, a control plane) proves it by inheriting the class. `TenantIsolationContract`:
what a project's bounded context must do — never answer one tenant what another holds.

    class TestOurCatalog(TenantCatalogContract):
        def make_catalog(self) -> TenantCatalog:
            return OurCatalog(...)          new and empty for each test

    class TestBillingIsolation(TenantIsolationContract):
        def make_bounded_context(self) -> BoundedContext: ...
        def seed(self, billing: BoundedContext, tenant: str) -> list[str]: ...

"""

import json
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, SecretStr, ValidationError

from sincpro_framework.context import ContextKey
from sincpro_framework.ddd import ExportFormat, Streamed
from sincpro_framework.introspection.entity_tags import Role, only_reads, role_of
from sincpro_framework.plugins.tenancy import (
    Memberships,
    Tenancy,
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.declaration import TenantDeclaration
from sincpro_framework.test_environment.unit import exceptions

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


class TenantCatalogContract:
    """Inherit, answer `make_catalog` with a new, empty catalog, and run with pytest."""

    def make_catalog(self) -> TenantCatalog:
        """Answer a new, empty catalog."""
        raise NotImplementedError("answer a new, empty TenantCatalog")

    def test_a_tenant_put_is_found_with_its_status(self) -> None:
        catalog = self.make_catalog()
        catalog.put(Tenant("acme", "Acme"))
        found = catalog.get("acme")
        assert found is not None and (found.name, found.status) == (
            "Acme",
            TenantStatus.ACTIVE,
        )
        assert catalog.get("nobody") is None

    def test_ids_answer_the_tenants_of_one_status_only(self) -> None:
        """What a job run per tenant iterates: the active ones, never a suspended one."""
        catalog = self.make_catalog()
        catalog.put(Tenant("acme"))
        catalog.put(Tenant("globex", status=TenantStatus.SUSPENDED))
        assert catalog.ids() == ["acme"]
        assert catalog.ids(TenantStatus.SUSPENDED) == ["globex"]

    def test_what_a_tenant_says_of_itself_comes_back_whole(self) -> None:
        """Its parent, where its data lives and how it is configured."""
        catalog = self.make_catalog()
        catalog.put(
            Tenant(
                "acme-sur",
                "Acme Sur",
                parent="acme",
                placement={"url": "postgresql://acme-sur"},
                settings={"invoicing": {"series": "F-SUR"}},
            )
        )
        found = catalog.get("acme-sur")
        assert found is not None
        assert (found.parent, dict(found.placement), dict(found.settings)) == (
            "acme",
            {"url": "postgresql://acme-sur"},
            {"invoicing": {"series": "F-SUR"}},
        )

    def test_placement_and_settings_come_back_as_json(self) -> None:
        """What is not JSON comes back as its text, a secret as the value it holds — the same
        from every catalog, so a Feature tested against one reads what it reads in production.
        """
        catalog = self.make_catalog()
        catalog.put(
            Tenant(
                "acme",
                placement={"url": "https://acme.odoo.com", "key": SecretStr("odoo-key")},
                settings={"limit": Decimal("100.5"), "since": date(2026, 1, 1)},
            )
        )
        found = catalog.get("acme")
        assert found is not None
        assert dict(found.placement) == {"url": "https://acme.odoo.com", "key": "odoo-key"}
        assert dict(found.settings) == {"limit": "100.5", "since": "2026-01-01"}

    def test_children_are_the_tenants_directly_under_one(self) -> None:
        catalog = self.make_catalog()
        catalog.put(Tenant("acme"))
        catalog.put(Tenant("acme-norte", parent="acme"))
        catalog.put(Tenant("acme-sur", parent="acme"))
        catalog.put(Tenant("acme-sur-1", parent="acme-sur"))
        assert sorted(catalog.children("acme")) == ["acme-norte", "acme-sur"]
        assert catalog.children("acme-norte") == []

    def test_descendants_are_every_tenant_under_one_at_any_depth(self) -> None:
        """Whatever their status — which of them to serve is tenancy's to decide."""
        catalog = self.make_catalog()
        catalog.put(Tenant("acme"))
        catalog.put(Tenant("acme-sur", parent="acme", status=TenantStatus.SUSPENDED))
        catalog.put(Tenant("acme-sur-1", parent="acme-sur"))
        catalog.put(Tenant("globex"))
        found = {one.id: one.status for one in catalog.descendants("acme")}
        assert found == {
            "acme-sur": TenantStatus.SUSPENDED,
            "acme-sur-1": TenantStatus.ACTIVE,
        }
        assert catalog.descendants("globex") == []

    def test_a_status_change_replaces_the_tenant(self) -> None:
        catalog = self.make_catalog()
        catalog.put(Tenant("acme"))
        catalog.put(Tenant("acme", status=TenantStatus.OFFBOARDED))
        found = catalog.get("acme")
        assert found is not None and found.status is TenantStatus.OFFBOARDED
        assert catalog.ids() == []


class MembershipsContract:
    """Inherit, answer `make_memberships` with new, empty memberships, and run with pytest."""

    def make_memberships(self) -> Memberships:
        """Answer new, empty memberships."""
        raise NotImplementedError("answer new, empty Memberships")

    def test_a_subject_belongs_where_it_joined_with_its_role(self) -> None:
        memberships = self.make_memberships()
        memberships.join("ana", "acme", "admin")
        memberships.join("ana", "globex")
        held = memberships.tenants_of("ana")
        assert {tenant: one.role for tenant, one in held.items()} == {
            "acme": "admin",
            "globex": None,
        }
        assert memberships.tenants_of("bea") == {}

    def test_joining_again_changes_the_role_and_leaving_ends_it(self) -> None:
        memberships = self.make_memberships()
        memberships.join("ana", "acme", "member")
        memberships.join("ana", "acme", "admin")
        assert memberships.members_of("acme") == {"ana": "admin"}
        memberships.leave("ana", "acme")
        memberships.leave("ana", "never-joined")
        assert memberships.tenants_of("ana") == {}
        assert memberships.members_of("acme") == {}


class TenantIsolationContract:
    """Inherit, answer `make_bounded_context` and `seed`, and run with pytest: what one tenant
    holds is never answered to another — by any read of the bus, nor by one naming its record.

        class TestBillingIsolation(TenantIsolationContract):
            def make_bounded_context(self) -> BoundedContext:
                return build_billing(MemoryRepository())            new for each test

            def seed(self, billing: BoundedContext, tenant: str) -> list[str]:
                issued = billing(CommandIssueInvoice(total=100), ResponseInvoice)
                return [issued.id, issued.number]

    Context: each tenant's `seed` runs in it, isolated — what it saves, through the bus or a
    repository, is stamped with it. Then every read of the bus (`reads`) runs as each tenant and
    its answer — an export's rows too — names none of the other's records; every read by identity — the framework's
    `Get` and `GetMany` — runs naming each record of the other (`reads_of`) and answers as it
    answers naming a record nobody holds: not found, never "not yours", which tells it exists.
    A read declared across tenants, or once per tenant, is left out: crossing is what it
    declared. The bus speaks as the code does (`billing.context`): memberships are auth's to
    prove, not this contract's.
    """

    tenants: tuple[str, str] = ("acme", "globex")
    """The two tenants seeded — served by the bus's catalog, when it has one."""

    unheld: str = "held-by-nobody"
    """A key no record holds, in the shape the reads by identity accept."""

    def make_bounded_context(self) -> "BoundedContext":
        """Answer the bounded context under test, its `Tenancy` on it — new for each test."""
        raise NotImplementedError(
            "answer the bounded context under test, tenancy.on(bounded_context) done"
        )

    def seed(self, bounded_context: "BoundedContext", tenant: str) -> list[str]:
        """Arrange what `tenant` holds — through `bounded_context` or a repository — and answer
        the text that names each of its records: its id, its number. No other tenant's answer
        may carry it, so it is never the tenant's own id."""
        raise NotImplementedError("arrange what the tenant holds, answer its records' ids")

    def _isolated_reads(self, bounded_context: "BoundedContext") -> list[type]:
        """Every read of `bounded_context`, except one declared across tenants or once per
        tenant."""
        found = []
        for command, handler in bounded_context.handlers().items():
            declared = TenantDeclaration.of(handler)
            if only_reads(command) and (
                declared is None or (declared.across is None and declared.each is None)
            ):
                found.append(command)
        return found

    def _built(self, command: type, **values: Any) -> Any:
        """`command(**values)`, or `None` when it needs what it was not given."""
        try:
            return command(**values)
        except (ValidationError, TypeError):
            return None

    def reads(self, bounded_context: "BoundedContext") -> list[Any]:
        """The reads run as each tenant: every read of `bounded_context` built with no argument
        — an `Export` as JSON Lines, whose rows are read as text —; a project adds the ones that
        take one.

            def reads(self, billing):
                return super().reads(billing) + [QueryInvoicesOf(customer="c-1")]
        """
        built = (
            (
                self._built(command, format=ExportFormat.JSON_LINES)
                if role_of(command) is Role.EXPORT
                else self._built(command)
            )
            for command in self._isolated_reads(bounded_context)
        )
        return [one for one in built if one is not None]

    def reads_of(self, bounded_context: "BoundedContext", record: str) -> list[Any]:
        """The reads naming `record`: every `Get` and `GetMany` of `bounded_context` — a project
        adds its own reads by identity, each built from the key it is given: the contract builds
        them with `unheld` too, to compare.

            def reads_of(self, billing, record):
                return super().reads_of(billing, record) + [QueryInvoiceByNumber(number=record)]
        """
        named = []
        for command in self._isolated_reads(bounded_context):
            role = role_of(command)
            if role is Role.GET:
                named.append(self._built(command, id=record))
            elif role is Role.GET_MANY:
                named.append(self._built(command, ids=[record]))
        return [one for one in named if one is not None]

    def _seeded(self) -> tuple["BoundedContext", dict[str, list[str]]]:
        """A new bounded context with each tenant's records seeded in it, and the text naming
        them."""
        bounded_context = self.make_bounded_context()
        tenancy = Tenancy.of(bounded_context)
        assert (
            tenancy is not None
        ), f"{bounded_context.name} has no Tenancy — tenancy.on({bounded_context.name})"
        held: dict[str, list[str]] = {}
        for tenant in self.tenants:
            with tenancy.with_tenant(tenant), tenancy.isolated():
                held[tenant] = [str(one) for one in self.seed(bounded_context, tenant)]
            assert held[tenant], f"seed(bounded_context, {tenant!r}) named no record"
        return bounded_context, held

    def _answered(self, bounded_context: "BoundedContext", tenant: str, read: Any) -> str:
        """What `read` answered `tenant`, as JSON text — a stream's bytes read once it returned,
        as a wire reads them — or the refusal it raised as the caller's
        (`refused: AggregateNotFound`), whose class is what a caller tells apart."""
        try:
            with bounded_context.context({ContextKey.TENANT_ID: tenant}):
                answer = bounded_context(read)
        except exceptions.ClientError as refused:
            return f"refused: {type(refused).__name__}"
        if isinstance(answer, Streamed):
            return b"".join(answer).decode(errors="replace")
        if isinstance(answer, BaseModel):
            return answer.model_dump_json()
        return json.dumps(answer, default=str)

    def test_the_tenancy_of_the_bus_is_wired_as_declared(self) -> None:
        bounded_context = self.make_bounded_context()
        tenancy = Tenancy.of(bounded_context)
        assert (
            tenancy is not None
        ), f"{bounded_context.name} has no Tenancy — tenancy.on({bounded_context.name})"
        assert tenancy.find_problems() == []

    def test_no_read_answers_a_tenant_what_another_holds(self) -> None:
        """Both ways; and some read answers a tenant its own records — else nothing is proven."""
        bounded_context, held = self._seeded()
        answered_own = False
        for tenant, other in (self.tenants, self.tenants[::-1]):
            for read in self.reads(bounded_context):
                answered = self._answered(bounded_context, tenant, read)
                leaked = [one for one in held[other] if one in answered]
                assert (
                    not leaked
                ), f"{type(read).__name__} answered {tenant!r} what {other!r} holds: {leaked}"
                answered_own = answered_own or any(one in answered for one in held[tenant])
        assert answered_own, (
            "no read answered a tenant its own records, so none proves it never answers "
            "another's — add the reads that list them to `reads`"
        )

    def test_a_read_naming_another_tenant_s_record_finds_nothing(self) -> None:
        """The answer naming it — the key it asked, as `GetMany` lists it missing, aside — is the
        answer naming a record nobody holds."""
        bounded_context, held = self._seeded()
        for tenant, other in (self.tenants, self.tenants[::-1]):
            for record in held[other]:
                asked = zip(
                    self.reads_of(bounded_context, record),
                    self.reads_of(bounded_context, self.unheld),
                    strict=True,
                )
                for read, unheld in asked:
                    answered = self._answered(bounded_context, tenant, read).replace(
                        record, self.unheld
                    )
                    nobody = self._answered(bounded_context, tenant, unheld)
                    assert answered == nobody, (
                        f"{type(read).__name__} answered {tenant!r} the record {record!r} of "
                        f"{other!r} — {answered[:240]} — not as one nobody holds — "
                        f"{nobody[:240]}"
                    )
