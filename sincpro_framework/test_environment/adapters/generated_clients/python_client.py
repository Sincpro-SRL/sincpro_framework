"""`python_client`: the typed Python client of a test environment, from its contract.

    python_client(contract)   ->  the source of payments_test_environment.py

Its classes only name what one application has; what they do is `RemoteTestEnvironment`'s.
"""

from collections.abc import Mapping
from typing import Any

from sincpro_framework.common.naming import pascal, snake
from sincpro_framework.entrypoints.service_client.names import (
    Claimed,
    class_name,
    member_name,
)
from sincpro_framework.entrypoints.service_client.types import ContractTypes, docstring
from sincpro_framework.test_environment.adapters.generated_clients.dependency_types import (
    dependency_types,
)

HEADER = '''"""The test environment of {service}, generated from its contract ({version}) by
`python -m sincpro_framework.test_environment generate-client`: never edited, written again whole.
"""
# fmt: off
# ruff: noqa

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, NoReturn

from pydantic import ConfigDict, Field

from sincpro_framework import DataTransferObject
{imports}from sincpro_framework.test_environment.entrypoint.proxy import (
    ApplicationExecutions,
    BoundedContextExecutions,
)
from sincpro_framework.test_environment.entrypoint.remote import (
    RemoteCalls,
    RemoteDataset,
    RemoteDependency,
    RemoteTestEnvironment,
)

'''


def operations_by_place(contract: Mapping[str, Any]) -> dict[tuple[str, str], Any]:
    """Each operation by its group and its member."""
    return {(one["group"], one["member"]): one for one in contract["operations"].values()}


def _method(
    types: ContractTypes, dependency: str, method: Mapping[str, Any], operation: Any
) -> list[str]:
    """A method of a dependency; one that cannot be called from another process still names it, for
    a patch or a count."""
    about = docstring(method["description"], "        ")
    if method["not_transferable"]:
        why = (
            f"{dependency}.{method['name']} is not called from here: "
            + method["not_transferable"]
        )
        return [
            f"    def {method['name']}(self) -> NoReturn:",
            *docstring(f"{method['description']}\n\n{why}".strip(), "        "),
            f"        raise NotImplementedError({why!r})",
            "",
        ]
    name = class_name(f"{dependency}_{method['name']}_input")
    types.command(name, operation["input"])
    taken = types.parameters(name)
    types.forget(name)
    answer = types.written(operation["output"], class_name(f"{method['name']}_response"))
    parameters = [
        f"{field}: {annotation}" + (f" = {default}" if default else "")
        for field, annotation, default in taken
    ]
    wires = dict(
        zip(types.fields(name), operation["input"].get("properties", {}), strict=True)
    )
    given = ", ".join(f'"{wires[field]}": {field}' for field, _, _ in taken)
    schemas = operation["input"].get("properties", {})
    omitted = [
        f'"{wires[field]}", '
        for field, _, default in taken
        if default == "None" and schemas[wires[field]].get("default") is not None
    ]
    left_out = f", omitted_when_none=({''.join(omitted).strip()})" if omitted else ""
    return [
        f"    def {method['name']}({', '.join(['self', *parameters])}) -> {answer}:",
        *about,
        f'        return self._call("{method["name"]}", ' f"{{{given}}}, {answer}{left_out})",
        "",
    ]


def _dataset(types: ContractTypes, name: str, dataset: Any, operation: Any) -> list[str]:
    """A dataset with its fields, and what it creates."""
    answer = types.written(operation["output"], class_name(f"{name}_result"))
    types.command(
        name, {**operation["input"], "description": operation.get("description", "")}
    )
    written = types.forget(name)
    body = [one for one in written[1:] if one != "    pass"]
    return [
        f"class {name}(RemoteDataset[{answer}]):",
        *body,
        "",
        "",
        f'{name}.dataset_name = "{dataset["member"]}"',
        f"{name}.dataset_result = {answer}",
        "",
        "",
    ]


def python_client(contract: Mapping[str, Any]) -> str:
    """The module of a contract's client.

    1. Each dataset, a class that says what it creates.
    2. Each dependency, a class with its methods, and the errors a patch may raise of it.
    3. The use cases of each bounded context, by name.
    Final: the environment, which gathers them under the names a test reads.
    """
    types = ContractTypes(contract)
    operations = operations_by_place(contract)
    declared = contract["test_environment"]
    service = pascal(contract["service"])
    claimed = Claimed()
    for dataset in declared["datasets"]:
        types.reserve(dataset["name"])
    datasets = [
        line
        for one in declared["datasets"]
        for line in _dataset(types, one["name"], one, operations["datasets", one["member"]])
    ]
    dependencies: list[str] = []
    named = dependency_types(contract, operations)
    classes: dict[str, str] = {}
    built: dict[str, str] = {}
    for one in declared["dependencies"]:
        type_name = named[one["member"]]
        is_written = type_name in classes
        if not is_written:
            classes[type_name] = claimed.claim(f"{type_name}Dependency")
        name = classes[type_name]
        built[one["member"]] = (
            f'{name}(calls, "{one["bounded_context"]}", "{one["registered_name"]}", '
            f'"{one["member"]}")'
        )
        if is_written:
            continue
        errors = {member_name(error): error for error in one["errors"]}
        dependencies += [
            f"class {type_name}Error(StrEnum):",
            f'    """What a monkey patch raises of `{one["registered_name"]}`."""',
            "",
            *(f'    {member} = "{error}"' for member, error in errors.items()),
            "",
            "",
            f"class {name}(RemoteDependency):",
            f'    """What the application registers as `{one["registered_name"]}`."""',
            "",
            *(
                line
                for method in one["methods"]
                for line in _method(
                    types,
                    type_name,
                    method,
                    operations.get(("dependencies", method["member"])),
                )
            ),
            "",
        ]
    bounded_contexts: list[str] = []
    opened: list[str] = []
    for bounded_context, found in declared["dependencies_by_context"].items():
        bounded_context_class = claimed.claim(
            f"{class_name(bounded_context)}ContextDependencies"
        )
        opened.append(f"        self.{bounded_context} = {bounded_context_class}(calls)")
        bounded_contexts += [
            f"class {bounded_context_class}:",
            f'    """The dependencies of {bounded_context}."""',
            "",
            "    def __init__(self, calls: RemoteCalls) -> None:",
            *([f"        self.{name} = {built[member]}" for name, member in found.items()]),
            *([] if found else ["        pass"]),
            "",
            "",
        ]
    opened += [
        f"        self.{name} = {built[member]}"
        for name, member in declared["additional_dependencies"].items()
    ]
    use_cases = declared["use_cases"]
    names = [
        (
            f"type {class_name(bounded_context)}UseCase = Literal[{', '.join(map(repr, found))}]"
            if found
            else f"type {class_name(bounded_context)}UseCase = str"
        )
        for bounded_context, found in use_cases.items()
    ]
    body = [
        *types.source(),
        *datasets,
        *dependencies,
        *bounded_contexts,
        *names,
        "",
        "",
        f"class {service}Dependencies:",
        '    """The dependencies of the application, by bounded context."""',
        "",
        "    def __init__(self, calls: RemoteCalls) -> None:",
        *(opened or ["        pass"]),
        "",
        "",
        f"class {service}Executions(ApplicationExecutions):",
        '    """What the application executed, by bounded context."""',
        "",
        *(
            f"    {snake(bounded_context)}: BoundedContextExecutions[{class_name(bounded_context)}UseCase]"
            for bounded_context in use_cases
        ),
        "",
        "",
        f"class {service}TestEnvironment("
        f"RemoteTestEnvironment[{service}Dependencies, {service}Executions]):",
        f'    """The test environment of {contract["service"]}."""',
        "",
        f'    contract_version = "{contract["version"]}"',
        f'    alias = "{contract["alias"]}"',
        "    use_cases = {",
        *(
            f'        "{bounded_context}": frozenset({sorted(found)!r}),'
            for bounded_context, found in use_cases.items()
        ),
        "    }",
        "",
        f"    def _dependencies(self) -> {service}Dependencies:",
        f"        return {service}Dependencies(self.calls)",
        "",
    ]
    imports = "".join(f"{one}\n" for one in sorted(types.imports))
    header = HEADER.format(
        service=contract["service"], version=contract["version"][:12], imports=imports
    )
    return "\n".join([header, *body])
