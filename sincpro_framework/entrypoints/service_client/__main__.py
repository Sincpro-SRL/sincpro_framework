"""Write the Python client of each contract, or check that those written are current:

python -m sincpro_framework.entrypoints.service_client contracts/billing.contract.json --out clients
    billing.contract.json: clients/billing_client.py
python -m sincpro_framework.entrypoints.service_client contracts/*.contract.json --out clients --check
    exits 1 naming each client that is not what its contract writes
"""

import argparse
import sys
from pathlib import Path

from sincpro_framework.entrypoints.service_client.generation import (
    client_is_current,
    write_client,
)


def main(argv: list[str] | None = None) -> int:
    """Write, or with `--check` compare, one client per contract; the exit code."""
    parser = argparse.ArgumentParser(
        prog="python -m sincpro_framework.entrypoints.service_client"
    )
    parser.add_argument("contracts", nargs="+", help="each <alias>.contract.json to read")
    parser.add_argument("--out", required=True, help="the directory of the clients")
    parser.add_argument(
        "--check",
        action="store_true",
        help="write nothing; fail when a client is not current",
    )
    arguments = parser.parse_args(argv)
    if arguments.check:
        stale = [
            one for one in arguments.contracts if not client_is_current(one, arguments.out)
        ]
        for contract in stale:
            print(f"{Path(contract).name}: its client is not current, generate it again")
        return 1 if stale else 0
    for contract in arguments.contracts:
        print(f"{Path(contract).name}: {write_client(contract, arguments.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
