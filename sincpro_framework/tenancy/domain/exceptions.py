"""What tenancy refuses — two causes, each answered by every wire with its own code — and the
errors of other contexts tenancy raises: the catalog every file of the package reads them from.
"""

from sincpro_framework.ddd.exceptions import AggregateNotFound, InvalidValue
from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError


class TenantRequired(ClientError):
    """The execution names no tenant and what it does needs one.

    Context: reading every tenant because none was named is the leak tenancy prevents; reading
    across them is asked by name (`without_tenant`)."""


class TenantNotAllowed(ClientError):
    """The caller names a tenant its memberships do not reach, or one that is not active."""

    failure_kind = FailureKind.PERMISSION_DENIED
