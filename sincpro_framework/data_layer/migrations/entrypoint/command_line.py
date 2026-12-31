"""The command line a project exposes from its composition root, for its Makefile:

    # entrypoints/migrations.py
    if __name__ == "__main__":
        raise SystemExit(command_line(migrations))

    migrate:      python -m myapp.entrypoints.migrations upgrade
    db-plan:      python -m myapp.entrypoints.migrations upgrade --plan
    db-status:    python -m myapp.entrypoints.migrations status
    db-revision:  python -m myapp.entrypoints.migrations revision $(ctx) $(store) -m "$(m)"
    db-down:      python -m myapp.entrypoints.migrations downgrade --to $(to)
    db-check:     python -m myapp.entrypoints.migrations check
    db-adopt:     python -m myapp.entrypoints.migrations adopt $(ctx) $(store)

A service with stores of each tenant's own — a database per tenant — passes them as `tenants`,
and `status` and `upgrade` reach them by name or all at once:

    raise SystemExit(command_line(migrations, tenants=tenancy.migrations(migrations_of)))

    migrate-tenants:  python -m myapp.entrypoints.migrations upgrade --every-tenant --concurrency 4
    tenant-status:    python -m myapp.entrypoints.migrations status --tenant $(tenant)

Context: exit code 0 when it did what was asked, 1 when it refused, a step failed, a tenant
stopped or `check` found a problem — so `make` stops there. What it did goes to stdout; why it
stopped, to stderr.
"""

import argparse
import sys
from collections.abc import Sequence

from sincpro_framework.data_layer.migrations.domain import exceptions
from sincpro_framework.data_layer.migrations.domain.status import MigrationStatus
from sincpro_framework.data_layer.migrations.domain.step import Step
from sincpro_framework.data_layer.migrations.domain.tenant_migrations import (
    TenantMigration,
    TenantMigrations,
)
from sincpro_framework.data_layer.migrations.entrypoint.orchestrator import Migrations


def _tenant_arguments(command: argparse.ArgumentParser) -> None:
    """`--tenant` (once per tenant) or `--every-tenant`: the command reaches the stores of
    those tenants instead of the system's own."""
    reached = command.add_mutually_exclusive_group()
    reached.add_argument(
        "--tenant", action="append", help="a tenant whose own stores it reaches; repeatable"
    )
    reached.add_argument(
        "--every-tenant", action="store_true", help="the own stores of every active tenant"
    )


def _parser() -> argparse.ArgumentParser:
    """The command line's grammar: one subcommand per operation of `Migrations`, `upgrade` and
    `downgrade` with `--plan` to say what would run without running it; `status` and `upgrade`
    with `--tenant` / `--every-tenant` for each tenant's own stores.
    """
    parser = argparse.ArgumentParser(
        description="Migrate every bounded context and store, in order."
    )
    parser.set_defaults(tenant=None, every_tenant=False, plan=False)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="where every store stands, and the timeline")
    _tenant_arguments(status)
    upgrade = commands.add_parser("upgrade", help="apply pending steps, in timeline order")
    upgrade.add_argument("--to", help="stop after this step id")
    upgrade.add_argument(
        "--plan", action="store_true", help="say what would run; run nothing"
    )
    upgrade.add_argument(
        "--concurrency", type=int, default=1, help="tenants migrated at once"
    )
    _tenant_arguments(upgrade)
    downgrade = commands.add_parser("downgrade", help="put the whole system back to a step")
    downgrade.add_argument("--to", required=True, help="a step id, or 'base' for nothing")
    downgrade.add_argument(
        "--plan", action="store_true", help="say what would run; run nothing"
    )
    revision = commands.add_parser("revision", help="a new step at the end of a chain")
    revision.add_argument("bounded_context")
    revision.add_argument("store")
    revision.add_argument("-m", "--message", required=True)
    revision.add_argument(
        "--requires", nargs="*", default=[], help="bounded_context/store/id of each"
    )
    revision.add_argument("--irreversible", action="store_true")
    commands.add_parser("check", help="for CI: sums, linear chains, requires, drift")
    hashing = commands.add_parser(
        "hash", help="checksum every step body again, after reviewing an edit"
    )
    hashing.add_argument(
        "--offline",
        action="store_true",
        help="ask no store what it applied — before a first release; rebuild what applied it",
    )
    resolve = commands.add_parser("resolve", help="record where a dirty store really stands")
    resolve.add_argument("bounded_context")
    resolve.add_argument("store")
    resolve.add_argument("--at", help="the step it stands on; left out for none")
    adopt = commands.add_parser(
        "adopt", help="record a store that already has its tables on its last step"
    )
    adopt.add_argument("bounded_context")
    adopt.add_argument("store")
    return parser


def _print_status(status: MigrationStatus, indent: str = "") -> None:
    """Where every store stands, then the timeline with a mark per step: `✔` applied, `·`
    pending — under its tenant, `indent` in.

        billing/main                     behind      head=0192a1…
          ✔ 0192a1…  billing/main             baseline
          · 0192b7…  billing/main             add due_date
    """
    for key, chain in status.chains.items():
        print(f"{indent}{key:<32} {chain.state.value:<11} head={chain.position.head or '-'}")
    for step, applied in status.timeline:
        mark = "✔" if applied else "·"
        print(f"{indent}  {mark} {step.id}  {step.chain_key:<24} {step.message}")


def _print_plan(migrations: Migrations, steps: Sequence[Step]) -> None:
    """What `upgrade --plan` would do: how many steps, then each in the order it would run with
    what to look at in its body.

        would apply 1 step(s)
          0192b7…  billing/main             total is amount
            ! drops column invoice.total with everything it holds
    """
    print(f"would apply {len(steps)} step(s)")
    for step in steps:
        print(f"  {step.id}  {step.chain_key:<24} {step.message}")
        for warning in migrations.warnings(step):
            print(f"    ! {warning}")


def _dispatch_tenants(tenants: TenantMigrations, arguments: argparse.Namespace) -> int:
    """`status` or `upgrade` of the tenants the arguments name — every active one with
    `--every-tenant` —, each tenant's answer printed as it came: 1 when any of them stopped.

        acme        applied 2 step(s)
        globex      billing/main is dirty: … (stderr)
    """
    named = None if arguments.every_tenant else arguments.tenant
    answered: dict[str, TenantMigration]
    if arguments.command == "status":
        answered = tenants.status(named)
    else:
        answered = tenants.upgrade(arguments.to, named, arguments.concurrency)
    for one in answered.values():
        if one.failure is not None:
            print(f"{one.tenant:<24} {one.failure}", file=sys.stderr)
        elif one.status is not None:
            print(one.tenant)
            _print_status(one.status, "  ")
        else:
            print(f"{one.tenant:<24} applied {len(one.applied)} step(s)")
    return 1 if any(one.failure is not None for one in answered.values()) else 0


def _dispatch(migrations: Migrations, arguments: argparse.Namespace) -> int:
    """Run the subcommand the arguments name and answer its exit code — 0, except `check` that
    answers 1 when it found a problem. A refusal or a failed step raises, and `command_line`
    turns it into 1.
    """
    if arguments.command == "status":
        _print_status(migrations.status())
    elif arguments.command == "upgrade" and arguments.plan:
        _print_plan(migrations, migrations.upgrade_plan(to=arguments.to))
    elif arguments.command == "upgrade":
        applied = migrations.upgrade(to=arguments.to)
        print(f"applied {len(applied)} step(s)")
    elif arguments.command == "downgrade" and arguments.plan:
        to_revert = migrations.downgrade_plan(to=arguments.to)
        print(f"would revert {len(to_revert)} step(s)")
        for step in to_revert:
            print(f"  {step.id}  {step.chain_key:<24} {step.message}")
    elif arguments.command == "downgrade":
        reverted = migrations.downgrade(to=arguments.to)
        print(f"reverted {len(reverted)} step(s)")
    elif arguments.command == "revision":
        step = migrations.revision(
            arguments.bounded_context,
            arguments.store,
            arguments.message,
            arguments.requires,
            arguments.irreversible,
        )
        print(f"{step.key}  {step.file}")
        for warning in migrations.warnings(step):
            print(f"! {warning}", file=sys.stderr)
    elif arguments.command == "check":
        problems = migrations.check()
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    elif arguments.command == "hash":
        changed = migrations.hash(arguments.offline)
        for key in changed:
            print(f"hashed {key}")
        if not changed:
            print("every checksum already matched")
        elif arguments.offline:
            print("a store that applied these steps holds their old body: rebuild it")
    elif arguments.command == "resolve":
        migrations.resolve(arguments.bounded_context, arguments.store, arguments.at)
    elif arguments.command == "adopt":
        step = migrations.adopt(arguments.bounded_context, arguments.store)
        print(f"adopted {step.key} ({step.message})")
    return 0


def command_line(
    migrations: Migrations,
    argv: Sequence[str] | None = None,
    tenants: TenantMigrations | None = None,
) -> int:
    """Run one command — `status`, `upgrade`, `downgrade`, `revision`, `check`, `hash`,
    `resolve`, `adopt` — and answer the exit code. `argv` defaults to the process's arguments;
    `tenants` are each tenant's own stores, which `status` and `upgrade` reach with `--tenant`
    or `--every-tenant`.

        command_line(migrations, ["upgrade"])            ->  0, "applied 2 step(s)" on stdout
        command_line(migrations, ["upgrade", "--plan"])  ->  0, "would apply 2 step(s)"
        command_line(migrations, ["check"])              ->  1 when a problem was found
        command_line(migrations, ["hash", "--offline"])  ->  0, no store asked
        command_line(migrations, ["downgrade", "--to", "base"])
            ->  1 when refused, the reason on stderr
        command_line(migrations, ["upgrade", "--every-tenant"], tenants=...)
            ->  1 when a tenant stopped, each tenant's line on stdout or stderr

    A refusal or a failed step is printed and answered as 1; anything else raises as it is —
    arguments argparse cannot read exit with its own code, 2: a tenant named with no `tenants`
    to reach it, or `--plan` for tenants — `status` lists what each one would apply.
    """
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.tenant or arguments.every_tenant:
        if tenants is None:
            parser.error(
                "this command line reaches no tenant's stores — "
                "command_line(migrations, tenants=tenancy.migrations(migrations_of))"
            )
        if arguments.plan:
            parser.error(
                "--plan reads one system: `status --every-tenant` lists what each would apply"
            )
        return _dispatch_tenants(tenants, arguments)
    try:
        return _dispatch(migrations, arguments)
    except (exceptions.MigrationRefused, exceptions.MigrationFailed) as error:
        print(error, file=sys.stderr)
        return 1
