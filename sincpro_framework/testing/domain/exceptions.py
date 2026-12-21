"""What the testing components refuse: an environment declared in a way that cannot work, a piece of
a service its tests were not given, a run that is not alone, a step that never came."""

from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError

__all__ = [
    "EnvironmentHeld",
    "NotExposed",
    "OperationRaised",
    "ProgrammingError",
    "StepNotReached",
]


class NotExposed(ProgrammingError):
    """A bounded context, a dependency or a method the service's `TestExposure`s do not name."""


class EnvironmentHeld(ClientError):
    """Another run holds the test environment."""

    failure_kind = FailureKind.CONFLICT


class StepNotReached(ClientError, TimeoutError):
    """The use case a test waited for did not end in time."""

    failure_kind = FailureKind.NOT_FOUND


class OperationRaised(ClientError):
    """An operation of the testing proxy raised: the error's type and message, told to the test —
    the one caller there is, who needs them to know what to fix."""

    failure_kind = FailureKind.DOMAIN
