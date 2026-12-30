"""`python -m sincpro_framework.test_environment`: how to test, the system a suite runs on, and the clients.

guide                          how to write the tests: start here
run tests.system:processes -- npm --prefix ../frontend run e2e
                               the processes started, the command run on them, everything ended after it
generate-client payments.entrypoints.test_environment:server --language typescript --output e2e/clients
generate-client … --check       fails when what is written is not what the application publishes
describe payments.entrypoints.test_environment:server      what a test sees, and what no client can call
"""

import argparse
import contextlib
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any

from sincpro_framework.common.naming import NamesNoObject, imported_object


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


def _named(parser: argparse.ArgumentParser, name: str) -> Any:
    """What `module:name` names — or the usage of the command, when it names nothing."""
    try:
        return imported_object(name)
    except NamesNoObject as error:
        parser.error(str(error))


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
    run = commands.add_parser(
        "run", help="start a system, run a command on it — a Playwright suite —, and end it"
    )
    run.add_argument(
        "--systems",
        type=int,
        default=1,
        metavar="N",
        help="so many whole systems, one for each worker of the suite: SINCPRO_TEST_SYSTEMS",
    )
    run.add_argument(
        "--logs",
        type=Path,
        metavar="FOLDER",
        help="keep what each process writes, live: FOLDER/<number of its system>/<name>.log",
    )
    run.add_argument("processes", help="module:name of the mapping of ServiceProcess")
    run.add_argument("told", nargs=argparse.REMAINDER, help="-- and the command")
    commands.add_parser(
        "guide", help="print how to test an application, and where each test goes"
    )
    given = parser.parse_args(arguments)
    if given.command == "guide":
        print(
            files("sincpro_framework.test_environment")
            .joinpath("guide.md")
            .read_text("utf-8")
        )
        return 0
    if given.command == "run":
        from sincpro_framework.test_environment.entrypoint.system_command import run_on_system

        told = given.told[1:] if given.told[:1] == ["--"] else given.told
        if not told:
            parser.error("no command to run: write it after --")
        if given.systems < 1:
            parser.error("--systems is one or more")
        processes = _named(parser, given.processes)
        return run_on_system(processes, told, given.systems, given.logs)
    with contextlib.redirect_stdout(sys.stderr):
        from sincpro_framework.test_environment.entrypoint.client_generation import (
            ClientLanguage,
            generate_client,
            outdated_files,
        )

        server = _named(parser, given.server)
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
