"""The errors the contracts of the testing kit expect."""

from sincpro_framework.exceptions import (
    ClientError,
    DependencyNotRegistered,
    SincproFrameworkNotBuilt,
)
from sincpro_framework.plugins.auth import PermissionDenied, Unauthenticated
