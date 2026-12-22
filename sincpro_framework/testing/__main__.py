"""The older commands. `run` and `guide` are `python -m sincpro_framework.test_environment` now; the
others write the clients of a `TestingProxy`:

    python -m sincpro_framework.testing guide                 how to write the tests: start here
    python -m sincpro_framework.testing run tests.system:processes -- npx playwright test
        the services started, the command told where each one is, everything ended after it
    python -m sincpro_framework.testing client payments.entrypoints.testing:proxy tests/clients
        ->  tests/clients/payments_testing_client.py          the typed Python client, and its contract

    python -m sincpro_framework.testing export-contract payments.entrypoints.testing:proxy contracts
        ->  contracts/payments_testing.contract.json          for the TypeScript client

For a client or a contract nothing is served and no database is touched: the proxy is only read.
"""

import argparse
import contextlib
import importlib
import sys
from importlib.resources import files

from sincpro_framework.testing.entrypoint.system_command import run_on_system


def main(argv: list[str] | None = None) -> int:
    """Run the command `argv` names and print the guide, or the path it wrote — alone on stdout:
    what the service logs while it loads goes to stderr."""
    parser = argparse.ArgumentParser(prog="python -m sincpro_framework.testing")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser(
        "export-contract", help="write the contract of a testing proxy to <out_dir>"
    )
    client = commands.add_parser(
        "client", help="write the typed Python client of a testing proxy to <out_dir>"
    )
    for one in (export, client):
        one.add_argument("proxy", help="module:name of the TestingProxy")
        one.add_argument("out_dir", help="the directory it is written to")
    run = commands.add_parser(
        "run", help="start a system, run a command on it — a Playwright suite —, and end it"
    )
    run.add_argument("processes", help="module:name of the mapping of ServiceProcess")
    run.add_argument("told", nargs=argparse.REMAINDER, help="-- and the command")
    commands.add_parser("guide", help="print how to test one service, several, or a web")
    arguments = parser.parse_args(argv)
    if arguments.command == "guide":
        print(
            files("sincpro_framework.test_environment")
            .joinpath("guide.md")
            .read_text("utf-8")
        )
        return 0
    named = arguments.processes if arguments.command == "run" else arguments.proxy
    module, _, name = named.partition(":")
    if not module or not name:
        parser.error(f"{named!r} names nothing: write it module:name")
    if arguments.command == "run":
        told = arguments.told[1:] if arguments.told[:1] == ["--"] else arguments.told
        if not told:
            parser.error("no command to run: write it after --")
        return run_on_system(getattr(importlib.import_module(module), name), told)
    with contextlib.redirect_stdout(sys.stderr):
        written = getattr(importlib.import_module(module), name).export_contract(
            arguments.out_dir
        )
        if arguments.command == "client":
            from sincpro_framework.service_client.generation import write_client

            written = write_client(written, arguments.out_dir)
    print(written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
