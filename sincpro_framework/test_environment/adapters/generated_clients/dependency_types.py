"""`dependency_types`: the name each generated client gives the type of each dependency.

    dependency_types(contract)   ->  {"payments_repository": "Repository", "sales_repository": "Repository"}

Context: every bounded context registers a `repository`, and most often it is the same class. Its
type is written once then, under its name alone; when what two contexts register under one name
differs — a method, an error —, each has its own, with its context before it.
"""

import json
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from sincpro_framework.entrypoints.service_client.names import class_name


def _shape(dependency: Mapping[str, Any], operations: Mapping[Any, Any]) -> str:
    """Everything a client says of a dependency but where it is."""
    methods = []
    for method in dependency["methods"]:
        operation = operations.get(("dependencies", method["member"]), {})
        taken = {
            name: one for name, one in operation.get("input", {}).items() if name != "title"
        }
        said = {name: one for name, one in method.items() if name != "member"}
        methods.append([said, taken, operation.get("output")])
    return json.dumps([dependency["errors"], methods], sort_keys=True)


def dependency_types(
    contract: Mapping[str, Any], operations: Mapping[Any, Any]
) -> dict[str, str]:
    """The name of the type of each dependency, by its member."""
    shapes: dict[str, dict[str, str]] = defaultdict(dict)
    for one in contract["test_environment"]["dependencies"]:
        shapes[one["registered_name"]][one["member"]] = _shape(one, operations)
    return {
        member: class_name(name if len(set(found.values())) == 1 else member)
        for name, found in shapes.items()
        for member in found
    }
