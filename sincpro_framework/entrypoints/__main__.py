"""Read what a service serves, or write its client contract, without serving anything — for a
person, a build or a CI step:

    python -m sincpro_framework.entrypoints routes app.http:api
    python -m sincpro_framework.entrypoints map app.http:everything
    python -m sincpro_framework.entrypoints architecture app.http:everything
    python -m sincpro_framework.entrypoints architecture app.http:everything --view --format markdown
    python -m sincpro_framework.entrypoints architecture app.http:everything --view --out docs/architecture
    python -m sincpro_framework.entrypoints architecture app.http:everything --review --context billing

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
import json
import sys
from typing import Any

from sincpro_framework.common.naming import NamesNoObject, imported_object
from sincpro_framework.entrypoints.entrypoint import route_table
from sincpro_framework.entrypoints.entrypoint.architecture import (
    architecture_of,
    architecture_review,
    architecture_views,
    export_architecture_view,
    focused,
)
from sincpro_framework.entrypoints.entrypoint.architecture_view import architecture_markdown
from sincpro_framework.entrypoints.entrypoint.client_contract import export_client_contract
from sincpro_framework.entrypoints.entrypoint.service_map import service_map


def _loaded(target: str) -> Any:
    """What `module:name` names — `app.http:gateways` is `gateways` of `app.http` —, and the end of
    the command, saying how to write it, when it names nothing."""
    try:
        return imported_object(target)
    except NamesNoObject as error:
        raise SystemExit(str(error)) from None


def _architecture(arguments: argparse.Namespace) -> str:
    """What `architecture` prints: the review, the view — or the version of the view written
    to `--out` —, or the map; what the application logs while it loads goes to stderr."""
    with contextlib.redirect_stdout(sys.stderr):
        targets = _loaded(arguments.targets)
        if arguments.review:
            return architecture_review(targets, arguments.bounded_context, arguments.full)
        if arguments.view and arguments.out:
            return export_architecture_view(targets, arguments.out, arguments.bounded_context)
        architecture = architecture_of(targets)
    if arguments.view:
        views = architecture_views(architecture, arguments.bounded_context)
        if arguments.format == "markdown":
            pages = [views["composition"], *views["contexts"].values()]
            return "\n\n".join(architecture_markdown(view) for view in pages)
        return json.dumps(views, indent=2, ensure_ascii=False, default=str)
    if arguments.bounded_context is not None:
        architecture = focused(architecture, arguments.bounded_context)
    return json.dumps(architecture, indent=2, sort_keys=True, ensure_ascii=False, default=str)


def main(argv: list[str] | None = None) -> int:
    """Run the command `argv` names, and say what it wrote.

    1. `routes <module:gateways>`: every operation served, as aligned columns.
       1.1 `map <module:targets>`: the operations and where each runs, the events heard, the
           process's listeners (`service_map`).
       1.2 `architecture <module:targets>`: the architecture map of every bus named, as JSON
           (`architecture_of`) — `focused` with `--bounded-context`. With `--view`, the map read
           by priority (`architecture_views`), as JSON or `--format markdown`, or written to
           `--out <dir>` (`export_architecture_view`); with `--review`, a prompt for an agent
           followed by the view, or by the whole map with `--full` (`architecture_review`).
    2. `export-client-contract <module:gateways> <out_dir> [--events]`: the contract of each
       bounded context written — with its domain events, when asked.
    Final: one line per file written, `<alias>: <path>` — the command's own output on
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
        help="print what the service serves and where it runs, the events each bounded context hears "
        "and who hears every execution of the process",
    )
    mapped.add_argument(
        "targets", help="module:name of gateways and buses, alone or in a list"
    )
    drawn = commands.add_parser(
        "architecture",
        help="print the architecture map as JSON: the use cases, aggregates, rules, events and "
        "dependencies of each bounded context, how they meet, the patterns used and the problems",
    )
    drawn.add_argument(
        "targets", help="module:name of gateways and buses, alone or in a list"
    )
    drawn.add_argument(
        "--view",
        action="store_true",
        help="print the map read by priority — domain, use cases, events, integrations, "
        "access, surface, health —: the composition, then each bounded context",
    )
    drawn.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="with --view, JSON for an agent or Markdown for a person",
    )
    drawn.add_argument(
        "--out",
        help="with --view, write index.md/.json and <name>.md/.json into this directory",
    )
    drawn.add_argument(
        "--review",
        action="store_true",
        help="print a review prompt for an agent followed by the view",
    )
    drawn.add_argument(
        "--full",
        action="store_true",
        help="with --review, follow the prompt with the whole map instead of the view",
    )
    drawn.add_argument(
        "--bounded-context",
        help="the map, the view or the review seen from this bounded context alone",
    )
    arguments = parser.parse_args(argv)
    if arguments.command == "architecture":
        print(_architecture(arguments))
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
    for bounded_context, path in written.items():
        print(f"{bounded_context}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
