"""What the REST wire raises."""

from sincpro_framework.exceptions import ClientError, FailureKind
from sincpro_framework.plugins.auth import AuthError


class InvalidRequest(ClientError):
    """A request the wire cannot read into a payload — answered 400."""
