"""A tenant written to the catalog and its change told — the use case behind the built-in
`PutTenant` and `self.tenancy.put_tenant(...)`: a provisioning listens for `TenantAdded`, or a
`TenantStatusChanged` to `PROVISIONING`; an archive for one to `OFFBOARDED`.

    put(catalog, Tenant("newco", status=TenantStatus.PROVISIONING), publisher)
        ->  None, and TenantAdded told
    put(catalog, replace(newco, status=TenantStatus.ACTIVE), publisher)
        ->  TenantStatus.PROVISIONING, and TenantStatusChanged told

Context: the catalog is written first, then the change is told, so a listener reads the catalog
as it now stands; a put that changes no status tells nothing of a status. The catalog's port
written by hand (`catalog.put`) tells nobody.
"""

from sincpro_framework.tenancy.domain.catalog import Tenant, TenantCatalog, TenantStatus
from sincpro_framework.tenancy.domain.events import (
    EventPublisher,
    TenantAdded,
    TenantStatusChanged,
)
from sincpro_framework.tenancy.services import publication


def put(
    catalog: TenantCatalog, tenant: Tenant, publisher: EventPublisher | None
) -> TenantStatus | None:
    """Writes `tenant` and tells what changed; answers the status it had — `None` when it was
    added."""
    held = catalog.get(tenant.id)
    catalog.put(tenant)
    if held is None:
        publication.publish(
            publisher,
            TenantAdded(
                entity_id=tenant.id,
                entity_display=tenant.name,
                status=tenant.status,
                parent=tenant.parent,
            ),
        )
        return None
    if held.status is not tenant.status:
        publication.publish(
            publisher,
            TenantStatusChanged(
                entity_id=tenant.id,
                entity_display=tenant.name,
                previous=held.status,
                status=tenant.status,
            ),
        )
    return held.status
