"""`javascript_client`: the client of a test environment for JavaScript and for TypeScript, from its
contract — one module, and its types beside it.

    javascript_client(contract)
        ->  ("…payments_test_environment.js", "…payments_test_environment.d.ts")

Context: a TypeScript test imports the module and is checked against its `.d.ts`; a JavaScript one imports the
same module and runs it as it is. So there is one runtime and nothing to compile, and it needs no
package: `fetch` is in Node, in Playwright and in a browser. What is the same for every
application is `javascript_runtime.js` and `javascript_runtime.d.ts`. Methods are named as the language
names them (`chargePayment`); the fields of a DTO keep the names they travel with.
"""

import json
import re
from collections.abc import Mapping
from importlib.resources import files
from typing import Any

from sincpro_framework.common.naming import pascal, snake
from sincpro_framework.entrypoints.service_client.names import Claimed, class_name
from sincpro_framework.test_environment.adapters.generated_clients.dependency_types import (
    dependency_types,
)
from sincpro_framework.test_environment.adapters.generated_clients.python_client import (
    operations_by_place,
)

IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
PRIMITIVES = {
    "string": "string",
    "integer": "number",
    "number": "number",
    "boolean": "boolean",
}
RUNTIME = "sincpro_framework.test_environment.adapters.generated_clients"
NAMED_BY_THE_RUNTIME = re.compile(r"export (?:declare )?(?:class|const|type|interface) (\w+)")


def camel_case(name: str) -> str:
    """`charge_payment` -> `chargePayment`."""
    found = pascal(name)
    return found[:1].lower() + found[1:]


def _parameter(
    types: Any, properties: Mapping[str, Any], field: str, required: set[str]
) -> str:
    """A parameter of a method; one that may be left out before another that may not is given as
    `undefined`: TypeScript leaves out only the last ones."""
    written = types.written(properties[field])
    if field in required:
        return f"{field}: {written}"
    names = list(properties)
    if required.intersection(names[names.index(field) :]):
        return f"{field}: {written} | undefined"
    return f"{field}?: {written}"


def _comment(text: str, indent: str = "") -> list[str]:
    said = text.strip().replace("*/", "* /")
    if not said:
        return []
    lines = said.splitlines()
    if len(lines) == 1:
        return [f"{indent}/** {said} */"]
    return [f"{indent}/**", *(f"{indent} * {one}".rstrip() for one in lines), f"{indent} */"]


class TypeScriptTypes:
    """Every type a contract reaches, each written once."""

    def __init__(self, contract: Mapping[str, Any], reserved: set[str]) -> None:
        self.definitions: dict[str, Any] = {
            **contract.get("$defs", {}),
            **contract.get("models", {}),
        }
        self.names: Claimed = Claimed(*reserved)
        self.of_reference: dict[str, str] = {}
        self.of_schema: dict[str, str] = {}
        self.declared: dict[str, list[str]] = {}

    def _reference(self, reference: str) -> str:
        """The name of a definition, written the first time it is asked for."""
        local = reference.rsplit("/", 1)[-1]
        if local not in self.of_reference:
            name = self.names.claim(class_name(local))
            self.of_reference[local] = name
            self.declared[name] = []
            self.declared[name] = self.declaration(name, self.definitions[local])
        return self.of_reference[local]

    def declaration(self, name: str, schema: Mapping[str, Any]) -> list[str]:
        about = _comment(schema.get("description", ""))
        if "properties" not in schema:
            return [*about, f"export type {name} = {self.written(schema)};"]
        return [*about, f"export interface {name} {self.shape(schema)}"]

    def _object(self, schema: Mapping[str, Any]) -> str:
        """An object written where it is used: under its title when it has one, once."""
        title = schema.get("title")
        if not title:
            return self.shape(schema)
        written = json.dumps(schema, sort_keys=True)
        if self.definitions.get(title) == schema:
            return self._reference(title)
        if written not in self.of_schema:
            name = self.names.claim(class_name(title))
            self.of_schema[written] = name
            self.declared[name] = []
            self.declared[name] = self.declaration(name, schema)
        return self.of_schema[written]

    def shape(self, schema: Mapping[str, Any]) -> str:
        """The fields of an object, those with a default optional."""
        required = set(schema.get("required", ()))
        lines = ["{"]
        for wire, one in schema.get("properties", {}).items():
            named = wire if IDENTIFIER.fullmatch(wire) else json.dumps(wire)
            optional = "" if wire in required or "const" in one else "?"
            lines += _comment(one.get("description", ""), "  ")
            lines.append(f"  {named}{optional}: {self.written(one)};")
        return "\n".join([*lines, "}"])

    def written(self, schema: Mapping[str, Any] | None) -> str:
        """The type of `schema`.

        written({"anyOf": [{"type": "string"}, {"type": "null"}]})   ->  "string | null"
        """
        if schema is None:
            return "null"
        if "$ref" in schema:
            return self._reference(schema["$ref"])
        if "const" in schema:
            return json.dumps(schema["const"])
        if "enum" in schema:
            return " | ".join(json.dumps(one) for one in schema["enum"])
        options = schema.get("anyOf") or schema.get("oneOf") or schema.get("allOf")
        if options:
            return " | ".join(dict.fromkeys(self.written(one) for one in options))
        kind = schema.get("type")
        if isinstance(kind, list):
            return " | ".join(self.written({**schema, "type": one}) for one in kind)
        if kind == "null":
            return "null"
        if kind == "array":
            if "prefixItems" in schema:
                return f"[{', '.join(self.written(one) for one in schema['prefixItems'])}]"
            return f"Array<{self.written(schema.get('items', {}))}>"
        if "properties" in schema:
            return self._object(schema)
        if kind == "object":
            values = schema.get("additionalProperties")
            value = self.written(values) if isinstance(values, dict) else "unknown"
            return f"Record<string, {value}>"
        return PRIMITIVES.get(str(kind), "unknown")

    def source(self) -> list[str]:
        return [line for name in sorted(self.declared) for line in (*self.declared[name], "")]


def _header(contract: Mapping[str, Any]) -> list[str]:
    return [
        f"// The test environment of {contract['service']}, generated from its contract "
        f"({contract['version'][:12]}) by",
        "// `python -m sincpro_framework.test_environment generate-client`: never edited, written "
        "again whole.",
        "/* eslint-disable */",
        "",
    ]


def _union(names: list[str]) -> str:
    return " | ".join(json.dumps(one) for one in names) or "string"


def _runtime_module(contract: Mapping[str, Any], operations: Mapping[Any, Any]) -> str:
    """The module: the runtime, and what this application has."""
    declared = contract["test_environment"]
    service = pascal(contract["service"])
    lines = [
        *_header(contract),
        files(RUNTIME).joinpath("javascript_runtime.js").read_text("utf-8"),
    ]
    for one in declared["datasets"]:
        lines += [
            f"export class {one['name']} {{",
            f"  static datasetName = {json.dumps(one['member'])};",
            "  constructor(fields = {}) {",
            "    this.fields = fields;",
            "  }",
            "}",
            "",
        ]
    named = dependency_types(contract, operations)
    built, written = {}, set()
    for one in declared["dependencies"]:
        type_name = named[one["member"]]
        place = {
            "bounded_context": one["bounded_context"],
            "dependency": one["registered_name"],
        }
        build = f"build{type_name}Dependency"
        built[one["member"]] = (
            f"{build}(calls, {json.dumps(place)}, {json.dumps(one['member'])})"
        )
        if type_name in written:
            continue
        written.add(type_name)
        errors = ", ".join(f"{pascal(error)}: {json.dumps(error)}" for error in one["errors"])
        lines += [
            f"export const {type_name}Error = Object.freeze({{ {errors} }});",
            "",
            f"const {build} = (calls, place, member) => ({{",
        ]
        for method in one["methods"]:
            operation = operations.get(("dependencies", method["member"]))
            parameters = list((operation or {}).get("input", {}).get("properties", {}))
            arguments = ", ".join(
                json.dumps(value)
                for value in (method["name"], parameters, method["not_transferable"])
            )
            lines.append(
                f"  {camel_case(method['name'])}: "
                f"dependencyMethod(calls, place, member, {arguments}),"
            )
        lines += ["});", ""]
    lines.append("const createDependencies = (calls) => ({")
    for bounded_context, found in declared["dependencies_by_context"].items():
        lines += [
            f"  {camel_case(bounded_context)}: {{",
            *(f"    {camel_case(name)}: {built[member]}," for name, member in found.items()),
            "  },",
        ]
    lines += [
        f"  {camel_case(name)}: {built[member]},"
        for name, member in declared["additional_dependencies"].items()
    ]
    use_cases = {
        bounded_context: [camel_case(snake(bounded_context)), found]
        for bounded_context, found in declared["use_cases"].items()
    }
    lines += [
        "});",
        "",
        f"const USE_CASES = {json.dumps(use_cases, indent=2)};",
        "",
        f"export class {service}TestEnvironment extends RemoteTestEnvironment {{",
        '  constructor({ address, token = "" }) {',
        f"    super(address, {json.dumps(contract['alias'])}, token, createDependencies, USE_CASES, "
        f"{json.dumps(contract['version'])});",
        "  }",
        "}",
        "",
    ]
    return "\n".join(lines)


def _types_module(contract: Mapping[str, Any], operations: Mapping[Any, Any]) -> str:
    """The types of the module.

    1. What the runtime names of a report, an execution, a run: the contract's own definitions.
    2. Each dataset, each dependency with its errors, each bounded context with its use cases.
    Final: the environment.
    """
    declared = contract["test_environment"]
    service = pascal(contract["service"])
    runtime = files(RUNTIME).joinpath("javascript_runtime.d.ts").read_text("utf-8")
    datasets = {one["name"] for one in declared["datasets"]}
    types = TypeScriptTypes(contract, {*NAMED_BY_THE_RUNTIME.findall(runtime), *datasets})
    for (group, member), operation in operations.items():
        if group == "environment" and member != "apply_monkey_patch":
            types.written(operation["output"])
    lines: list[str] = []
    for one in declared["datasets"]:
        operation = operations["datasets", one["member"]]
        optional = "" if operation["input"].get("required") else "?"
        lines += [
            *_comment(operation.get("description", "")),
            f"export declare class {one['name']} "
            f"implements Dataset<{types.written(operation['output'])}> {{",
            f"  readonly result?: {types.written(operation['output'])};",
            f"  constructor(fields{optional}: {types.shape(operation['input'])});",
            "}",
            "",
        ]
    named = dependency_types(contract, operations)
    written = set()
    for one in declared["dependencies"]:
        name = named[one["member"]]
        errors = f"{name}Error"
        if name in written:
            continue
        written.add(name)
        lines += [
            f"/** What a monkey patch raises of `{one['registered_name']}`. */",
            f"export declare const {errors}: {{",
            *(f"  readonly {pascal(each)}: {json.dumps(each)};" for each in one["errors"]),
            "};",
            f"export type {errors} = (typeof {errors})[keyof typeof {errors}];",
            f"/** What the application registers as `{one['registered_name']}`. */",
            f"export interface {name}Dependency {{",
        ]
        for method in one["methods"]:
            why = method["not_transferable"]
            said = f"{method['description']}\n\nNot called from here: {why}" if why else ""
            lines += _comment(said or method["description"], "  ")
            parameters, answer = "[]", "never"
            if not why:
                operation = operations["dependencies", method["member"]]
                taken = operation["input"]
                required = set(taken.get("required", ()))
                properties = taken.get("properties", {})
                parameters = ", ".join(
                    _parameter(types, properties, field, required) for field in properties
                )
                parameters, answer = f"[{parameters}]", types.written(operation["output"])
            lines.append(
                f"  readonly {camel_case(method['name'])}: "
                f"DependencyMethod<{parameters}, {answer}, {errors}>;"
            )
        lines += ["}", ""]
    opened = []
    for bounded_context, found in declared["dependencies_by_context"].items():
        opened += [
            f"  readonly {camel_case(bounded_context)}: {{",
            *(
                f"    readonly {camel_case(name)}: {named[member]}Dependency;"
                for name, member in found.items()
            ),
            "  };",
        ]
    opened += [
        f"  readonly {camel_case(name)}: {named[member]}Dependency;"
        for name, member in declared["additional_dependencies"].items()
    ]
    bounded_contexts = declared["use_cases"]
    lines += [
        f"export type {class_name(bounded_context)}UseCase = {_union(found)};"
        for bounded_context, found in bounded_contexts.items()
    ]
    every_one = (
        " | ".join(
            f"{class_name(bounded_context)}UseCase" for bounded_context in bounded_contexts
        )
        or "string"
    )
    lines += [
        (
            f"export type {service}UseCase = {every_one};"
            if f"{service}UseCase"
            not in {f"{class_name(one)}UseCase" for one in bounded_contexts}
            else ""
        ),
        f"export interface {service}Dependencies {{",
        *opened,
        "}",
        f"export interface {service}Executions extends BoundedContextExecutions<{every_one}> {{",
        *(
            f"  readonly {camel_case(snake(bounded_context))}: "
            f"BoundedContextExecutions<{class_name(bounded_context)}UseCase>;"
            for bounded_context in bounded_contexts
        ),
        "}",
        "",
        f"/** The test environment of {contract['service']}. */",
        f"export declare class {service}TestEnvironment extends RemoteTestEnvironment<"
        f"{service}Dependencies, {service}Executions, {every_one}> {{",
        "  constructor(options: { address: string; token?: string });",
        "}",
        "",
    ]
    return "\n".join([*_header(contract), runtime, *types.source(), *lines])


def javascript_client(contract: Mapping[str, Any]) -> tuple[str, str]:
    """The module of a contract's client, and its types."""
    operations = operations_by_place(contract)
    return _runtime_module(contract, operations), _types_module(contract, operations)
