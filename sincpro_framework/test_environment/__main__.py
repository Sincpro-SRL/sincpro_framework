"""`python -m sincpro_framework.test_environment`: the clients of a test environment, and the guide.

generate-client payments.entrypoints.test_environment:server --language typescript --output e2e/clients
generate-client … --check       fails when what is written is not what the application publishes
describe payments.entrypoints.test_environment:server      what a test sees, and what no client can call
guide                           how to test one service, several, or a web
"""

import argparse
import contextlib
import importlib
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any


def _described(server: Any) -> list[str]:
    """What a test sees of the application, a line each."""
    lines = []
    configuration = server.test_environment.configuration
    lines += [f"dataset {one.__name__}" for one in configuration.datasets]
    for dependency in server.test_environment.operations.introspection.dependencies.values():
        lines.append(f"dependency {dependency.name}  ({dependency.bounded_context})")
        for name, method in dependency.methods.items():
            why = f"  — not from a client: {method.not_transferable}"
            lines.append(f"  {name}{why if method.not_transferable else ''}")
    for context, use_cases in server.test_environment.use_cases().items():
        lines.append(f"executions {context}: {', '.join(sorted(use_cases)) or 'no use case'}")
    return lines


def main(arguments: list[str] | None = None) -> int:
    """Run the command and print what it wrote — alone on stdout: what the application logs while it
    loads goes to stderr."""
    parser = argparse.ArgumentParser(prog="python -m sincpro_framework.test_environment")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser(
        "generate-client", help="write the client of an application"
    )
    describe = commands.add_parser("describe", help="say what a test sees of an application")
    for one in (generate, describe):
        one.add_argument("server", help="module:name of the TestEnvironmentServer")
    generate.add_argument(
        "--language", choices=("python", "typescript", "javascript"), required=True
    )
    generate.add_argument("--output", type=Path, required=True)
    generate.add_argument(
        "--check", action="store_true", help="write nothing: fail when it is outdated"
    )
    commands.add_parser("guide", help="print how to test one service, several, or a web")
    given = parser.parse_args(arguments)
    if given.command == "guide":
        print(
            files("sincpro_framework.test_environment")
            .joinpath("guide.md")
            .read_text("utf-8")
        )
        return 0
    module, _, name = given.server.partition(":")
    if not module or not name:
        parser.error(f"{given.server!r} names nothing: write it module:name")
    with contextlib.redirect_stdout(sys.stderr):
        from sincpro_framework.test_environment.entrypoint.client_generation import (
            ClientLanguage,
            generate_client,
            outdated_files,
        )

        server = getattr(importlib.import_module(module), name)
        if given.command == "describe":
            told = _described(server)
        elif given.check:
            outdated = outdated_files(server, ClientLanguage(given.language), given.output)
            told = [f"outdated: {one}" for one in outdated]
        else:
            told = [
                str(one)
                for one in generate_client(
                    server, ClientLanguage(given.language), given.output
                )
            ]
    print("\n".join(told))
    return 1 if given.command == "generate-client" and given.check and told else 0


if __name__ == "__main__":
    sys.exit(main())
