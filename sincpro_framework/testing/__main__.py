"""Write the contract of a service's testing proxy, without starting it — what its Python and
TypeScript clients are generated from:

    python -m sincpro_framework.testing export-contract payments.entrypoints.testing:proxy contracts
        ->  contracts/payments_testing.contract.json
"""

import argparse
import contextlib
import importlib
import sys


def main(argv: list[str] | None = None) -> int:
    """Run the command `argv` names and print the path it wrote — alone on stdout: what the
    service logs while it loads goes to stderr."""
    parser = argparse.ArgumentParser(prog="python -m sincpro_framework.testing")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser(
        "export-contract", help="write the contract of a testing proxy to <out_dir>"
    )
    export.add_argument("proxy", help="module:name of the TestingProxy")
    export.add_argument("out_dir", help="the directory the contract is written to")
    arguments = parser.parse_args(argv)
    module, _, name = arguments.proxy.partition(":")
    if not module or not name:
        parser.error(f"{arguments.proxy!r} names no proxy: write it module:name")
    with contextlib.redirect_stdout(sys.stderr):
        written = getattr(importlib.import_module(module), name).export_contract(
            arguments.out_dir
        )
    print(written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
