"""`generate_client`: the client of a test environment, written for one language.

generate_client(server, ClientLanguage.PYTHON, Path("tests/clients"))
    ->  [tests/clients/payments_test_environment.py]
generate_client(server, ClientLanguage.TYPESCRIPT, Path("e2e/clients"))
    ->  [e2e/clients/payments_test_environment.js, e2e/clients/payments_test_environment.d.ts]
"""

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any

from sincpro_framework.common.naming import snake
from sincpro_framework.test_environment.adapters.generated_clients.javascript_client import (
    javascript_client,
)
from sincpro_framework.test_environment.adapters.generated_clients.python_client import (
    python_client,
)
from sincpro_framework.test_environment.entrypoint.server import TestEnvironmentServer


class ClientLanguage(StrEnum):
    """The language a client is generated in."""

    PYTHON = "python"
    TYPESCRIPT = "typescript"
    JAVASCRIPT = "javascript"
    """The same module TypeScript imports: its types are beside it."""


def client_sources(contract: Mapping[str, Any], language: ClientLanguage) -> dict[str, str]:
    """The files of a client, by name."""
    name = f"{snake(contract['service'])}_test_environment"
    if language is ClientLanguage.PYTHON:
        return {f"{name}.py": python_client(contract)}
    module, types = javascript_client(contract)
    return {f"{name}.js": module, f"{name}.d.ts": types}


def generate_client(
    server: TestEnvironmentServer, language: ClientLanguage, folder: Path
) -> list[Path]:
    """Write the client in `folder`, and answer its files. Refused, naming them, when a method of the
    project does not say its types."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, source in client_sources(server.contract(), language).items():
        path = folder / name
        path.write_text(source, encoding="utf-8")
        written.append(path)
    return written


def outdated_files(
    server: TestEnvironmentServer, language: ClientLanguage, folder: Path
) -> list[Path]:
    """The files in `folder` that are not what the contract writes today."""
    return [
        folder / name
        for name, source in client_sources(server.contract(), language).items()
        if not (folder / name).exists()
        or (folder / name).read_text(encoding="utf-8") != source
    ]
