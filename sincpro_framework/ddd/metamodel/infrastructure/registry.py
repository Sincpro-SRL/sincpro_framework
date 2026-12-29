"""The compiled models of a process: one per class, compiled once, the same object afterwards.

    models.of(Sale)      compiles the first time, answers the same model after
    models.forget(Sale)  the next read compiles it again — a class whose declaration changed
    models.forget()      every model, compiled again when next read
    models.add_source(source)   a store, asked from now on what it knows of the classes it keeps
    models.facts_of(Sale)       what the store that keeps Sale knows of it — what is published

Context: a model is immutable, so readers hold it without a lock; only compiling takes one, so two
threads asking for the same class at once compile it once. What a store knows is asked when it is
published, never remembered from a reading: a process that reads nothing — an export — publishes
what the running service does.
"""

import threading
from collections.abc import Callable

from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.metamodel.domain.facts import StoreFacts
from sincpro_framework.ddd.metamodel.domain.model import Model
from sincpro_framework.ddd.metamodel.services.compiler import compiled, declaration_of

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
           compiled from the class's declaration and the fields what extends it adds
           (`_added_by`).
        Final: the model, held for every later read.
        """
        held = self._held.get(declared)
        if held is not None:
            return held
        with self._lock:
            held = self._held.get(declared)
            if held is None:
                held = compiled(declaration_of(declared), self._added_by(declared))
                self._held[declared] = held
            return held

    def _added_by(self, declared: type) -> dict[str, Model]:
        """Each field the classes that extend `declared` add, with the model of the one that adds
        it. When two add one name, the first registered: the one that is published.

            _added_by(Move)   ->  {"route": <the model of MoveDelivery>, "cufd": <MoveFiscal's>}
        """
        added: dict[str, Model] = {}
        for one in extensions.under(declared):
            for name in one.fields:
                added.setdefault(name, self.of(one.entity))
        return added

    def forget(self, *declared: type) -> None:
        """Let go of the models of `declared` — of every model when none is named; the next read
        compiles each again, and the stores are asked again. What a mapping that adds a relation
        to a class, or an extension that overlays one, calls once it changed what the class
        declares.

        Context: a class declares what the ones it extends do, and its version says what extends
        it, so the ones above and below each class named are let go with it: what is read next is
        what every model compiled again would say.
        """
        with self._lock:
            if not declared:
                self._held.clear()
            for one in declared:
                for held in tuple(self._held):
                    if issubclass(held, one) or issubclass(one, held):
                        del self._held[held]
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
