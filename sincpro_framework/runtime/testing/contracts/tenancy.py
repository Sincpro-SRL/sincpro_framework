"""`TenantCatalogContract` and `MembershipsContract`: what every catalog and every memberships of
tenancy must do — a project answering them its own way (an identity provider's organizations,
an Odoo's companies, a control plane) proves it by inheriting the class.

    class TestOurCatalog(TenantCatalogContract):
        def make_catalog(self) -> TenantCatalog:
            return OurCatalog(...)          new and empty for each test

"""

from datetime import date
from decimal import Decimal

from pydantic import SecretStr

from sincpro_framework.tenancy import Memberships, Tenant, TenantCatalog, TenantStatus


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
