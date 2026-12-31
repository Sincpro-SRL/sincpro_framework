"""`CleanState`: a test starts from nothing and leaves nothing — every database, every store and this
process's memory.

    clean = CleanState(databases, buses, files)
    clean.empty()       every table and every store empty
    clean.begin()       each database isolated, every store empty
    clean.end()         no row and no stored state left, in every one even when one fails
"""

import gc
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any

from sincpro_framework.context import ContextStore, StoreSection
from sincpro_framework.context.entrypoint.resolution import process_store
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.test_environment.adapters.stores import TestStore, empty_process_memory
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.databases import IsolatedDatabase

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.data_layer.object_storage import ObjectStorage, ObjectStore


def _every_one(cleanups: Iterable[Callable[[], Any]]) -> None:
    """Run every one, whichever fails: a database that is down leaves no other dirty. The error
    is raised after the last — all of them, as a group, when there are several."""
    errors: list[Exception] = []
    for cleanup in cleanups:
        try:
            cleanup()
        except Exception as error:
            errors.append(error)
    if len(errors) == 1:
        raise errors[0]
    if errors:
        raise ExceptionGroup("several databases or stores were not cleaned", errors)


def _emptied_between_tests(files: "ObjectStorage | ObjectStore") -> "ObjectStore":
    """The engine under `files`; refused when it is a bucket: what is in one may be everybody's,
    and no variable can say it is not."""
    from sincpro_framework.data_layer.object_storage import ObjectStorage
    from sincpro_framework.data_layer.object_storage.adapters.in_memory import (
        InMemoryObjectStore,
    )
    from sincpro_framework.data_layer.object_storage.adapters.local import LocalObjectStore

    store = files.store if isinstance(files, ObjectStorage) else files
    if not isinstance(store, (InMemoryObjectStore, LocalObjectStore)):
        raise exceptions.ProgrammingError(
            f"{type(store).__name__} is not emptied between tests: run them on an "
            "InMemoryObjectStore or a LocalObjectStore of their own"
        )
    return store


def _empty_files(store: "ObjectStore") -> None:
    """Every object gone — on disk with its folders, which would keep an object from being called
    as one of them."""
    from sincpro_framework.data_layer.object_storage.adapters.local import LocalObjectStore

    for key in list(store.keys("")):
        store.delete(key)
    if isinstance(store, LocalObjectStore):
        for folder in sorted(store.root.rglob("*/"), reverse=True):
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()


class CleanState:
    """What a service leaves behind, and how it is emptied."""

    def __init__(
        self,
        databases: "Sequence[IsolatedDatabase]",
        bounded_contexts: "Callable[[], Iterable[BoundedContext]]",
        files: "Sequence[ObjectStorage | ObjectStore]" = (),
    ) -> None:
        """`bounded_contexts` answers those whose stores are emptied, asked each time: a bus may
        be registered after this. `files` is the object storage of the project."""
        self.databases = databases
        self.bounded_contexts = bounded_contexts
        self.files: list[ObjectStore] = [_emptied_between_tests(one) for one in files]
        self._cannot_be_listed: set[int] = set()
        self._collection_paused = False

    def stores(self) -> list[ContextStore]:
        """Every store of the process and of the buses, per section, each once however many
        buses and sections share it."""
        bounded_contexts = list(self.bounded_contexts())
        found: list[ContextStore] = []
        for section in (None, *StoreSection):
            for store in (
                *(bounded_context.store(section) for bounded_context in bounded_contexts),
                process_store(section),
            ):
                if not any(store is known for known in found):
                    found.append(store)
        return found

    def _empty_store(self, store: ContextStore) -> None:
        """One store empty. One whose engine cannot list its keys is left as it is, and named in
        the log once: a project on Memcached still has its tests."""
        try:
            TestStore(store).empty()
        except exceptions.ProgrammingError as error:
            if id(store) not in self._cannot_be_listed:
                self._cannot_be_listed.add(id(store))
                logger.warning(f"a store is not emptied between tests: {error}")

    def _emptying_stores(self) -> list[Callable[[], Any]]:
        """What empties the memory of this process, every store of the buses, each on its own."""
        return [
            empty_process_memory,
            *(partial(self._empty_store, one) for one in self.stores()),
            *(partial(_empty_files, one) for one in self.files),
        ]

    def empty(self) -> None:
        """Every table and every store empty."""
        _every_one([*(one.empty for one in self.databases), *self._emptying_stores()])

    def _pause_collection(self) -> None:
        """Python's cyclic garbage collector off until the test ends. SQLAlchemy holds a record
        weakly and reads it again once it is collected; when that happens depends on how much
        the process allocated before, so the same test would run other SQL from one run to the
        next."""
        if gc.isenabled():
            gc.disable()
            self._collection_paused = True

    def resume_collection(self) -> None:
        """The collector as the test found it: on, unless the project had it off."""
        if self._collection_paused:
            self._collection_paused = False
            gc.enable()

    def begin(self) -> None:
        """Each database isolated and every store empty, whatever ran before left there. A start
        that fails leaves every database as it was."""
        begun: "list[IsolatedDatabase]" = []
        try:
            for database in self.databases:
                database.begin_test()
                begun.append(database)
            _every_one(self._emptying_stores())
        except Exception as error:
            try:
                _every_one(one.end_test for one in begun)
            except Exception as unwinding:
                error.add_note(f"and a database was not left as it was: {unwinding!r}")
            raise
        self._pause_collection()

    def end(self) -> None:
        """No row and no stored state left, in every database and store even when one fails."""
        _every_one([*(one.end_test for one in self.databases), *self._emptying_stores()])
