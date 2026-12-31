"""`Authoring`: what writes the manifests — a new step at the end of a chain, and every
checksum taken again."""

from collections.abc import Sequence

from sincpro_framework.data_layer.migrations.adapters.manifest import Manifest, StoreSteps
from sincpro_framework.data_layer.migrations.domain import exceptions
from sincpro_framework.data_layer.migrations.domain.bounded_context_migrations import (
    BoundedContextMigrations,
)
from sincpro_framework.data_layer.migrations.domain.step import Step
from sincpro_framework.data_layer.migrations.infrastructure.step_ids import StepIds
from sincpro_framework.data_layer.migrations.services.system import MigrationSystem


class Authoring:
    """Writes steps into the system's manifests: `revision` adds one, `hash` checksums them
    all again.

        authoring = Authoring(system)
        authoring.revision("chat", "main", "add read_at")   ->  Step(id="0192…c2", ...)

    Context: it owns the `StepIds` its new steps take their ids from, so the steps it writes
    sort in the order it wrote them.
    """

    def __init__(self, system: MigrationSystem) -> None:
        """The system whose manifests it writes, and a fresh id generator."""
        self.system = system
        self.step_ids: StepIds = StepIds()

    def revision(
        self,
        bounded_context: str,
        store: str,
        message: str,
        requires: Sequence[str] = (),
        irreversible: bool = False,
    ) -> Step:
        """A new step at the end of the chain: its engine writes the body, the bounded context's
        manifest records it.

        1. The bounded context, its chain and the store's engine — refused when not registered.
        2. Each key in `requires` must be a step some chain already has.
        3. The bounded context's manifest read fresh — the store's entry created when it has none.
        4. A draft step: a new UUIDv7 id, the last step of the chain as its parent.
        5. The engine writes the body (`scaffold`); the step takes the body's path, relative
           to the chain's folder, and its checksum.
        Final: the step appended to the manifest, the manifest written, the step answered.
        """
        registry = self.system.bounded_context(bounded_context)
        chain = registry.chain(store)
        engine = registry.engines[store]
        known = {step.key for _, steps in self.system.chains() for step in steps}
        unknown = [key for key in requires if key not in known]
        if unknown:
            raise exceptions.MigrationRefused(
                f"requires {', '.join(unknown)}, which no chain has"
            )
        manifest = self.system.manifest(registry)
        entry = manifest.stores.setdefault(store, StoreSteps(engine=engine.name, steps=[]))
        parent = entry.steps[-1].id if entry.steps else None
        draft = Step(
            id=self.step_ids.new(),
            bounded_context=bounded_context,
            store=store,
            parent=parent,
            message=message,
            file="",
            checksum="",
            requires=tuple(requires),
            irreversible=irreversible,
        )
        body = engine.scaffold(chain, draft)
        step = draft.model_copy(
            update={
                "file": body.relative_to(chain.folder).as_posix(),
                "checksum": Manifest.checksum(body),
            }
        )
        entry.steps.append(step)
        manifest.write(registry.folder)
        self.system.logger.info(f"revision {step.key} ({message}) at {step.file}")
        return step

    def hash(self, offline: bool = False) -> list[str]:
        """Checksum every step body again and rewrite each manifest, answering the steps whose
        body changed.

        Context: the stores asked are the ones the settings point to — on a developer's
        machine, a working copy. `offline` asks none: before a first release, folding a change
        into a step is the intended workflow, and a store that applied the old body is rebuilt.

        1. The steps applied in the stores, from `status` — none asked when `offline`.
        2. For every bounded context's manifest, read fresh, and each of its stores:
           2.1 a step whose body no longer matches its checksum is one that changed;
           2.2 every step takes the checksum of its body now, with the current algorithm.
        3. Refused, writing nothing, when a step that changed is applied.
        Final: every manifest written — its `sum` recomputed — and the changed steps answered.
        """
        applied = (
            set()
            if offline
            else {
                step.key for step, is_applied in self.system.status().timeline if is_applied
            }
        )
        manifests: list[tuple[BoundedContextMigrations, Manifest]] = []
        changed: list[str] = []
        for bounded_context in self.system.bounded_contexts.values():
            manifest = self.system.manifest(bounded_context)
            for store, entry in manifest.stores.items():
                bodies = [bounded_context.folder / store / step.file for step in entry.steps]
                changed += [
                    step.key
                    for step, body in zip(entry.steps, bodies)
                    if not Manifest.matches(body, step.checksum)
                ]
                entry.steps = [
                    step.model_copy(update={"checksum": Manifest.checksum(body)})
                    for step, body in zip(entry.steps, bodies)
                ]
            manifests.append((bounded_context, manifest))
        edited = [key for key in changed if key in applied]
        if edited:
            raise exceptions.MigrationRefused(
                f"{', '.join(edited)} changed, and is already applied — revert the edit and write "
                "a new step instead; before a first release, hash --offline takes the edit and "
                "every store that applied it is rebuilt"
            )
        for bounded_context, manifest in manifests:
            manifest.write(bounded_context.folder)
        return changed
