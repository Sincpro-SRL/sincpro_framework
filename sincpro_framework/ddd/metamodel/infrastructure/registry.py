"""The compiled models of a process: one per class, compiled once, the same object afterwards.

    models.of(Sale)      compiles the first time, answers the same model after
    models.forget(Sale)  the next read compiles it again — a class whose declaration changed
    models.forget()      every model, compiled again when next read
    models.add_source(source)   a store, asked from now on what it knows of the classes it keeps
    models.facts_of(Sale)       what the store that keeps Sale knows of it — what is published

Context: a model is immutable, so readers hold it without a lock; only compiling takes one, so two
threads asking for the same class at once compile it once. What a store knows is asked when it is
published, never remembered from a reading: a process that reads nothing — an export — publishes
what the running service does. A model compiled again with another fingerprint — an extension
installed, a relation added — is said once, in the log, naming the class and both versions: what a
client that holds the old one has to hear.
"""

import threading
from collections.abc import Callable

from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.metamodel.domain.facts import StoreFacts
from sincpro_framework.ddd.metamodel.domain.model import Model
from sincpro_framework.ddd.metamodel.services.compiler import compiled, declaration_of
from sincpro_framework.sincpro_logger import logger

type FactsSource = Callable[[type], StoreFacts | None]
"""A store, asked about a class: what it knows of it, or `None` when it does not keep it."""


class Models:
    """The models compiled in this process, by class."""

    def __init__(self) -> None:
        """Nothing compiled yet, and no store to ask."""
        self._held: dict[type, Model] = {}
        self._sources: tuple[FactsSource, ...] = ()
        self._facts: dict[type, tuple[int, StoreFacts | None]] = {}
        """What the stores answered of each class, with the revision they were asked at."""
        self._versions: dict[type, str] = {}
        self._lock = threading.RLock()
        """Taken again by the thread that holds it: compiling an entity compiles what extends it."""
        self._revision = 0
        """Grows each time a model is let go or a store is added — what a reader that keeps
        something rendered from the models (`contract_of`) checks."""

    @property
    def revision(self) -> int:
        """How many times what the models say has changed: a model let go, a store added. Equal
        to what it was when something was rendered from them, that rendering still holds."""
        return self._revision

    def of(self, declared: type) -> Model:
        """The model of `declared`, compiled the first time it is asked for.

        1. A model already held is answered, with no lock.
        2. Otherwise, under the lock, asked again — another thread may have compiled it — and
           compiled from the class's declaration and the models of what extends it, each of them
           held too.
        3. A class compiled before under another fingerprint changed: said once, with both
           versions.
        Final: the model, held for every later read.
        """
        held = self._held.get(declared)
        if held is not None:
            return held
        with self._lock:
            held = self._held.get(declared)
            if held is None:
                held = compiled(
                    declaration_of(declared),
                    [self.of(one.entity) for one in extensions.under(declared)],
                )
                self._held[declared] = held
                before = self._versions.get(declared)
                if before is not None and before != held.fingerprint:
                    logger.info(
                        f"metamodel: {held.name} changed, version {before[:12]} -> "
                        f"{held.fingerprint[:12]}"
                    )
                self._versions[declared] = held.fingerprint
            return held

    def forget(self, *declared: type) -> None:
        """Let go of the models of `declared`, and of what each of them extends — its version says
        what extends it —, or of every model when none is named; the next read compiles each
        again, and the stores are asked again. What a mapping that adds a relation to a class, or
        an extension that overlays one, calls once it changed what the class declares."""
        with self._lock:
            if not declared:
                self._held.clear()
            for one in declared:
                for extended in one.__mro__:
                    self._held.pop(extended, None)
            self._revision += 1

    def add_source(self, source: FactsSource) -> None:
        """Ask `source` too what it knows of a class, before the stores added until now; adding
        the same one again changes nothing."""
        with self._lock:
            if source not in self._sources:
                self._sources = (source, *self._sources)
                self._revision += 1

    def facts_of(self, declared: type) -> StoreFacts | None:
        """What the store that keeps `declared` knows of it — the first one that answers —, asked
        once until a model is let go; `None` when no store keeps it."""
        revision = self._revision
        held = self._facts.get(declared)
        if held is not None and held[0] == revision:
            return held[1]
        answers = (source(declared) for source in self._sources)
        facts = next((one for one in answers if one is not None), None)
        self._facts[declared] = (revision, facts)
        return facts


models: Models = Models()
"""The models of this process."""
