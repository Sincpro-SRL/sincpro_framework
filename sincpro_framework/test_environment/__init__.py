"""`sincpro_framework.test_environment`: the application under test, driven by Plan, Do, Check, Act.

    TestEnvironment            the application in this process
    TestEnvironmentServer      the same, for tests written in another process or language
    RemoteTestEnvironment      what a generated Python client stands on
    TestEnvironmentConfiguration, EnvironmentTarget, DataPolicy     declared once
    Dataset                    the data a test starts from
    MonkeyPatch and behaviors  what a dependency does instead of its own
    TestSystem, ServiceProcess several services started, or reached, by one test
    TestDatabase, Isolation    how a database is given back after each test
    BrokerListener             the messages a broker carried during a test

Context: nothing the framework runs in production imports this package, so production has none of it:
no wrapper, no recording, no memory taken.
"""

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sincpro_framework.test_environment.adapters.broker_listener import (
        BrokerListener,
    )
    from sincpro_framework.test_environment.adapters.database import (
        TestDatabase,
    )
    from sincpro_framework.test_environment.adapters.service_process import (
        ServiceProcess,
    )
    from sincpro_framework.test_environment.domain.configuration import (
        BusinessRule,
        DataPolicy,
        EnvironmentTarget,
        TestEnvironmentConfiguration,
    )
    from sincpro_framework.test_environment.domain.databases import (
        Isolation,
    )
    from sincpro_framework.test_environment.domain.datasets import (
        Dataset,
    )
    from sincpro_framework.test_environment.domain.exceptions import (
        EnvironmentInUse,
        ExecutionNotFound,
        ExistingDataIsPreserved,
        InvalidConfiguration,
        InvalidMonkeyPatch,
        MonkeyPatchResponseMismatch,
        PauseExpired,
        StoredDataChanged,
        TestRunFailed,
        TestRunNotOpen,
    )
    from sincpro_framework.test_environment.domain.executions import (
        DependencyCall,
        Execution,
        ExecutionContext,
        ExecutionError,
        ExecutionStatus,
        LogEntry,
        SqlStatement,
    )
    from sincpro_framework.test_environment.domain.messages import (
        HeardMessage,
    )
    from sincpro_framework.test_environment.domain.monkey_patches import (
        CallOriginal,
        DelayResponse,
        ErrorKind,
        LogCall,
        LogLevel,
        MonkeyPatch,
        Outage,
        PauseCall,
        PythonExpression,
        PythonFunction,
        RaiseError,
        ReturnResponse,
        SequentialBehaviors,
    )
    from sincpro_framework.test_environment.domain.reports import (
        AppliedMonkeyPatch,
        BusinessRuleViolation,
        ReadinessReport,
        TestReport,
        TestRun,
    )
    from sincpro_framework.test_environment.entrypoint.environment import (
        TestDataManager,
        TestEnvironment,
    )
    from sincpro_framework.test_environment.entrypoint.proxy import (
        TestProxy,
    )
    from sincpro_framework.test_environment.entrypoint.remote import (
        RemoteTestEnvironment,
    )
    from sincpro_framework.test_environment.entrypoint.server import (
        TestEnvironmentServer,
    )
    from sincpro_framework.test_environment.entrypoint.system import (
        TestSystem,
    )

_LAZY = {
    "AppliedMonkeyPatch": "domain.reports",
    "BrokerListener": "adapters.broker_listener",
    "BusinessRule": "domain.configuration",
    "BusinessRuleViolation": "domain.reports",
    "CallOriginal": "domain.monkey_patches",
    "DataPolicy": "domain.configuration",
    "Dataset": "domain.datasets",
    "DelayResponse": "domain.monkey_patches",
    "DependencyCall": "domain.executions",
    "EnvironmentInUse": "domain.exceptions",
    "EnvironmentTarget": "domain.configuration",
    "ErrorKind": "domain.monkey_patches",
    "Execution": "domain.executions",
    "ExecutionContext": "domain.executions",
    "ExecutionError": "domain.executions",
    "ExecutionNotFound": "domain.exceptions",
    "ExecutionStatus": "domain.executions",
    "ExistingDataIsPreserved": "domain.exceptions",
    "HeardMessage": "domain.messages",
    "InvalidConfiguration": "domain.exceptions",
    "InvalidMonkeyPatch": "domain.exceptions",
    "Isolation": "domain.databases",
    "LogCall": "domain.monkey_patches",
    "LogEntry": "domain.executions",
    "LogLevel": "domain.monkey_patches",
    "MonkeyPatch": "domain.monkey_patches",
    "MonkeyPatchResponseMismatch": "domain.exceptions",
    "Outage": "domain.monkey_patches",
    "PauseCall": "domain.monkey_patches",
    "PauseExpired": "domain.exceptions",
    "PythonExpression": "domain.monkey_patches",
    "PythonFunction": "domain.monkey_patches",
    "RaiseError": "domain.monkey_patches",
    "ReadinessReport": "domain.reports",
    "RemoteTestEnvironment": "entrypoint.remote",
    "ReturnResponse": "domain.monkey_patches",
    "SequentialBehaviors": "domain.monkey_patches",
    "ServiceProcess": "adapters.service_process",
    "SqlStatement": "domain.executions",
    "StoredDataChanged": "domain.exceptions",
    "TestDataManager": "entrypoint.environment",
    "TestDatabase": "adapters.database",
    "TestEnvironment": "entrypoint.environment",
    "TestEnvironmentConfiguration": "domain.configuration",
    "TestEnvironmentServer": "entrypoint.server",
    "TestProxy": "entrypoint.proxy",
    "TestReport": "domain.reports",
    "TestRun": "domain.reports",
    "TestRunFailed": "domain.exceptions",
    "TestRunNotOpen": "domain.exceptions",
    "TestSystem": "entrypoint.system",
}
"""Every name, by the module of this package that holds it — loaded on first use: `unit` needs no database
nor web server installed, and this door is opened on the way to it."""

__all__ = [
    "AppliedMonkeyPatch",
    "BrokerListener",
    "BusinessRule",
    "BusinessRuleViolation",
    "CallOriginal",
    "DataPolicy",
    "Dataset",
    "DelayResponse",
    "DependencyCall",
    "EnvironmentInUse",
    "EnvironmentTarget",
    "ErrorKind",
    "Execution",
    "ExecutionContext",
    "ExecutionError",
    "ExecutionNotFound",
    "ExecutionStatus",
    "ExistingDataIsPreserved",
    "HeardMessage",
    "InvalidConfiguration",
    "InvalidMonkeyPatch",
    "Isolation",
    "LogCall",
    "LogEntry",
    "LogLevel",
    "MonkeyPatch",
    "MonkeyPatchResponseMismatch",
    "Outage",
    "PauseCall",
    "PauseExpired",
    "PythonExpression",
    "PythonFunction",
    "RaiseError",
    "ReadinessReport",
    "RemoteTestEnvironment",
    "ReturnResponse",
    "SequentialBehaviors",
    "ServiceProcess",
    "SqlStatement",
    "StoredDataChanged",
    "TestDataManager",
    "TestDatabase",
    "TestEnvironment",
    "TestEnvironmentConfiguration",
    "TestEnvironmentServer",
    "TestProxy",
    "TestReport",
    "TestRun",
    "TestRunFailed",
    "TestRunNotOpen",
    "TestSystem",
]


def __getattr__(name: str) -> Any:
    """A name of `__all__`, imported now — `ImportError` naming what is not installed."""
    if name in _LAZY:
        return getattr(importlib.import_module(f"{__name__}.{_LAZY[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
