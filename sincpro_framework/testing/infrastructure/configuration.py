"""`declared_test_target`: where the tests run, as the environment declares it — what every
piece that resets, seeds or reads a system's infrastructure asks first.

    SINCPRO_TEST_TARGET=qa         ->  TestTarget.QA
    (not set)                      ->  ProgrammingError: declare one of local, ci, qa, staging
    SINCPRO_TEST_TARGET=production ->  ProgrammingError: production is never a test target
    SINCPRO_TEST_TOKEN=…           ->  what a caller of the testing proxy presents; required on
                                       qa and staging

Context: the testing proxy empties databases and the `TestSystem` empties stores. A process that
was not told it is a test target does neither, and no value of the variable names production. The
variable says what the process was told, not what it is: a deployment that copies a whole QA
manifest copies it too, so what production runs is what never starts a proxy.
"""

import os
from collections.abc import Mapping

from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.targets import TestTarget

TEST_TARGET_VARIABLE = "SINCPRO_TEST_TARGET"
TEST_TOKEN_VARIABLE = "SINCPRO_TEST_TOKEN"
TEST_RUN_VARIABLE = "SINCPRO_TEST_RUN"
"""The run a test process is part of: several of them — one in Python, one in TypeScript — that
declare the same share what the run holds."""
TEST_TOKEN_HEADER = "x-sincpro-test-token"
"""The header a caller of the testing proxy presents the token in."""
TEST_RUN_HEADER = "x-sincpro-test-run"
"""The header a caller says its run in."""
INSTANCE_HEADER = "x-sincpro-test-instance"
"""The header the proxy says which process answered in."""
CONTRACT_PATH = "/client-contract.json"
"""Where the proxy serves the contract its clients are generated from."""
APPLICATION_PORT_VARIABLE = "SINCPRO_TEST_APPLICATION_PORT"
"""The port a process started by a test run serves its application on."""
PROXY_PORT_VARIABLE = "SINCPRO_TEST_PROXY_PORT"
"""The port it serves its testing proxy on."""
DEFAULT_PROXY_PORT = 9900
TARGETS_OTHERS_REACH = frozenset({TestTarget.QA, TestTarget.STAGING})
"""Where people and machines beside the one running the tests reach the server."""


def declared_test_target(environment: Mapping[str, str] = os.environ) -> TestTarget:
    """The `TestTarget` `environment` declares in `SINCPRO_TEST_TARGET`; refused when it
    declares none, or one that is not a test target."""
    declared = environment.get(TEST_TARGET_VARIABLE, "").strip().lower()
    targets = ", ".join(target.value for target in TestTarget)
    if not declared:
        raise exceptions.ProgrammingError(
            f"{TEST_TARGET_VARIABLE} is not set: declare where the tests run — one of "
            f"{targets} — on the process that runs them and on every service that starts a "
            "testing proxy"
        )
    try:
        return TestTarget(declared)
    except ValueError:
        raise exceptions.ProgrammingError(
            f"{TEST_TARGET_VARIABLE}={declared} is not a test target: one of {targets}. "
            "Production is never one — nothing here resets, seeds or reads it"
        ) from None


def declared_test_token(environment: Mapping[str, str] = os.environ) -> str:
    """The token `environment` declares in `SINCPRO_TEST_TOKEN` for its testing proxy — empty
    when it declares none, which is refused on `qa` and `staging`: whoever reached the server
    could empty its databases."""
    target = declared_test_target(environment)
    token = environment.get(TEST_TOKEN_VARIABLE, "").strip()
    if not token and target in TARGETS_OTHERS_REACH:
        raise exceptions.ProgrammingError(
            f"{TEST_TOKEN_VARIABLE} is not set: on {target.value} the testing proxy is open to "
            "whoever reaches the service, and it empties its databases. Set it on the service, and "
            f"send it in the {TEST_TOKEN_HEADER} header — RemoteTestEnvironment(url, token=…)"
        )
    return token


def declared_test_run(environment: Mapping[str, str] = os.environ) -> str:
    """The run `environment` declares in `SINCPRO_TEST_RUN` — empty when it declares none."""
    return environment.get(TEST_RUN_VARIABLE, "").strip()


def declared_port(variable: str, otherwise: int) -> int:
    """The port `variable` declares, or `otherwise`."""
    return int(os.environ.get(variable) or otherwise)


def listening_host(target: TestTarget) -> str:
    """The interface a proxy listens on when none is named: this machine alone where a developer
    or a pipeline runs the tests, every one where others do."""
    return "0.0.0.0" if target in TARGETS_OTHERS_REACH else "127.0.0.1"
