"""The use cases of tenancy, built in — DTOs to subclass and one Feature that answers them, the
way `EntityReads` answers an entity's reads. A project registers what it wants, guarded as it
guards anything else:

    class QueryMyTenants(GetTenantContext): ...
    class CommandAddMember(JoinTenant): ...

    @accounts.feature([QueryMyTenants, CommandAddMember])
    @auth.requires(AccountsPermission.ADMINISTER)      # the project's rule, for the writes
    class Tenants(TenantUseCases): ...

| DTO | Answer | What it does |
|---|---|---|
| `GetTenantContext` | `ResponseTenantContext` | the caller's active, selected and allowed tenants — a frontend's tenant selector |
| `SwitchTenant` | `ResponseTenantSwitched` | the caller's session moved to another of its tenants, from its next call on, with `Tenancy(sessions=...)` — a company switcher |
| `ListTenants` | `ResponseTenants` | the catalog's tenants in a status |
| `PutTenant` | `ResponseTenant` | adds a tenant, or changes what it names — name, status (suspend, reactivate, offboard), parent, placement, settings; null leaves a field as it is; the change told to `Tenancy(publisher=...)` |
| `ListTenantMembers` | `ResponseTenantMembers` | the subjects of a tenant, with their role |
| `JoinTenant` / `LeaveTenant` | `ResponseMembership` | a subject joins or leaves a tenant — leaving, its sessions there signed out with `Tenancy(sessions=...)` |
| `OpenSupportAccess` / `CloseSupportAccess` | `ResponseSupportAccess` | the caller let into a tenant for support, with a reason, for some minutes — or closed before it ends |

A caller whose active tenant is no longer served — suspended — is refused everywhere, the switch
out of it included, unless the use case that answers it names its own tenants:

    @accounts.feature([QueryMyTenants, CommandSwitchTenant])
    @tenancy.without_tenant(reason="a person choosing the company to work in")
    @auth.authenticated
    class MyTenants(TenantUseCases): ...

Each reads and writes the ports `Tenancy` was given — the catalog and the memberships, in
memory, on a database or in a system of the project's own.
"""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.memberships import Memberships
from sincpro_framework.plugins.tenancy.services import lifecycle
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature

if TYPE_CHECKING:
    from sincpro_framework.plugins.tenancy.entrypoint.tenancy import Tenancy


class GetTenantContext(DataTransferObject):
    """The caller's tenant context."""


class ResponseTenant(DataTransferObject):
    """One tenant of the catalog."""

    id: str
    name: str = ""
    status: TenantStatus = TenantStatus.ACTIVE
    parent: str | None = None

    @staticmethod
    def of(tenant: Tenant) -> "ResponseTenant":
        """What a tenant of the catalog answers."""
        return ResponseTenant(
            id=tenant.id, name=tenant.name, status=tenant.status, parent=tenant.parent
        )


class ResponseTenantContext(DataTransferObject):
    """Where the caller works: the tenant a write goes to, what a read sees, what it may select
    — `allowed` empty when nothing says (no memberships, or nobody known)."""

    active: str | None = None
    selected: list[str] = []
    allowed: list[str] = []
    tenant: ResponseTenant | None = None
    """The active tenant as the catalog knows it."""


class SwitchTenant(DataTransferObject):
    """The caller's session moved to `tenant`, from its next call on."""

    tenant: str


class ResponseTenantSwitched(DataTransferObject):
    """The caller's session, moved."""

    tenant: str
    """The tenant the session works in from the next call on."""
    previous: str | None = None
    """The one it worked in until now, and the call in play still does."""


class ListTenants(DataTransferObject):
    """The tenants of the catalog in one status."""

    status: TenantStatus = TenantStatus.ACTIVE


class ResponseTenants(DataTransferObject):
    """Each tenant found."""

    tenants: list[ResponseTenant] = []


class PutTenant(DataTransferObject):
    """A tenant added, or changed in what this names — what is left out, or null, stays as the
    tenant has it, whatever a wire sends for it: a suspension names its status alone. An empty
    value clears — `name=""`, `placement={}`, `settings={}` — and `parent=""` takes a branch
    out from under its company. The catalog writes the whole record: of two puts on one tenant
    at once, the last written wins."""

    id: str
    name: str | None = None
    status: TenantStatus | None = None
    parent: str | None = None
    placement: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None


class ListTenantMembers(DataTransferObject):
    """Who belongs to `tenant`."""

    tenant: str


class ResponseTenantMembers(DataTransferObject):
    """The subjects of a tenant."""

    tenant: str
    members: dict[str, str | None] = {}
    """Each subject, with its role."""


class JoinTenant(DataTransferObject):
    """`subject` made a member of `tenant` with `role`; one that already is gets the new role."""

    subject: str
    tenant: str
    role: str | None = None


class LeaveTenant(DataTransferObject):
    """`subject` no longer a member of `tenant`, and signed out of its sessions there."""

    subject: str
    tenant: str


class ResponseMembership(DataTransferObject):
    """A subject in a tenant, its role, and whether it is still a member."""

    subject: str
    tenant: str
    role: str | None = None
    member: bool = True


class OpenSupportAccess(DataTransferObject):
    """The caller let into `tenant` for `reason`, for `minutes`."""

    tenant: str
    reason: str
    minutes: int = 30


class CloseSupportAccess(DataTransferObject):
    """The caller's support access to `tenant` closed now."""

    tenant: str


class ResponseSupportAccess(DataTransferObject):
    """An access for support: why, until when, and whether it is open."""

    tenant: str
    reason: str = ""
    until: datetime | None = None
    open: bool = True


class TenantUseCases(Feature):
    """The Feature that answers every built-in use case of tenancy, each overridable alone."""

    tenancy: "Tenancy"
    """Injected by `tenancy.on(billing)`."""

    def _catalog(self) -> TenantCatalog:
        """The catalog of the bus's `Tenancy`."""
        catalog = self.tenancy.catalog
        if catalog is None:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} reads the tenant catalog and Tenancy has none — "
                "Tenancy(catalog=...)"
            )
        return catalog

    def _memberships(self) -> Memberships:
        """The memberships of the bus's `Tenancy`."""
        memberships = self.tenancy.memberships
        if memberships is None:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} reads the memberships and Tenancy has none — "
                "Tenancy(memberships=...)"
            )
        return memberships

    def get_tenant_context(self, dto: GetTenantContext) -> ResponseTenantContext:
        tenancy = self.tenancy
        tenant = tenancy.tenant()
        return ResponseTenantContext(
            active=tenancy.active,
            selected=list(tenancy.selected),
            allowed=sorted(tenancy.allowed or ()),
            tenant=None if tenant is None else ResponseTenant.of(tenant),
        )

    def switch_tenant(self, dto: SwitchTenant) -> ResponseTenantSwitched:
        previous = self.tenancy.switch_session(dto.tenant)
        return ResponseTenantSwitched(tenant=dto.tenant, previous=previous)

    def list_tenants(self, dto: ListTenants) -> ResponseTenants:
        catalog = self._catalog()
        found = (catalog.get(one) for one in catalog.ids(dto.status))
        return ResponseTenants(tenants=[ResponseTenant.of(one) for one in found if one])

    def put_tenant(self, dto: PutTenant) -> ResponseTenant:
        catalog = self._catalog()
        held = catalog.get(dto.id) or Tenant(dto.id)
        own = set(PutTenant.model_fields) - {"id"}
        named = {
            key: value
            for key, value in dto.model_dump(include=own).items()
            if value is not None
        }
        if named.get("parent") == "":
            named["parent"] = None
        tenant = replace(held, **named)
        lifecycle.put(catalog, tenant, self.tenancy.publisher)
        return ResponseTenant.of(tenant)

    def list_tenant_members(self, dto: ListTenantMembers) -> ResponseTenantMembers:
        return ResponseTenantMembers(
            tenant=dto.tenant, members=self._memberships().members_of(dto.tenant)
        )

    def join_tenant(self, dto: JoinTenant) -> ResponseMembership:
        self._memberships().join(dto.subject, dto.tenant, dto.role)
        return ResponseMembership(subject=dto.subject, tenant=dto.tenant, role=dto.role)

    def leave_tenant(self, dto: LeaveTenant) -> ResponseMembership:
        self.tenancy.leave(dto.subject, dto.tenant)
        return ResponseMembership(subject=dto.subject, tenant=dto.tenant, member=False)

    def open_support_access(self, dto: OpenSupportAccess) -> ResponseSupportAccess:
        opened = self.tenancy.open_support_access(
            dto.tenant, dto.reason, timedelta(minutes=dto.minutes)
        )
        return ResponseSupportAccess(
            tenant=opened.tenant, reason=opened.reason, until=opened.until
        )

    def close_support_access(self, dto: CloseSupportAccess) -> ResponseSupportAccess:
        self.tenancy.close_support_access(dto.tenant)
        return ResponseSupportAccess(tenant=dto.tenant, open=False)

    def execute(self, dto: Any) -> Any:
        """Routes the DTO to the use case its base names."""
        match dto:
            case GetTenantContext():
                return self.get_tenant_context(dto)
            case SwitchTenant():
                return self.switch_tenant(dto)
            case ListTenants():
                return self.list_tenants(dto)
            case PutTenant():
                return self.put_tenant(dto)
            case ListTenantMembers():
                return self.list_tenant_members(dto)
            case JoinTenant():
                return self.join_tenant(dto)
            case LeaveTenant():
                return self.leave_tenant(dto)
            case OpenSupportAccess():
                return self.open_support_access(dto)
            case CloseSupportAccess():
                return self.close_support_access(dto)
            case _:
                raise exceptions.ProgrammingError(
                    f"{type(self).__name__} answers the use cases of tenancy, not {type(dto).__name__}"
                )
