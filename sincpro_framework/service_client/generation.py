"""A Python client written from a service's client contract.

    client_source(contract)                                   the module, as text
    write_client("contracts/billing.contract.json", "clients")
        ->  Path("clients/billing_client.py")
    client_is_current("contracts/billing.contract.json", "clients")
        ->  False when the file is not what the contract writes: a CI step fails on it

Context: the contract is exported by the service from the gateways it deploys
(`export-client-contract`), so the client has what the service serves and nothing else. It reaches
the operations REST publishes; one published on another wire only is named in the module's header.
The same contract writes the same bytes, and nobody edits them.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sincpro_framework.common.naming import local_name, snake
from sincpro_framework.entrypoints.adapters.rest.routing import is_plain
from sincpro_framework.entrypoints.services.client_contract import FORMAT
from sincpro_framework.service_client import exceptions
from sincpro_framework.service_client.client import OperationGroup, ServiceClient
from sincpro_framework.service_client.names import Claimed, class_name, method_name
from sincpro_framework.service_client.types import ContractTypes, docstring

STANDARD_IMPORTS = (
    ("datetime.", "import datetime"),
    ("uuid.", "import uuid"),
    ("Mapping[", "from collections.abc import Mapping"),
    ("Decimal", "from decimal import Decimal"),
    ("(StrEnum)", "from enum import StrEnum"),
    ("@cached_property", "from functools import cached_property"),
)
"""What a generated module imports of the standard library, by what its source uses."""


def _about(operation: Mapping[str, Any], binding: Mapping[str, Any]) -> str:
    """What an operation says of itself, and that it is deprecated when it is."""
    about = operation.get("description") or ""
    if not (operation.get("deprecated") or binding.get("deprecated")):
        return about
    replacement = operation.get("replacement") or binding.get("replacement")
    return f"{about}\n\nDeprecated{f': use {replacement}' if replacement else ''}.".strip()


def _where_fields_travel(
    operation: Mapping[str, Any], binding: Mapping[str, Any], definitions: Mapping[str, Any]
) -> list[str]:
    """The arguments that say which fields of a Command are not in the body: those of the path,
    and those a URL carries as JSON because they are no plain value."""
    path_fields = list(binding.get("path_fields", ()))
    properties = (operation["input"] or {}).get("properties", {})
    as_json = [
        field
        for field, schema in properties.items()
        if field not in path_fields and not is_plain(schema, definitions)
    ]
    in_the_url = binding["method"].upper() in ("GET", "DELETE")
    return [
        *([f"path_fields={path_fields!r}"] if path_fields else []),
        *([f"json_fields={as_json!r}"] if as_json and in_the_url else []),
    ]


def _returned(operation: Mapping[str, Any], answer: str) -> str:
    """What a method returns: `answer`, or the bytes of a file."""
    is_file = any(one != "json" for one in operation.get("formats") or ())
    return f"{answer} | bytes" if is_file else answer


def _method(
    name: str,
    identity: str,
    operation: Mapping[str, Any],
    binding: Mapping[str, Any],
    command: str,
    answer: str,
    definitions: Mapping[str, Any],
) -> list[str]:
    """One operation as a method: its Command in, its answer out, and how REST reaches it."""
    arguments = [
        repr(identity),
        repr(binding["method"].upper()),
        repr(binding["path"]),
        "command",
        answer,
        *_where_fields_travel(operation, binding, definitions),
        "headers=headers",
    ]
    return [
        f"    def {name}(",
        f"        self, command: {command}, headers: Mapping[str, str] | None = None",
        f"    ) -> {_returned(operation, answer)}:",
        *docstring(_about(operation, binding), "        "),
        "        return self.call(",
        *(f"            {one}," for one in arguments),
        "        )",
        "",
    ]


def _grouped_method(
    name: str,
    identity: str,
    operation: Mapping[str, Any],
    binding: Mapping[str, Any],
    command: str,
    answer: str,
    definitions: Mapping[str, Any],
    parameters: list[tuple[str, str, str]],
    runner: str,
) -> list[str]:
    """One operation that has a place, as a method that takes the fields of its Command by name;
    `runner` is the `OperationGroup` that runs it."""
    taken = [
        f"        {field}: {annotation}{f' = {default}' if default else ''},"
        for field, annotation, default in parameters
    ]
    arguments = [
        repr(identity),
        repr(binding["method"].upper()),
        repr(binding["path"]),
        command,
        f"{{{', '.join(f'{field!r}: {field}' for field, _, _ in parameters)}}}",
        answer,
        *_where_fields_travel(operation, binding, definitions),
    ]
    returned = _returned(operation, answer)
    opening = [f"    def {name}(self) -> {returned}:"]
    if taken:
        opening = [f"    def {name}(", "        self,", *taken, f"    ) -> {returned}:"]
    return [
        *opening,
        *docstring(_about(operation, binding), "        "),
        f"        return {runner}.run(",
        *(f"            {one}," for one in arguments),
        "        )",
        "",
    ]


@dataclass
class _Group:
    """The operations of a client that go under one name."""

    kind: str
    """The class they are methods of."""
    named: Claimed
    """The names its methods have taken."""
    methods: list[str]

    def source(self, about: str) -> list[str]:
        """Its class, saying `about`."""
        return [
            f"class {self.kind}(OperationGroup):",
            f'    """{about}"""',
            "",
            *self.methods,
            "",
        ]

    def opened_as(self, name: str) -> list[str]:
        """The property of the client that opens it."""
        return [
            "    @cached_property",
            f"    def {name}(self) -> {self.kind}:",
            f"        return {self.kind}(self)",
            "",
        ]


def client_source(contract: Mapping[str, Any]) -> str:
    """The module of a contract's client.

    1. The operations REST reaches, by identity; a contract with none is refused, naming the
       wires it has.
    2. Each Command's name reserved first, so a definition of the same name takes another.
    3. Each operation as a method, its types written as they are reached; one that has a place
       (`group`, `member`) as that member of that group, called with its arguments by name.
    Final: the header, the imports the source uses, the types, the client.
    """
    if contract.get("format") != FORMAT:
        raise exceptions.ProgrammingError(
            f"this is no client contract this framework reads: its format is "
            f"{contract.get('format')!r}, not {FORMAT!r}"
        )
    context, alias = contract["bounded_context"], contract["alias"]
    bindings = contract["bindings"].get("rest", {})
    if not bindings:
        raise exceptions.ProgrammingError(
            f"{alias} publishes nothing over REST, the wire this client calls: its contract "
            f"has {', '.join(sorted(contract['bindings'])) or 'no wire'}"
        )
    types = ContractTypes(contract)
    client = types.names.claim(f"{class_name(alias.replace('-', '_'))}Client")
    commands = {identity: class_name(local_name(identity, context)) for identity in bindings}
    for name in commands.values():
        types.reserve(name)
    definitions = {**contract.get("$defs", {}), **contract.get("models", {})}
    methods: list[str] = []
    groups: dict[str, _Group] = {}
    named = Claimed(*dir(ServiceClient), "base_url", "headers", "http")
    for identity in sorted(bindings):
        operation = contract["operations"][identity]
        command = types.command(commands[identity], operation["input"] or {})
        answer = types.written(operation["output"], f"{command}Answer")
        if "group" in operation:
            group = operation["group"]
            if group and group not in groups:
                kind = types.names.claim(f"{class_name(group)}Operations")
                groups[group] = _Group(kind, Claimed(*dir(OperationGroup), "client"), [])
            taken = groups[group].named if group else named
            written = groups[group].methods if group else methods
            written += _grouped_method(
                taken.claim(method_name(operation["member"])),
                identity,
                operation,
                bindings[identity],
                command,
                answer,
                definitions,
                types.parameters(command),
                "self" if group else "OperationGroup(self)",
            )
            continue
        methods += _method(
            named.claim(method_name(command)),
            identity,
            operation,
            bindings[identity],
            command,
            answer,
            definitions,
        )
    by_name = sorted(groups.items())
    opened = [
        line for name, group in by_name for line in group.opened_as(named.claim(snake(name)))
    ]
    grouped = [
        line for name, group in by_name for line in group.source(f"`{name}`, of {context}.")
    ]
    elsewhere = sorted(set(contract["operations"]) - set(bindings))
    body = "\n".join(
        [
            *types.source(),
            *grouped,
            f"class {client}(ServiceClient):",
            f'    """{context}, as its REST gateway publishes it."""',
            "",
            f"    contract_version = {contract['version']!r}",
            "",
            *opened,
            *methods,
        ]
    )
    typing = [name for name in ("Any", "Literal") if name in body]
    runtime = [
        name
        for name in ("OperationGroup", "ServiceClient")
        if f"{name}(" in body or f"({name})" in body
    ]
    pydantic = [name for name in ("ConfigDict", "Field") if f"{name}(" in body]
    header = [
        f'"""The client of {context}, generated from its contract '
        f"({contract['version'][:12]}) by",
        "`python -m sincpro_framework.service_client`: never edited, written again whole.",
        *(["", f"Not on REST, so not here: {', '.join(elsewhere)}."] if elsewhere else []),
        '"""',
        "# fmt: off",
        "# ruff: noqa",
        "",
        "from __future__ import annotations",
        "",
        *(line for used, line in STANDARD_IMPORTS if used in body),
        *([f"from typing import {', '.join(typing)}"] if typing else []),
        "",
        *([f"from pydantic import {', '.join(pydantic)}", ""] if pydantic else []),
        "from sincpro_framework import DataTransferObject",
        *sorted(types.imports),
        f"from sincpro_framework.service_client import {', '.join(runtime)}",
        "",
        "",
    ]
    return "\n".join([*header, body.rstrip(), ""])


def _generated(contract: str | Path, out_dir: str | Path) -> tuple[Path, str]:
    """Where a contract's client goes and what it says."""
    read = json.loads(Path(contract).read_text(encoding="utf-8"))
    source = client_source(read)
    return Path(out_dir) / f"{snake(read['alias'])}_client.py", source


def write_client(contract: str | Path, out_dir: str | Path) -> Path:
    """Write the client of the contract file `contract` to `<out_dir>/<alias>_client.py`."""
    path, source = _generated(contract, out_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def client_is_current(contract: str | Path, out_dir: str | Path) -> bool:
    """Whether the client written in `out_dir` is the one its contract writes today."""
    path, source = _generated(contract, out_dir)
    return path.exists() and path.read_text(encoding="utf-8") == source
