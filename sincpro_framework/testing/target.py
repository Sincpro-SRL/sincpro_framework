"""`declared_test_target`: where the tests run, as the environment declares it — what every
piece that resets, seeds or reads a system's infrastructure asks first.

    SINCPRO_TEST_TARGET=qa         ->  TestTarget.QA
    (not set)                      ->  ProgrammingError: declare one of local, ci, qa, staging
    SINCPRO_TEST_TARGET=production ->  ProgrammingError: production is never a test target
    SINCPRO_TEST_TOKEN=…           ->  what a caller of the testing routes presents; required on
                                       qa and staging

Context: the testing routes empty databases and the `TestSystem` empties stores. A process that
was not told it is a test target does neither, and no value of the variable names production. The
variable says what the process was told, not what it is: a deployment that copies a whole QA
manifest copies it too, so the app production runs is the one that never mounts the routes.
"""

import os
from collections.abc import Mapping

from sincpro_framework.testing import exceptions
from sincpro_framework.testing.domain import TestTarget

TEST_TARGET_VARIABLE = "SINCPRO_TEST_TARGET"
TEST_TOKEN_VARIABLE = "SINCPRO_TEST_TOKEN"
TEST_TOKEN_HEADER = "x-sincpro-test-token"
"""The header a caller of the testing routes presents the token in — its own, so it never meets
the `authorization` the service itself reads."""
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
            f"{targets} — on the process that runs them and on every server that mounts the "
            "testing routes"
        )
    try:
        return TestTarget(declared)
    except ValueError:
        raise exceptions.ProgrammingError(
            f"{TEST_TARGET_VARIABLE}={declared} is not a test target: one of {targets}. "
            "Production is never one — nothing here resets, seeds or reads it"
        ) from None


def declared_test_token(environment: Mapping[str, str] = os.environ) -> str:
    """The token `environment` declares in `SINCPRO_TEST_TOKEN` for its testing routes — empty
    when it declares none, which is refused on `qa` and `staging`: whoever reached the server
    could empty its databases."""
    target = declared_test_target(environment)
    token = environment.get(TEST_TOKEN_VARIABLE, "").strip()
    if not token and target in TARGETS_OTHERS_REACH:
        raise exceptions.ProgrammingError(
            f"{TEST_TOKEN_VARIABLE} is not set: on {target.value} the testing routes are open to "
            "whoever reaches the server, and they empty its databases. Set it on the server, and "
            f"send it in the {TEST_TOKEN_HEADER} header — RemoteTestEnvironment(url, token=…)"
        )
    return token
