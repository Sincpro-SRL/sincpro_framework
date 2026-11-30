"""What tenancy says happened to a tenant — the facts a provisioning listens to and an audit is
made of, handed to the publisher `Tenancy(publisher=...)` was given. Nothing is published without
one.

    tenancy = Tenancy(catalog=..., publisher=Publisher(queue))
    tenancy.put_tenant(Tenant("newco", status=TenantStatus.PROVISIONING))
        ->  TenantAdded(entity_id="newco", status=TenantStatus.PROVISIONING)
    tenancy.put_tenant(replace(newco, status=TenantStatus.ACTIVE))
        ->  TenantStatusChanged(entity_id="newco", previous=PROVISIONING, status=ACTIVE)
    a support identity entering acme through cross_tenant
        ->  TenantEnteredAcross(entity_id="acme", tenants=["acme"], actor="user:support-1")

Context: every event names the tenant it is about in `entity_id` (`entity_type` `tenancy.tenant`)
— never in a `tenant_id` of its own, which a partitioned event base would read as the tenant
that owns the event. Names are versioned — `tenancy.tenant.v1.<fact>` — because other services
depend on them. A listener is idempotent: two puts at once may tell one change twice.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

from sincpro_framework.ddd.events import DeliverableEventMixin, DomainEvent
from sincpro_framework.tenancy.domain.catalog import TenantStatus

TENANT = "tenancy.tenant"
"""The `entity_type` of a fact about a tenant — `entity_id` its id."""


class EventPublisher(Protocol):
    """Where tenancy hands what happened — the framework's `Publisher`, or anything that
    publishes."""

    def publish(self, event: Any, /) -> Any:
        """Hand `event` on — positional, as `Publisher.publish` takes it."""
        ...


@dataclass(kw_only=True)
class TenancyEvent(DomainEvent):
    """Every fact tenancy publishes."""

    entity_type: str = TENANT


@dataclass(kw_only=True)
class TenantAdded(DeliverableEventMixin, TenancyEvent):
    """A tenant the catalog did not hold was written — in the status it starts in."""

    name = "tenancy.tenant.v1.added"
    label: dict[str, str] = field(
        default_factory=lambda: {"default": "Tenant added", "es": "Se agregó un tenant"}
    )
    status: TenantStatus
    parent: str | None = None


@dataclass(kw_only=True)
class TenantStatusChanged(DeliverableEventMixin, TenancyEvent):
    """A tenant moved in its lifecycle — set up, suspended, reactivated, taken down."""

    name = "tenancy.tenant.v1.status_changed"
    label: dict[str, str] = field(
        default_factory=lambda: {
            "default": "Tenant status changed",
            "es": "Cambió el estado del tenant",
        }
    )
    previous: TenantStatus
    status: TenantStatus


@dataclass(kw_only=True)
class TenantEnteredAcross(DeliverableEventMixin, TenancyEvent):
    """A caller worked in tenants it is no member of, let in by `cross_tenant` — support, a
    platform: who (`actor`) and where."""

    name = "tenancy.tenant.v1.entered_across"
    label: dict[str, str] = field(
        default_factory=lambda: {
            "default": "Tenant entered across tenants",
            "es": "Se entró a un tenant ajeno",
        }
    )
    tenants: list[str] = field(default_factory=list)
