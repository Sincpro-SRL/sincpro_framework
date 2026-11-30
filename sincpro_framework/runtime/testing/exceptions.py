"""The errors the contracts of the testing kit expect."""

from sincpro_framework.auth import PermissionDenied, Unauthenticated
from sincpro_framework.exceptions import (
    ClientError,
    DependencyNotRegistered,
    SincproFrameworkNotBuilt,
)
