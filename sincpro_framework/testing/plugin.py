"""The pytest plugin, by the name a project enables it with:

    pytest_plugins = ("sincpro_framework.testing.plugin",)

It is `entrypoint/plugin.py`.
"""

from sincpro_framework.testing.entrypoint.plugin import (
    TestRun,
    _prepared_test_environment,
    pytest_configure,
    system,
    testing,
)

__all__ = ["TestRun", "_prepared_test_environment", "pytest_configure", "system", "testing"]
