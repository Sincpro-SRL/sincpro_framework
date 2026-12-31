"""What tests in another process may ask of a test environment, published as operations: each dataset,
each method of each dependency, and what the environment itself does.

    publish(published, operations)   every operation on the published bounded context, typed
    catalog(operations)              what a client generator needs beside the operations: the
                                     datasets, the dependencies with their errors, the use cases
"""

import inspect
from collections.abc import Callable
from typing import Any

from sincpro_framework.common.naming import snake
from sincpro_framework.test_environment.adapters.introspection import (
    DependencyDescription,
    first_paragraph,
)
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.datasets import Dataset
from sincpro_framework.test_environment.domain.operations import TestEnvironmentOperations
from sincpro_framework.test_environment.services.environment_operations import (
    EnvironmentOperations,
)
from sincpro_framework.test_environment.services.published_bounded_context import (
    PublishedBoundedContext,
)

DATASETS = "datasets"
DEPENDENCIES = "dependencies"
ENVIRONMENT = "environment"


def _result_of(dataset: "type[Dataset[Any]]") -> Any:
    """What a dataset says it creates: `Dataset[PendingPaymentData]`; refused when it does not."""
    for one in dataset.__mro__:
        arguments = getattr(one, "__pydantic_generic_metadata__", {}).get("args", ())
        if arguments:
            return arguments[0]
    raise exceptions.InvalidConfiguration(
        f"{dataset.__name__} does not say what it creates: class {dataset.__name__}"
        "(Dataset[WhatItCreates])"
    )


def _creating(
    operations: EnvironmentOperations, dataset: "type[Dataset[Any]]"
) -> Callable[..., Any]:
    return lambda **given: operations.create_data(dataset(**given))


def _synchronous(function: Callable[..., Any]) -> Callable[..., Any]:
    """An `async` method run to its end, on a loop of its own."""
    import asyncio

    return lambda **given: asyncio.run(function(**given))


def _member(dependency: DependencyDescription) -> str:
    """What the methods of a dependency are published under: `payments_payment_gateway`."""
    return dependency.name.replace(".", "_")


def publish(published: PublishedBoundedContext, operations: EnvironmentOperations) -> None:
    """Publish everything a test may ask.

    1. What the environment does: each operation of `TestEnvironmentOperations`.
    2. Each dataset.
    Final: each method of each dependency; refused, naming every one, when a method of the project
    does not say its types — a client that guesses them is worse than none.
    """
    untyped = operations.introspection.untyped_methods()
    if untyped:
        raise exceptions.InvalidConfiguration(
            "no client can be generated: say the types of\n  " + "\n  ".join(untyped)
        )
    for name, _ in inspect.getmembers(TestEnvironmentOperations, inspect.isfunction):
        if not name.startswith("_"):
            published.publish_function(
                ENVIRONMENT, getattr(operations, name), getattr(operations, name)
            )
    for dataset in operations.configuration.datasets:
        fields = {name: (one.annotation, one) for name, one in dataset.model_fields.items()}
        published.publish(
            DATASETS,
            snake(dataset.__name__),
            _creating(operations, dataset),
            fields,
            _result_of(dataset),
            inspect.getdoc(dataset) or "",
        )
    for dependency in operations.introspection.dependencies.values():
        for name, method in dependency.methods.items():
            if method.not_transferable:
                continue
            taken = {
                one.name: (one.annotation, ... if one.default is one.empty else one.default)
                for one in method.parameters.values()
            }
            published.publish(
                DEPENDENCIES,
                f"{_member(dependency)}_{name}",
                _synchronous(method.function) if method.is_asynchronous else method.function,
                taken,
                method.response,
                first_paragraph(method.function),
            )


def catalog(operations: EnvironmentOperations) -> dict[str, Any]:
    """What a client is written from beside the operations themselves."""
    introspection = operations.introspection
    return {
        "datasets": [
            {"name": one.__name__, "member": snake(one.__name__)}
            for one in operations.configuration.datasets
        ],
        "dependencies": [
            {
                "member": _member(one),
                "bounded_context": one.bounded_context,
                "registered_name": one.registered_name,
                "errors": sorted(one.errors),
                "methods": [
                    {
                        "name": name,
                        "member": f"{_member(one)}_{name}",
                        "not_transferable": method.not_transferable,
                        "description": first_paragraph(method.function),
                    }
                    for name, method in one.methods.items()
                ],
            }
            for one in introspection.dependencies.values()
            if one.methods
        ],
        "dependencies_by_context": {
            bounded_context: {
                name: _member(one) for name, one in found.items() if one.methods
            }
            for bounded_context, found in introspection.by_bounded_context.items()
        },
        "additional_dependencies": {
            name: _member(one)
            for name, one in introspection.additional.items()
            if one.methods
        },
        "use_cases": {
            bounded_context.name: sorted(
                name.rpartition(".")[2] for name in bounded_context.dto_registry
            )
            for bounded_context in operations.configuration.bounded_contexts
        },
    }
