"""What the test environment refuses, each with what to do about it."""

from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError


class TestEnvironmentRefusal(ClientError):
    """What the environment will not do. Its class travels as the reason, so a test in another
    process or language is refused with the same error."""

    __test__ = False
    failure_kind = FailureKind.CONFLICT


class InvalidConfiguration(TestEnvironmentRefusal, ProgrammingError):
    """The configuration of the environment contradicts itself."""


class OperationRaised(ClientError):
    """What a test asked the application to do raised: the error's type and message, told to the test —
    the one caller there is, who needs them to know what to fix."""

    failure_kind = FailureKind.DOMAIN


class ExistingDataIsPreserved(TestEnvironmentRefusal):
    """Emptying was asked of an environment whose data policy preserves what it holds."""


class TestRunNotOpen(TestEnvironmentRefusal):
    """Something was asked of a test run that never began, ended or expired."""

    __test__ = False


class EnvironmentInUse(TestEnvironmentRefusal):
    """Another test run is open on an environment that is emptied before each one."""


class InvalidMonkeyPatch(TestEnvironmentRefusal):
    """The patch cannot be applied to that method: its text says why."""


class MonkeyPatchResponseMismatch(ProgrammingError):
    """What a patch answered is not what the method says it answers."""


class PauseExpired(TimeoutError):
    """A paused call was not resumed in time."""


class ExecutionNotFound(AssertionError):
    """The use case asked for did not run in this test run; the text lists those that did."""


class StoredDataChanged(AssertionError):
    """Something was stored, changed or removed where nothing had to; the text says where."""


class TestRunFailed(AssertionError):
    """The test passed its own checks and the environment found something else wrong."""

    __test__ = False
