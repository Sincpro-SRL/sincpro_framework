"""`declared_test_target`: where the tests run, as the environment declares it — what every
piece that resets, seeds or reads a system's infrastructure asks first.

    SINCPRO_TEST_TARGET=qa         ->  TestTarget.QA
    (not set)                      ->  ProgrammingError: declare one of local, ci, qa, staging
    SINCPRO_TEST_TARGET=production ->  ProgrammingError: production is never a test target

Context: the testing routes empty databases and the `TestSystem` empties stores. A process that
was not told it is a test target does neither, so a production deployment that copies a QA
manifest by mistake still refuses: the variable is declared on purpose, per environment, and no
value of it names production.
"""

import os
from collections.abc import Mapping

from sincpro_framework.testing import exceptions
from sincpro_framework.testing.domain import TestTarget

TEST_TARGET_VARIABLE = "SINCPRO_TEST_TARGET"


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
