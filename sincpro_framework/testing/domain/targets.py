"""Where the tests run: never production."""

from enum import StrEnum


class TestTarget(StrEnum):
    """Where tests run — `SINCPRO_TEST_TARGET`, required by every testing route and every
    `TestSystem`. Production is not one of them, so no value names it: a server that is not
    told one of these never mounts the routes that reset its databases."""

    __test__ = False

    LOCAL = "local"
    """A developer's machine."""
    CI = "ci"
    """A pipeline's run."""
    QA = "qa"
    """An environment kept for testing."""
    STAGING = "staging"
    """The last stop before production, with data nobody depends on."""
