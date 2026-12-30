"""The errors the gRPC wire raises and answers with a status of their own."""

from sincpro_framework.ddd.exceptions import DuplicateAggregate
from sincpro_framework.exceptions import FailureKind, ProgrammingError
from sincpro_framework.plugins.auth import AuthError, Unauthenticated
