"""How to test with this framework, and what a testing proxy's clients are made of:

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
import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from importlib.resources import files

from sincpro_framework.testing.adapters.service_process import ServiceProcess, end_group
from sincpro_framework.testing.entrypoint.system import OF_A_SYSTEM, TestSystem


def _run(processes: Mapping[str, ServiceProcess], told: Sequence[str]) -> int:
    """The exit code of the command `told`, run while the system of `processes` is up: it finds
    each by `SINCPRO_TEST_ADDRESS__<NAME>`, its testing proxy by `SINCPRO_TEST_SERVICE__<NAME>`
    and its database by `SINCPRO_TEST_DATABASE__<NAME>`."""
    # A pipeline cancels a run with it: the services, in sessions of their own, would outlive it.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))
    # The system is the one started here: a service named by the caller would be emptied too.
    kept = {
        name: value for name, value in os.environ.items() if not name.startswith(OF_A_SYSTEM)
    }
    with TestSystem.start(processes) as system:
        command = subprocess.Popen(
            told, env={**kept, **system.declared}, start_new_session=True
        )
        try:
            return command.wait()
        finally:
            end_group(command)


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
        print(files("sincpro_framework.testing").joinpath("guide.md").read_text("utf-8"))
        return 0
    named = arguments.processes if arguments.command == "run" else arguments.proxy
    module, _, name = named.partition(":")
    if not module or not name:
        parser.error(f"{named!r} names nothing: write it module:name")
    if arguments.command == "run":
        told = arguments.told[1:] if arguments.told[:1] == ["--"] else arguments.told
        if not told:
            parser.error("no command to run: write it after --")
        return _run(getattr(importlib.import_module(module), name), told)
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
