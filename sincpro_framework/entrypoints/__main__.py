"""Read what a service serves, or write its client contract, without serving anything — for a
person, a build or a CI step:

    python -m sincpro_framework.entrypoints routes app.http:api
    python -m sincpro_framework.entrypoints map app.http:everything
    python -m sincpro_framework.entrypoints architecture app.http:everything

    python -m sincpro_framework.entrypoints export-client-contract app.http:gateways web/contracts
    python -m sincpro_framework.entrypoints export-client-contract app.http:gateways web/contracts --events

`<module>:<name>` names a gateway, or a list of them — one per wire —; each bounded context's
contract is written to `<out_dir>/<alias>.contract.json` (`export_client_contract`). `--events`
adds each context's domain events (`events`), left out unless asked. A project wraps it in its
Makefile:

    contract:
        poetry run python -m sincpro_framework.entrypoints export-client-contract \\
            app.http:gateways web/src/contracts
"""

import argparse
import contextlib
import importlib
import json
import sys
from collections.abc import Iterable, Mapping
from typing import Any

from sincpro_framework.entrypoints.services import route_table
from sincpro_framework.entrypoints.services.architecture import (
    architecture_of,
    architecture_review,
)
from sincpro_framework.entrypoints.services.client_contract import export_client_contract
from sincpro_framework.entrypoints.services.service_map import service_map
from sincpro_framework.use_bus import UseFramework


def _loaded(target: str) -> Any:
    """What `module:name` names, its module imported: `app.http:gateways` is `gateways` of
    `app.http`."""
    module, _, name = target.partition(":")
    if not module or not name:
        raise SystemExit(f"{target!r} names no gateway: write it `module:name`")
    return getattr(importlib.import_module(module), name)


def _buses(targets: Any) -> list[UseFramework]:
    """The buses `targets` names — a bus, a gateway, a registry (`.all()`), or any collection
    mixing them —, every bus a gateway was given included, each once, in order."""
    found: dict[int, UseFramework] = {}
    waiting: list[Any] = [targets]
    while waiting:
        one = waiting.pop(0)
        if isinstance(one, UseFramework):
            found.setdefault(id(one), one)
        elif callable(getattr(one, "buses", None)):
            waiting[:0] = list(one.buses())
        elif callable(getattr(one, "all", None)):
            waiting[:0] = list(one.all())
        elif isinstance(one, Iterable) and not isinstance(one, (str, bytes, Mapping)):
            waiting[:0] = list(one)
        else:
            raise SystemExit(f"{one!r} is no bus, gateway, registry or collection of them")
    return list(found.values())


def main(argv: list[str] | None = None) -> int:
    """Run the command `argv` names, and say what it wrote.

    1. `routes <module:gateways>`: every operation served, as aligned columns.
       1.1 `map <module:targets>`: the operations and where each runs, the events heard, the
           process's listeners (`service_map`).
       1.2 `architecture <module:targets>`: the architecture map of every bus named, as JSON
           (`architecture_of`); with `--review`, a prompt for an agent followed by the map
           (`architecture_review`).
    2. `export-client-contract <module:gateways> <out_dir> [--events]`: each context's contract
       written — with its domain events, when asked.
    Final: one line per file written, `<context>: <path>` — the command's own output on
    stdout; what the framework logs while it runs (a gateway building its surface) goes to
    stderr, so a script piping the command reads only the paths.
    """
    parser = argparse.ArgumentParser(prog="python -m sincpro_framework.entrypoints")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser(
        "export-client-contract",
        help="write each bounded context's client contract to <out_dir>/<alias>.contract.json",
    )
    export.add_argument("gateways", help="module:name of a gateway, or of a list of gateways")
    export.add_argument("out_dir", help="the directory the contracts are written to")
    export.add_argument(
        "--events",
        action="store_true",
        help="add each bounded context's domain events (left out by default)",
    )
    served = commands.add_parser(
        "routes",
        help="print every operation the gateways serve: method, path, DTO, handler, access, role",
    )
    served.add_argument("gateways", help="module:name of a gateway, or of a list of gateways")
    mapped = commands.add_parser(
        "map",
        help="print what the service serves and where it runs, the events each context hears "
        "and who hears every execution of the process",
    )
    mapped.add_argument(
        "targets", help="module:name of gateways and buses, alone or in a list"
    )
    drawn = commands.add_parser(
        "architecture",
        help="print the architecture map as JSON: each context's use cases, aggregates, rules, "
        "events and dependencies, how the contexts meet, the patterns used and the problems",
    )
    drawn.add_argument(
        "targets", help="module:name of gateways and buses, alone or in a list"
    )
    drawn.add_argument(
        "--review",
        action="store_true",
        help="print a review prompt for an agent followed by the map, instead of the JSON alone",
    )
    arguments = parser.parse_args(argv)
    if arguments.command == "architecture":
        with contextlib.redirect_stdout(sys.stderr):
            buses = _buses(_loaded(arguments.targets))
            text = (
                architecture_review(buses)
                if arguments.review
                else json.dumps(
                    architecture_of(buses),
                    indent=2,
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                )
            )
        print(text)
        return 0
    if arguments.command == "map":
        with contextlib.redirect_stdout(sys.stderr):
            text = service_map(_loaded(arguments.targets))
        print(text)
        return 0
    if arguments.command == "routes":
        with contextlib.redirect_stdout(sys.stderr):
            gateways = _loaded(arguments.gateways)
            lines = route_table.routes(gateways)
            problems = route_table.problems(gateways)
        print(route_table.table(lines))
        for problem in problems:
            print(f"! {problem}")
        return 0
    with contextlib.redirect_stdout(sys.stderr):
        written = export_client_contract(
            _loaded(arguments.gateways), arguments.out_dir, events=arguments.events
        )
    for context, path in written.items():
        print(f"{context}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
