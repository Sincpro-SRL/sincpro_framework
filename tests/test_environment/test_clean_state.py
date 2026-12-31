"""What a test leaves behind, and how it goes: stores read and emptied the same on every engine, no
cache nor idempotent run that answers the next test, databases and files that end as they began.
"""

import gc
from datetime import timedelta

import fakeredis
import pytest
from sqlalchemy import Column, MetaData, String, Table, insert, select

from sincpro_framework import BoundedContext
from sincpro_framework.context import ContextStore
from sincpro_framework.context.adapters.stores import InMemoryContexts, KeyValueContexts
from sincpro_framework.data_layer.caching import CachePolicy, IdempotencyPolicy
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.data_layer.caching.services.idempotency import Idempotency
from sincpro_framework.data_layer.object_storage import ObjectStorage
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore
from sincpro_framework.data_layer.object_storage.adapters.local import LocalObjectStore
from sincpro_framework.data_layer.object_storage.adapters.s3_compatible import (
    S3CompatibleObjectStore,
)
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.memcached import MemcachedKeyValue
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import Isolation
from sincpro_framework.test_environment.adapters.database import TestDatabase
from sincpro_framework.test_environment.adapters.stores import (
    TestStore,
    empty_process_memory,
)
from sincpro_framework.test_environment.domain.writing_statements import writing_statement
from sincpro_framework.test_environment.services.clean_state import CleanState


def _redis_contexts() -> ContextStore:
    return KeyValueContexts(RedisKeyValue(fakeredis.FakeRedis()))


@pytest.mark.parametrize("new_store", [InMemoryContexts, _redis_contexts])
def test_what_a_store_holds_reads_the_same_on_any_engine_and_empties_whole(new_store):
    store = new_store()
    store.save("tenant:acme", {"lang": "es"})
    store.save_entry("SINCPRO_ENTITY_DRAFT_CONTEXT:user=ana:billing.Invoice", {"total": 8}, 0)
    store.key_value_store().set("cache:rates:USD", b'{"rate": 6.96}')

    assert TestStore(store).contents() == {
        "tenant:acme": {"lang": "es"},
        "SINCPRO_ENTITY_DRAFT_CONTEXT:user=ana:billing.Invoice": {"total": 8},
        "cache:rates:USD": {"rate": 6.96},
    }
    TestStore(store).empty()
    assert TestStore(store).contents() == {}


@pytest.mark.parametrize("new_store", [InMemoryContexts, _redis_contexts])
def test_changing_what_a_store_was_read_to_hold_does_not_change_the_store(new_store):
    store = new_store()
    store.save("tenant:acme", {"langs": ["es"]})
    store.save_entry("DRAFT:invoice", {"lines": [1]}, 0)

    contents = TestStore(store).contents()
    contents["tenant:acme"]["langs"].append("en")
    contents["DRAFT:invoice"]["lines"].append(2)

    assert TestStore(store).contents() == {
        "tenant:acme": {"langs": ["es"]},
        "DRAFT:invoice": {"lines": [1]},
    }


def test_a_store_offers_nothing_that_empties_it():
    """Emptying is the testing layer's: a use case holding a store finds no such method."""
    for store in (InMemoryContexts(), _redis_contexts(), InMemoryKeyValue()):
        assert not hasattr(store, "empty")
        assert not hasattr(store, "contents")


def clean_state(databases=(), store: ContextStore | None = None, files=()) -> CleanState:
    """Of an application whose one bounded context stands on `store`, when one is given."""
    contexts = []
    if store is not None:
        contexts.append(BoundedContext("payments", log_after_execution=False))
        contexts[0].store_context_in(store)
    return CleanState(databases, lambda: contexts, files)


def _of_the_process() -> tuple[Cache, ContextStore | None]:
    return Cache(), None


def _with_its_own_store() -> tuple[Cache, ContextStore | None]:
    return Cache(InMemoryKeyValue()), None


def _with_a_shared_store() -> tuple[Cache, ContextStore | None]:
    shared = _redis_contexts()
    return Cache(shared.key_value_store()), shared


@pytest.mark.parametrize("policy", [CachePolicy(), CachePolicy(near=timedelta(minutes=5))])
@pytest.mark.parametrize(
    "new_cache", [_of_the_process, _with_its_own_store, _with_a_shared_store]
)
def test_no_cache_answers_a_test_with_what_another_one_cached(new_cache, policy):
    cache, shared = new_cache()
    clean = clean_state(store=shared)
    answers = []
    for value in ("first", "second"):
        clean.begin()
        answers.append(cache.get_or_compute("USD", lambda: value, policy, JsonCodec(str)))
        clean.end()
        clean.resume_collection()

    assert answers == ["first", "second"]


def test_no_idempotent_run_is_replayed_in_the_next_test():
    receipts = Idempotency(InMemoryKeyValue(), namespace="receipts")
    policy = IdempotencyPolicy(expires_after=timedelta(minutes=2))
    issued = []
    for number in (1, 2):
        issued.append(receipts.run("P-1", lambda: number, policy, JsonCodec(int)))
        clean_state().end()

    assert issued == [1, 2]


def test_a_project_whose_store_cannot_be_listed_still_has_its_tests():
    pymemcache_test = pytest.importorskip("pymemcache.test.utils")
    store = MemcachedKeyValue(pymemcache_test.MockMemcacheClient())
    store.set("cache:USD", b"6.96")

    clean_state(store=KeyValueContexts(store)).empty()

    assert store.get("cache:USD") == b"6.96"
    with pytest.raises(ProgrammingError, match="cannot list its keys"):
        TestStore(store).contents()


class DatabaseDown(TestDatabase):
    """A database that fails where it is told to, beside others that do not."""

    def __init__(self, failing: str = "") -> None:
        self.failing = failing
        self.asked: list[str] = []

    def _asked(self, what: str) -> None:
        self.asked.append(what)
        if what == self.failing:
            raise ConnectionError("the database is down")

    def begin_test(self) -> None:
        self._asked("begin")

    def end_test(self) -> None:
        self._asked("end")


def test_a_database_that_cannot_be_cleaned_leaves_no_other_and_no_store_dirty():
    down, up, contexts = DatabaseDown("end"), DatabaseDown(), InMemoryContexts()
    contexts.save("tenant:acme", {"lang": "es"})

    with pytest.raises(ConnectionError, match="the database is down"):
        clean_state([down, up], contexts).end()

    assert up.asked == ["end"]
    assert TestStore(contexts).contents() == {}


def test_a_test_that_cannot_start_leaves_the_databases_it_began_as_they_were():
    up, down = DatabaseDown(), DatabaseDown("begin")

    with pytest.raises(ConnectionError, match="the database is down"):
        clean_state([up, down]).begin()

    assert up.asked == ["begin", "end"]


def test_rolled_back_a_commit_is_seen_inside_the_test_and_gone_after(tmp_path):
    metadata = MetaData()
    members = Table("members", metadata, Column("name", String, primary_key=True))
    database = Database(f"sqlite:///{tmp_path / 'members.sqlite3'}")
    tested = TestDatabase(database, metadata, Isolation.ROLLBACK)
    tested.prepare()

    tested.begin_test()
    with database.session() as session:
        session.execute(insert(members).values(name="María"))
    inside = tested.contents()
    tested.end_test()

    assert inside == {"members": [{"name": "María"}]}
    with database.engine.connect() as connection:
        assert connection.execute(select(members)).all() == []


def test_files_are_gone_between_tests_and_a_bucket_is_never_emptied(tmp_path):
    on_disk, in_memory = LocalObjectStore(tmp_path / "files"), InMemoryObjectStore()
    for store in (on_disk, in_memory):
        ObjectStorage(store).put("proofs/one.txt", b"paid")

    clean_state(files=[ObjectStorage(on_disk), in_memory]).empty()

    assert [*on_disk.keys(""), *in_memory.keys("")] == []
    ObjectStorage(on_disk).put("proofs", b"no folder is left in its place")
    with pytest.raises(ProgrammingError, match="S3CompatibleObjectStore is not emptied"):
        clean_state(files=[S3CompatibleObjectStore("proofs", client=object())])


def test_python_collects_nothing_during_a_test_so_that_it_always_runs_the_same_sql():
    """SQLAlchemy reads again a record that was collected; the collector is left as it was found."""
    clean = clean_state()
    assert gc.isenabled()

    clean.begin()
    during = gc.isenabled()
    clean.resume_collection()

    assert (during, gc.isenabled()) == (False, True)


def test_nothing_is_emptied_where_no_test_target_is_declared(monkeypatch, tmp_path):
    contexts = InMemoryContexts()
    contexts.save("tenant:acme", {"lang": "es"})
    database = Database(f"sqlite:///{tmp_path / 'members.sqlite3'}")
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "production")

    for emptying in (
        TestStore(contexts).empty,
        TestDatabase(database, MetaData()).empty,
        empty_process_memory,
    ):
        with pytest.raises(ProgrammingError, match="Production is never one"):
            emptying()
    assert contexts.load("tenant:acme") == {"lang": "es"}


@pytest.mark.parametrize(
    ("statement", "writes", "on_stock"),
    [
        ("UPDATE stock SET value = 2", True, True),
        ('INSERT INTO "public"."stock" (id) VALUES (1)', True, True),
        ("/* billing */ -- a note\nDELETE FROM stock", True, True),
        ("WITH chosen AS (SELECT 1) UPDATE stock SET value = 2", True, True),
        ("WITH gone AS (DELETE FROM stock RETURNING id) SELECT * FROM gone", True, True),
        ("INSERT INTO stock_move (id) VALUES (1)", True, False),
        ('UPDATE "stock moves" SET value = 2', True, False),
        ("WITH chosen AS (SELECT 1) SELECT * FROM stock FOR UPDATE", False, False),
        ("SELECT * FROM stock", False, False),
    ],
)
def test_a_statement_that_writes_is_known_however_it_starts(statement, writes, on_stock):
    assert bool(writing_statement().match(statement)) is writes
    assert bool(writing_statement("stock").match(statement)) is on_stock
