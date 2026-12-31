"""What a project declares once: where its tests run, what happens to the data, and what of the
application they see.

    TestEnvironmentConfiguration(
        target=EnvironmentTarget.LOCAL,
        data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
        bounded_contexts=[payments, store],
        databases=[TestDatabase(database, migrations)],
        datasets=[PendingPaymentDataset],
        business_rules=[receipts_have_no_gaps],
    )
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.databases import IsolatedDatabase
from sincpro_framework.test_environment.domain.datasets import Dataset

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.data_layer.object_storage import ObjectStore
    from sincpro_framework.data_layer.store import KeyValueStore

type BusinessRule = Callable[[], Any]
"""A rule that always holds: answers what breaks it — empty when nothing does."""

SENSITIVE_FIELDS = frozenset(
    {"password", "secret", "token", "access_token", "refresh_token", "authorization", "clave"}
)
"""The fields whose value is never written in a recorded call, at any depth."""


class EnvironmentTarget(StrEnum):
    """Where the tests run. Production is not one, so nothing here ever starts there."""

    LOCAL = "local"
    CONTINUOUS_INTEGRATION = "ci"
    QUALITY_ASSURANCE = "qa"
    STAGING = "staging"


class DataPolicy(StrEnum):
    """What happens to the data the environment holds."""

    CLEAN_AFTER_EACH_TEST = "clean_after_each_test"
    """Every database, store and file is emptied around each test: one test run at a time."""
    PRESERVE_EXISTING_DATA = "preserve_existing_data"
    """Nothing is ever emptied nor migrated: each test run creates its own data and checks only
    that, beside whoever else uses the environment."""


TRUSTED_TARGETS = frozenset(
    {EnvironmentTarget.LOCAL, EnvironmentTarget.CONTINUOUS_INTEGRATION}
)
"""Where a client may send whole Python functions, when the configuration allows it."""


@dataclass
class TestEnvironmentConfiguration:
    """The declaration of a test environment."""

    __test__ = False

    target: EnvironmentTarget
    data_policy: DataPolicy
    bounded_contexts: "list[BoundedContext[Any]]"
    databases: list[IsolatedDatabase] = field(default_factory=list)
    object_storages: "list[ObjectStore]" = field(default_factory=list)
    datasets: "list[type[Dataset[Any]]]" = field(default_factory=list)
    business_rules: list[BusinessRule] = field(default_factory=list)
    dependency_errors: list[Callable[[], Exception]] = field(default_factory=list)
    """Errors a client may name beside those found in each dependency's module: functions that
    build one, for an error that takes more than a message."""
    additional_dependencies: dict[str, object] = field(default_factory=dict)
    """What no bounded context registers and a test needs all the same — a connection, a query of
    its own —, by name: read like any other dependency."""
    excluded_dependencies: frozenset[str] = frozenset()
    """The registered names left exactly as they are: neither recorded nor patched."""
    sensitive_fields: frozenset[str] = SENSITIVE_FIELDS
    storage: "KeyValueStore | None" = None
    """Where executions and patches are kept while a test run lasts. This process's memory unless
    given: give the Redis the replicas and workers share when there are several."""
    name: str = ""
    """What tells it apart from another application's on the same storage: its bounded contexts,
    unless given — a worker that has only some of them gives the name its service has."""
    test_run_duration: timedelta = timedelta(hours=1)
    """How long a test run nobody ended is kept: its patches stop applying then."""
    maximum_executions: int = 5000
    """How many executions a test run keeps; the ones after are counted in its problems."""
    allowed_hosts: frozenset[str] | None = None
    """The machines a test may reach beside this one, by name or address; going to any other is refused and
    fails the test: `frozenset()` keeps every test on this machine. `None` allows all of them."""
    allows_python_functions: bool = False
    """Whether a client outside the process may send whole Python functions. It is remote code
    execution, so only a trusted target accepts it."""

    def __post_init__(self) -> None:
        names = [bounded_context.name for bounded_context in self.bounded_contexts]
        if len(set(names)) != len(names):
            raise exceptions.InvalidConfiguration(
                f"a bounded context is declared twice: {names}"
            )
        if (
            self.target is EnvironmentTarget.STAGING
            and self.data_policy is not DataPolicy.PRESERVE_EXISTING_DATA
        ):
            raise exceptions.InvalidConfiguration(
                "staging keeps its data: declare DataPolicy.PRESERVE_EXISTING_DATA"
            )
        if self.allows_python_functions and self.target not in TRUSTED_TARGETS:
            raise exceptions.InvalidConfiguration(
                f"allows_python_functions executes the code a client sends: {self.target.value} "
                "never accepts it, only local and ci"
            )

    @property
    def storage_name(self) -> str:
        return self.name or "+".join(sorted(one.name for one in self.bounded_contexts))

    @property
    def cleans_data(self) -> bool:
        """Whether the environment is emptied around each test."""
        return self.data_policy is DataPolicy.CLEAN_AFTER_EACH_TEST
