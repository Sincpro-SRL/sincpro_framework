"""`declared_test_target`: where the tests run, as the environment declares it — what every
piece that resets, seeds or reads a system's infrastructure asks first.

    SINCPRO_TEST_TARGET=qa         ->  EnvironmentTarget.QUALITY_ASSURANCE
    (not set)                      ->  ProgrammingError: declare one of local, ci, qa, staging
    SINCPRO_TEST_TARGET=production ->  ProgrammingError: production is never a test target
    SINCPRO_TEST_TOKEN=…           ->  what a caller of the test environment presents; required on
                                       qa and staging

Context: a test environment empties databases, stores and files. A process that was not told it
is a test target empties nothing, and no value of the variable names production. The
variable says what the process was told, not what it is: a deployment that copies a whole QA
manifest copies it too, so what production runs is what never starts one.
"""

import os
from collections.abc import Mapping

from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.configuration import EnvironmentTarget

TEST_TARGET_VARIABLE = "SINCPRO_TEST_TARGET"
TEST_TOKEN_VARIABLE = "SINCPRO_TEST_TOKEN"
TEST_TOKEN_HEADER = "x-sincpro-test-token"
"""The header a caller of the test environment presents the token in."""
CONTRACT_PATH = "/client-contract.json"
"""Where the test environment serves the contract its clients are generated from."""
APPLICATION_PORT_VARIABLE = "SINCPRO_TEST_APPLICATION_PORT"
"""The port a process started by a test run serves its application on."""
TEST_ENVIRONMENT_PORT_VARIABLE = "SINCPRO_TEST_PROXY_PORT"
"""The port it serves its test environment on."""
DEFAULT_TEST_ENVIRONMENT_PORT = 9900
KEPT_BETWEEN_TESTS = "sincpro:test_environment"
"""The keys no emptying deletes: what is kept of the test that is running, which may share its store
with the application."""
TARGETS_OTHERS_REACH = frozenset(
    {EnvironmentTarget.QUALITY_ASSURANCE, EnvironmentTarget.STAGING}
)
"""Where people and machines beside the one running the tests reach the server."""


def declared_test_target(environment: Mapping[str, str] = os.environ) -> EnvironmentTarget:
    """The `EnvironmentTarget` `environment` declares in `SINCPRO_TEST_TARGET`; refused when it
    declares none, or one that is not a test target."""
    declared = environment.get(TEST_TARGET_VARIABLE, "").strip().lower()
    targets = ", ".join(target.value for target in EnvironmentTarget)
    if not declared:
        raise exceptions.ProgrammingError(
            f"{TEST_TARGET_VARIABLE} is not set: declare where the tests run — one of "
            f"{targets} — on the process that runs them and on every service that starts a "
            "test environment"
        )
    try:
        return EnvironmentTarget(declared)
    except ValueError:
        raise exceptions.ProgrammingError(
            f"{TEST_TARGET_VARIABLE}={declared} is not a test target: one of {targets}. "
            "Production is never one — nothing here resets, seeds or reads it"
        ) from None


def declared_test_token(environment: Mapping[str, str] = os.environ) -> str:
    """The token `environment` declares in `SINCPRO_TEST_TOKEN` for its test environment — empty
    when it declares none, which is refused on `qa` and `staging`: whoever reached the server
    could empty its databases."""
    target = declared_test_target(environment)
    token = environment.get(TEST_TOKEN_VARIABLE, "").strip()
    if not token and target in TARGETS_OTHERS_REACH:
        raise exceptions.ProgrammingError(
            f"{TEST_TOKEN_VARIABLE} is not set: on {target.value} the test environment is open to "
            "whoever reaches the service, and it empties its databases. Set it on the service, and "
            f"send it in the {TEST_TOKEN_HEADER} header — RemoteTestEnvironment(url, token=…)"
        )
    return token


def declared_port(variable: str, otherwise: int) -> int:
    """The port `variable` declares, or `otherwise`."""
    return int(os.environ.get(variable) or otherwise)


def listening_host(target: EnvironmentTarget) -> str:
    """The interface it listens on when none is named: this machine alone where a developer
    or a pipeline runs the tests, every one where others do."""
    return "0.0.0.0" if target in TARGETS_OTHERS_REACH else "127.0.0.1"
