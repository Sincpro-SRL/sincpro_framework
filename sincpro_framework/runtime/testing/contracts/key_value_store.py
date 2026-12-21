"""`KeyValueStoreContract`: the behaviour every `KeyValueStore` owes, as a test class to inherit.

    class TestRedisKeyValue(KeyValueStoreContract):
        def make_store(self) -> KeyValueStore:
            return RedisKeyValue(fakeredis.FakeRedis())

pytest collects the inherited `test_*` methods; each one builds a fresh store. A store of
yours — DynamoDB, a table, a service — passes the same class, and then everything built on the
port (query caching, crons across replicas) works on it. Nothing here imports pytest.
"""

import threading
from datetime import timedelta

from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.exceptions import ProgrammingError


class KeyValueStoreContract:
    """Inherit, answer `make_store` with a new, empty store, and run with pytest."""

    racers = 16
    """How many threads race for `add` and `increment` — the atomicity half of the contract."""

    lists_keys = True
    """Whether the engine lists its keys (`keys`) — Memcached cannot; it must say so when asked."""

    def make_store(self) -> KeyValueStore:
        """Answer a new, empty store — keys from one test must not be seen by the next."""
        raise NotImplementedError("answer a new, empty store")

    def expire(self, store: KeyValueStore, seconds: float) -> None:
        """Let `seconds` pass for the store — a store with an injectable clock advances it;
        one that uses real time overrides this to sleep, or skips the expiry tests."""
        raise NotImplementedError("advance the store's clock, or sleep")

    def test_keys_lists_what_is_under_a_prefix_and_nothing_that_only_looks_alike(
        self,
    ) -> None:
        """`keys(prefix)` answers the keys that start with `prefix` — a `%`, `_`, `*` or `?` in
        it taken as itself, its case as written —, `keys()` every key; an engine that cannot list says so.
        """
        store = self.make_store()
        for key in ("cache:a", "cache:b", "drafts:a", "odd:x_y%*", "odd:xzy", "CACHE:a"):
            store.set(key, b"1")
        if not self.lists_keys:
            try:
                store.keys()
            except ProgrammingError:
                return
            raise AssertionError("an engine that lists no keys did not say so")
        if sorted(store.keys("cache:")) != ["cache:a", "cache:b"]:
            raise AssertionError(f"keys('cache:') answered {store.keys('cache:')}")
        if store.keys("odd:x_y%*") != ["odd:x_y%*"]:
            raise AssertionError(
                f"a prefix's own % _ * matched more: {store.keys('odd:x_y%*')}"
            )
        if sorted(store.keys()) != [
            "CACHE:a",
            "cache:a",
            "cache:b",
            "drafts:a",
            "odd:x_y%*",
            "odd:xzy",
        ]:
            raise AssertionError(f"keys() answered {store.keys()}")

    def test_a_value_set_is_got_back(self) -> None:
        """A value `set` is answered by `get` as the same bytes."""
        store = self.make_store()
        store.set("a", b"1")
        if store.get("a") != b"1":
            raise AssertionError("a value set was not got back")

    def test_a_missing_key_is_none(self) -> None:
        """`get` of a key never set answers `None`."""
        if self.make_store().get("missing") is not None:
            raise AssertionError("a missing key answered a value")

    def test_get_many_answers_in_the_order_asked_with_none_for_the_missing(self) -> None:
        """`get_many` answers one slot per key asked, in that order, `None` in the slot of a
        missing key."""
        store = self.make_store()
        store.set("a", b"1")
        store.set("c", b"3")
        if store.get_many(["a", "b", "c"]) != [b"1", None, b"3"]:
            raise AssertionError("get_many did not answer in order, None for the missing")

    def test_add_writes_only_when_the_key_is_absent(self) -> None:
        """`add` writes and answers `True` on a missing key; on a present one it answers
        `False` and leaves the value there."""
        store = self.make_store()
        first, second = store.add("k", b"first"), store.add("k", b"second")
        if not first or second or store.get("k") != b"first":
            raise AssertionError("add wrote over a key that was there, or refused a new one")

    def test_only_one_of_many_racing_adds_wins(self) -> None:
        """`racers` threads `add` one key at once and exactly one answers `True` — what a
        claim or a cron lock across replicas relies on."""
        store = self.make_store()
        won: list[bool] = []
        lock = threading.Lock()

        def race() -> None:
            added = store.add("claim", b"x")
            with lock:
                won.append(added)

        threads = [threading.Thread(target=race) for _ in range(self.racers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if won.count(True) != 1:
            raise AssertionError(f"{won.count(True)} racing adds won; exactly one must")

    def test_increment_starts_at_one_and_counts_every_racer(self) -> None:
        """`increment` of a missing key answers 1, and `racers` concurrent increments are all
        counted — none lost to a read-then-write."""
        store = self.make_store()
        if store.increment("fresh") != 1:
            raise AssertionError("increment of a missing key did not answer 1")
        threads = [
            threading.Thread(target=store.increment, args=("counted",))
            for _ in range(self.racers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if store.increment("counted") != self.racers + 1:
            raise AssertionError("racing increments lost a count")

    def test_a_counter_with_a_ttl_is_gone_after_it_and_one_without_keeps_its_own(
        self,
    ) -> None:
        """`increment` with a ttl counts on and expires after it; without one, the expiry the
        counter had stays. Uses `expire`."""
        store = self.make_store()
        store.increment("versioned", ttl=timedelta(seconds=1))
        if store.increment("versioned", ttl=timedelta(seconds=1)) != 2:
            raise AssertionError("a counter with a ttl did not count on")
        store.increment("versioned")
        store.increment("kept")
        self.expire(store, 1.5)
        if store.get("versioned") is not None:
            raise AssertionError("a counter outlived its ttl")
        if store.increment("kept") != 2:
            raise AssertionError("a counter without a ttl expired")

    def test_sweep_expired_drops_only_what_expired(self) -> None:
        """`sweep_expired` answers how many it deleted — 0 from an engine that expires by
        itself — and a live key, or one with no expiry, is still there. Uses `expire`."""
        store = self.make_store()
        store.set("gone", b"1", ttl=timedelta(seconds=1))
        store.set("live", b"2", ttl=timedelta(hours=1))
        store.set("kept", b"3")
        self.expire(store, 1.5)
        swept = store.sweep_expired()
        if swept not in (0, 1):
            raise AssertionError(f"one value expired, {swept} swept")
        if store.get_many(["gone", "live", "kept"]) != [None, b"2", b"3"]:
            raise AssertionError("a sweep took a live value, or kept an expired one")

    def test_touch_gives_a_live_key_a_new_expiry_and_its_value_stays(self) -> None:
        """`touch` renews a live key's expiry — or takes it away — without changing its value,
        and answers `False` for a key that is not there. Uses `expire`."""
        store = self.make_store()
        store.set("session", b"ana", ttl=timedelta(seconds=1))
        store.set("kept", b"beta", ttl=timedelta(seconds=1))
        if not store.touch("session", timedelta(seconds=30)) or not store.touch("kept", None):
            raise AssertionError("touch did not answer True for a live key")
        if store.touch("missing", timedelta(seconds=30)):
            raise AssertionError("touch answered True for a missing key")
        self.expire(store, 1.5)
        if store.get("session") != b"ana" or store.get("kept") != b"beta":
            raise AssertionError("a touched key expired, or its value changed")

    def test_delete_removes_and_tolerates_a_missing_key(self) -> None:
        """`delete` removes a key, and deleting a key that is not there does not raise."""
        store = self.make_store()
        store.set("a", b"1")
        store.delete("a")
        store.delete("never-there")
        if store.get("a") is not None:
            raise AssertionError("a deleted key answered a value")

    def test_take_answers_the_value_once_and_leaves_nothing(self) -> None:
        """`take` answers the value and removes it in one step: a second `take` and a `get`
        answer `None`, as does a `take` of a missing key."""
        store = self.make_store()
        store.set("code", b"1")
        if store.take("code") != b"1" or store.take("code") is not None:
            raise AssertionError("take did not answer the value once")
        if store.get("code") is not None or store.take("never-there") is not None:
            raise AssertionError("take left the value behind, or answered a missing key")

    def test_only_one_of_many_racing_takes_gets_the_value(self) -> None:
        """`racers` threads `take` one key at once and exactly one gets the value — a one-time
        code is spent once."""
        store = self.make_store()
        store.set("ticket", b"x")
        taken: list[bytes | None] = []
        lock = threading.Lock()

        def race() -> None:
            value = store.take("ticket")
            with lock:
                taken.append(value)

        threads = [threading.Thread(target=race) for _ in range(self.racers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if [one for one in taken if one is not None] != [b"x"]:
            raise AssertionError(f"{len([one for one in taken if one])} racing takes got it")

    def test_a_value_with_a_ttl_is_gone_after_it(self) -> None:
        """Values written by `set` or `add` with a ttl are gone once it passes — and the key
        can be added again; a value without a ttl stays. Uses `expire`."""
        store = self.make_store()
        store.set("short", b"1", ttl=timedelta(seconds=1))
        store.add("claimed", b"1", ttl=timedelta(seconds=1))
        store.set("lasting", b"1")
        self.expire(store, 1.5)
        if store.get("short") is not None or not store.add("claimed", b"2"):
            raise AssertionError("a value outlived its ttl")
        if store.get("lasting") != b"1":
            raise AssertionError("a value without a ttl expired")

    def test_replace_writes_only_over_what_was_expected(self) -> None:
        """`replace` writes only when the key holds the expected value — a compare-and-set; it
        never writes over another value nor creates a missing key."""
        store = self.make_store()
        store.set("lease", b"ana")
        if store.replace("lease", b"bo", b"carla"):
            raise AssertionError("replace wrote over a value it did not expect")
        if (
            not store.replace("lease", b"ana", b"ana-renewed")
            or store.get("lease") != b"ana-renewed"
        ):
            raise AssertionError("replace did not write over the value it expected")
        if store.replace("absent", b"ana", b"x") or store.get("absent") is not None:
            raise AssertionError("replace wrote a key that was not there")

    def test_replace_with_none_deletes_only_what_was_expected(self) -> None:
        """`replace` with `None` deletes the key only when it holds the expected value — how a
        lease is released only by its holder."""
        store = self.make_store()
        store.set("lease", b"ana")
        if store.replace("lease", b"bo", None) or store.get("lease") != b"ana":
            raise AssertionError("replace deleted a value it did not expect")
        if not store.replace("lease", b"ana", None) or store.get("lease") is not None:
            raise AssertionError("replace did not delete the value it expected")

    def test_only_one_of_many_racing_replaces_wins(self) -> None:
        """`racers` threads `replace` the same expected value at once and exactly one wins — a
        lease is renewed or taken over by one holder."""
        store = self.make_store()
        store.set("lease", b"old")
        won: list[bool] = []
        lock = threading.Lock()

        def race(number: int) -> None:
            written = store.replace("lease", b"old", f"new-{number}".encode())
            with lock:
                won.append(written)

        threads = [threading.Thread(target=race, args=(one,)) for one in range(self.racers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if won.count(True) != 1:
            raise AssertionError(f"{won.count(True)} racing replaces won")

    def test_a_replaced_value_lives_for_its_own_ttl_and_an_expired_one_is_not_replaced(
        self,
    ) -> None:
        """A value written by `replace` with a ttl expires after it, even when it had none;
        a value whose ttl passed is not there to be replaced. Uses `expire`."""
        store = self.make_store()
        store.set("lease", b"ana")
        store.replace("lease", b"ana", b"ana", ttl=timedelta(seconds=1))
        store.set("gone", b"ana", ttl=timedelta(seconds=1))
        self.expire(store, 1.5)
        if store.get("lease") is not None:
            raise AssertionError("a replaced value outlived the ttl it was given")
        if store.replace("gone", b"ana", b"ana"):
            raise AssertionError("replace wrote over a value whose time had passed")
