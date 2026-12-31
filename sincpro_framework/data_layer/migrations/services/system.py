"""`MigrationSystem`: the registered bounded contexts, read and checked — what the code declares
and where each store stands; it moves nothing and writes nothing.

Context: what the code declares is read from each bounded context's manifest, fresh on every
call — the files are the truth, and `revision` / `hash` rewrite them between calls; where a
store stands is asked of its engine.
"""

from collections.abc import Sequence
from pathlib import Path

from sincpro_log.logger import LoggerProxy, create_logger

from sincpro_framework.data_layer.migrations.adapters.manifest import (
    DIGESTS,
    MANIFEST,
    Manifest,
)
from sincpro_framework.data_layer.migrations.domain import exceptions
from sincpro_framework.data_layer.migrations.domain.bounded_context_migrations import (
    BoundedContextMigrations,
)
from sincpro_framework.data_layer.migrations.domain.engine import MigrationEngine
from sincpro_framework.data_layer.migrations.domain.status import (
    ChainStatus,
    MigrationStatus,
)
from sincpro_framework.data_layer.migrations.domain.step import Chain, ChainState, Step
from sincpro_framework.data_layer.migrations.services.timeline import timeline


def _linear_problems(key: str, steps: Sequence[Step]) -> list[str]:
    """Where a chain stops being one line: a step whose `parent` is not the step before it, or
    an id that repeats.

    Context: two branches that each add a step on the same head merge into a manifest with two
    children of one parent; run in that order, the second would land on a store its body
    was not written against.

        steps a(parent None), b(parent a), c(parent a)
        ->  ["billing/main is not linear at c (…): its parent is a, the step before it is b…"]
    """
    problems: list[str] = []
    seen: set[str] = set()
    parent: str | None = None
    for step in steps:
        if step.id in seen or step.parent != parent:
            problems.append(
                f"{key} is not linear at {step.id} ({step.message}): its parent is "
                f"{step.parent}, the step before it is {parent} — two branches added a step; "
                "revision one of them again on top of the other"
            )
        seen.add(step.id)
        parent = step.id
    return problems


class MigrationSystem:
    """Every registered bounded context's chains: looked up, read from the manifests and the
    stores, and checked — the part `Moves` and `Authoring` share.

        system = MigrationSystem([common_migrations, billing_migrations])
        system.status()                 where each store stands, and the timeline
        system.check()                  what CI refuses, as sentences
    """

    def __init__(self, bounded_contexts: Sequence[BoundedContextMigrations]) -> None:
        """The bounded contexts the system migrates, checked and introduced to each other.

            MigrationSystem([common_migrations, billing_migrations])
                ->  system.bounded_contexts == {"common": common_migrations, "billing": ...}
            MigrationSystem([billing_migrations, billing_migrations])
                ->  ValueError("contexts registered twice: billing")

        1. A bounded context name registered twice is refused.
        2. Two bounded contexts sharing one folder are refused — each has its own
           `meta_migration.json`.
        Final: every engine is told which others migrate beside it (`coexist`), so it can
        leave alone what they own — two Alembic engines over one database, for instance.
        """
        names = [bounded_context.name for bounded_context in bounded_contexts]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"contexts registered twice: {', '.join(repeated)}")
        folders: dict[Path, str] = {}
        for bounded_context in bounded_contexts:
            if bounded_context.folder.resolve() in folders:
                raise ValueError(
                    f"{folders[bounded_context.folder.resolve()]} and {bounded_context.name} share one folder: "
                    "each bounded context has its own meta_migration.json"
                )
            folders[bounded_context.folder.resolve()] = bounded_context.name
        self.bounded_contexts: dict[str, BoundedContextMigrations] = {
            bounded_context.name: bounded_context for bounded_context in bounded_contexts
        }
        self.logger: LoggerProxy = create_logger("migrations")
        everyone = [
            engine
            for bounded_context in bounded_contexts
            for engine in bounded_context.engines.values()
        ]
        for engine in everyone:
            engine.coexist([one for one in everyone if one is not engine])

    def bounded_context(self, name: str) -> BoundedContextMigrations:
        """The registered bounded context by its name, refused as `MigrationRefused` naming the
        registered ones when there is none — what a typo on the command line answers.
        """
        if name not in self.bounded_contexts:
            raise exceptions.MigrationRefused(
                f"no bounded context {name}: registered are {', '.join(self.bounded_contexts)}"
            )
        return self.bounded_contexts[name]

    def engine(self, step: Step) -> MigrationEngine:
        """The engine of the store a step belongs to."""
        return self.bounded_contexts[step.bounded_context].engines[step.store]

    def chain(self, bounded_context: str, store: str) -> Chain:
        """The chain of one store of one bounded context, refused when either is not
        registered."""
        return self.bounded_context(bounded_context).chain(store)

    def manifest(self, bounded_context: BoundedContextMigrations) -> Manifest:
        """A bounded context's manifest, read fresh from its folder each time — the files are the
        truth, and `revision` / `hash` rewrite them between calls.
        """
        return Manifest.read(bounded_context.folder, bounded_context.name)

    def chains(self) -> list[tuple[Chain, list[Step]]]:
        """Every chain of every bounded context — each registered store with the steps its
        manifest lists, an empty chain for a store that has no step yet.
        """
        chains: list[tuple[Chain, list[Step]]] = []
        for bounded_context in self.bounded_contexts.values():
            manifest = self.manifest(bounded_context)
            for store in bounded_context.engines:
                entry = manifest.stores.get(store)
                chains.append((bounded_context.chain(store), entry.steps if entry else []))
        return chains

    def integrity_problems(self) -> list[str]:
        """What the manifests say is wrong with the code itself — no store is read.

        1. For every bounded context's manifest: a store it lists that the code does not register.
        2. For each of its stores: an engine other than the one its steps were written for, a
           chain that is not linear, and per step a checksum of an unknown algorithm, a missing
           body or a body changed since it was hashed.
        3. A stale `sum`.
        Final: a timeline that cannot be built — a cycle, an unknown `requires`.
        """
        problems: list[str] = []
        for bounded_context in self.bounded_contexts.values():
            manifest = self.manifest(bounded_context)
            for store in sorted(set(manifest.stores) - set(bounded_context.engines)):
                problems.append(
                    f"{bounded_context.name}/{store} is in {MANIFEST} but not registered in code"
                )
            for store, entry in manifest.stores.items():
                key = f"{bounded_context.name}/{store}"
                engine = bounded_context.engines.get(store)
                if engine is not None and engine.name != entry.engine:
                    problems.append(
                        f"{key}: its steps were written for the engine {entry.engine}, and the "
                        f"code registers {engine.name}"
                    )
                problems += _linear_problems(key, entry.steps)
                for step in entry.steps:
                    body = bounded_context.folder / store / step.file
                    if step.checksum.partition(":")[0] not in DIGESTS:
                        problems.append(
                            f"{key} {step.id}: hashed with an algorithm this framework does not "
                            "know — a newer sincpro-framework wrote it"
                        )
                    elif not body.exists():
                        problems.append(f"{key} {step.id}: {step.file} is missing")
                    elif not Manifest.matches(body, step.checksum):
                        problems.append(
                            f"{key} {step.id}: {step.file} changed since it was hashed — review "
                            "it, then run hash"
                        )
            if manifest.stores and manifest.sum != manifest.computed_sum():
                problems.append(
                    f"{bounded_context.name}: the sum of {MANIFEST} is stale — run hash"
                )
        try:
            timeline([steps for _, steps in self.chains()])
        except ValueError as error:
            problems.append(str(error))
        return problems

    def edited_problems(self, statuses: dict[str, ChainStatus]) -> list[str]:
        """The steps a store applied with another body than the one this code has.

        Context: the manifest cannot tell — the body was hashed again, on a machine whose store
        had not applied it. The store remembers the checksum the step had when it ran there. One
        recorded with an algorithm this framework does not know is not compared.
        """
        problems: list[str] = []
        for key, status in statuses.items():
            bounded_context = self.bounded_contexts[status.chain.bounded_context]
            recorded = bounded_context.engines[status.chain.store].checksums(status.chain)
            edited = [
                f"{step.id} ({step.message})"
                for step in status.applied
                if recorded.get(step.id, step.checksum) != step.checksum
                and recorded[step.id].partition(":")[0] in DIGESTS
                and not Manifest.matches(status.chain.folder / step.file, recorded[step.id])
            ]
            if edited:
                problems.append(
                    f"{key}: {', '.join(edited)} was applied with another body — put its body "
                    "back and write a new step, rebuild this store, or, when it already holds "
                    f"what the step leads to, run `resolve {status.chain.bounded_context} "
                    f"{status.chain.store} --at {status.position.head}`"
                )
        return problems

    def refuse_unless_intact(self) -> None:
        """Refuses with every integrity problem at once — the code itself is wrong, so no
        store is touched.
        """
        problems = self.integrity_problems()
        if problems:
            raise exceptions.MigrationRefused("; ".join(problems))

    def status(self) -> MigrationStatus:
        """Where the whole system stands, asking each engine once where its store stands — the
        only place a store's position is read for a status; nothing is refused but a timeline
        that cannot be built (a cycle, an unknown `requires`).

        1. Every chain, and each one's status from its engine's position.
        2. The keys of every pending step.
        Final: the timeline, each step marked applied unless it is pending.
        """
        chains = self.chains()
        statuses = {
            chain.key: ChainStatus.of(
                chain,
                steps,
                self.bounded_contexts[chain.bounded_context]
                .engines[chain.store]
                .position(chain),
            )
            for chain, steps in chains
        }
        pending = {step.key for status in statuses.values() for step in status.pending}
        try:
            order = timeline([steps for _, steps in chains])
        except ValueError as error:
            raise exceptions.MigrationRefused(str(error)) from error
        return MigrationStatus(
            chains=statuses, timeline=[(step, step.key not in pending) for step in order]
        )

    def check(self) -> list[str]:
        """What CI refuses: every integrity problem, every step a store applied with another
        body, then the drift each up-to-date store's engine reports — a store behind, ahead or
        dirty is not asked, its tables are not yet where its steps lead.
        """
        problems = self.integrity_problems()
        statuses = self.status().chains
        problems += self.edited_problems(statuses)
        for key, status in statuses.items():
            if status.state == ChainState.UP_TO_DATE:
                engine = self.bounded_contexts[status.chain.bounded_context].engines[
                    status.chain.store
                ]
                problems += [f"{key}: {one}" for one in engine.drift(status.chain) or []]
        return problems
