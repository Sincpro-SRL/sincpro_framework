"""The settings of the active tenant, read typed — `Tenant.settings` as a DTO, a dataclass or a
TypedDict, its defaults where the tenant says nothing.

    read(resolution, InvoicingSettings, "invoicing").series   ->  "F-ACME"

Context: `TenantRequired` with no active tenant — a default is never taken for a tenant's own. The
reader of each shape is built once per process: building one for a dataclass or a TypedDict costs
a hundred times reading through it.
"""

from typing import Any, cast

from pydantic import TypeAdapter

from sincpro_framework.context import use_context
from sincpro_framework.plugins.tenancy.services.resolution import Resolution

_readers: dict[Any, TypeAdapter[Any]] = {}
"""The reader of each shape read so far."""


def read[S](resolution: Resolution, shape: type[S], section: str | None = None) -> S:
    """The active tenant's settings as `shape` — `section`, one part of them, when named."""
    context = use_context()
    tenants = resolution.require(context, "the tenant's settings")
    tenant = resolution.record_of(context, cast(str, tenants.active))
    values: Any = dict(tenant.settings) if tenant is not None else {}
    if section is not None:
        values = values.get(section) or {}
    reader = _readers.get(shape) or _readers.setdefault(shape, TypeAdapter(shape))
    return reader.validate_python(values)
