"""The contract suites a caching strategy of a project's passes — the same the built-ins pass.

    class TestMyCodec(CodecContract):
        def make_codec(self): return MsgpackCodec(Contract)
        def samples(self): return [Contract(name="acme", version="v1")]

    class TestMyFreshness(FreshnessContract):
        def make_freshness(self): return BusinessHours(ttl=timedelta(minutes=5))

Context: a `Cache` trusts its strategies blindly — a codec that does not round-trip serves a
different value than it cached, a freshness that answers a `stale_until` before `fresh_until`
serves nothing it computed. Each suite is the contract of its port written as tests: inherit one,
answer its factory, and run it with pytest. Pytest-free, like `KeyValueStoreContract`: a failure is an
`AssertionError`.
"""

from typing import Any

from sincpro_framework.data_layer.caching import NEVER, Codec, Freshness

MOMENTS = (0.0, 1_000.0, 1_790_000_000.5)
ROLLS = (0.0, 0.25, 0.5, 0.999999)


class CodecContract:
    """Inherit, answer `make_codec` and `samples`, and run with pytest."""

    def make_codec(self) -> Codec[Any]:
        """Answer the codec under test — a new one on each call; two of them must agree."""
        raise NotImplementedError("answer the codec under test")

    def samples(self) -> list[Any]:
        """Answer values of the shape the codec encodes — edge cases included (empty, nested,
        unicode), since every one must round-trip."""
        raise NotImplementedError("answer values of the shape the codec encodes")

    def foreign_bytes(self) -> list[bytes]:
        """Bytes that are not this shape — what another deploy, or a torn write, left."""
        return [b"", b"\xff\xfe\x00 not this shape"]

    def make_other_codec(self) -> Codec[Any] | None:
        """A codec of another shape, whose `schema` must differ — `None` skips that test."""
        return None

    def test_what_it_encodes_it_decodes_back(self) -> None:
        """Every sample decodes back equal to what was encoded — the cache serves what it
        cached."""
        codec = self.make_codec()
        for value in self.samples():
            if codec.decode(codec.encode(value)) != value:
                raise AssertionError(f"{value!r} did not round-trip")

    def test_it_encodes_to_bytes(self) -> None:
        """`encode` answers `bytes` for every sample — what every key-value store takes."""
        codec = self.make_codec()
        for value in self.samples():
            if not isinstance(codec.encode(value), bytes):
                raise AssertionError("encode did not answer bytes")

    def test_bytes_of_another_shape_raise(self) -> None:
        """The cache counts a raise as a miss; a value decoded half-right reaches the caller.

            codec.decode(b"") raises ValueError                  ->  passes
            codec.decode(b"\\xff\\xfe\\x00 not this shape") -> {}
                ->  AssertionError("b'\\xff\\xfe…' decoded to {} instead of raising")

        Every one of `foreign_bytes()` must raise — any exception counts.
        """
        codec = self.make_codec()
        for raw in self.foreign_bytes():
            try:
                decoded = codec.decode(raw)
            except Exception:
                continue
            raise AssertionError(f"{raw!r} decoded to {decoded!r} instead of raising")

    def test_its_schema_is_the_same_for_the_same_shape(self) -> None:
        """The schema is part of the key: one that changed per instance would miss every time."""
        first, second = self.make_codec().schema, self.make_codec().schema
        if not first or first != second:
            raise AssertionError(
                "schema is empty, or differs between two codecs of one shape"
            )

    def test_another_shape_has_another_schema(self) -> None:
        """A codec of another shape has another `schema`, so values cached by a deploy of the
        old shape are never decoded as the new one — skipped when `make_other_codec` is
        `None`.

            MsgpackCodec(Tenant).schema, MsgpackCodec(Invoice).schema  differ  ->  passes
            the same schema for both    ->  AssertionError("two shapes share a schema: …")

        Only the two schemas are compared; nothing is encoded.
        """
        other = self.make_other_codec()
        if other is None:
            return
        if other.schema == self.make_codec().schema:
            raise AssertionError("two shapes share a schema: a deploy would read the old one")


class FreshnessContract:
    """Inherit, answer `make_freshness`, and run with pytest."""

    def make_freshness(self) -> Freshness:
        """Answer the freshness under test — a new one on each call; two must agree."""
        raise NotImplementedError("answer the freshness under test")

    def test_a_value_is_fresh_from_the_moment_it_is_kept(self) -> None:
        """`fresh_until(now, roll)` is never before `now`, for every moment and roll tried.

            TimeToLive(ttl=timedelta(minutes=5)).fresh_until(1_000.0, 0.5)  ->  1_300.0
            a freshness answering 999.0 for that   ->  AssertionError("fresh_until(1000.0,
                                                       0.5) is before now")

        Tried over `MOMENTS` × `ROLLS`: twelve pairs.
        """
        freshness = self.make_freshness()
        for now in MOMENTS:
            for roll in ROLLS:
                if freshness.fresh_until(now, roll) < now:
                    raise AssertionError(f"fresh_until({now}, {roll}) is before now")

    def test_stale_until_is_never_before_fresh_until(self) -> None:
        """`stale_until(fresh_until)` is never before `fresh_until` — the stale window may be
        empty, never negative.

            fresh_until 1_300.0, stale_until 1_300.0   ->  passes, no stale window
            fresh_until 1_300.0, stale_until 1_360.0   ->  passes, a minute served stale
            fresh_until 1_300.0, stale_until 1_200.0   ->  AssertionError

        Each `fresh_until` comes from the freshness itself, over `MOMENTS` × `ROLLS`.
        """
        freshness = self.make_freshness()
        for now in MOMENTS:
            for roll in ROLLS:
                fresh_until = freshness.fresh_until(now, roll)
                if freshness.stale_until(fresh_until) < fresh_until:
                    raise AssertionError("stale_until is before fresh_until")

    def test_the_same_arguments_answer_the_same(self) -> None:
        """Pure: the cache replays a moment, and a test fixes the roll.

            one.fresh_until(1_000.0, 0.25) == other.fresh_until(1_000.0, 0.25)
                == one.fresh_until(1_000.0, 0.25)   ->  passes
            a freshness reading the clock inside, or a random jitter of its own
                ->  AssertionError("fresh_until answered differently for one moment")

        Two instances and two calls must agree on `fresh_until`, `stale_until` and `on_hit`,
        for every moment and roll tried.
        """
        one, other = self.make_freshness(), self.make_freshness()
        for now in MOMENTS:
            for roll in ROLLS:
                fresh_until = one.fresh_until(now, roll)
                if fresh_until != other.fresh_until(
                    now, roll
                ) or fresh_until != one.fresh_until(now, roll):
                    raise AssertionError("fresh_until answered differently for one moment")
                if one.stale_until(fresh_until) != other.stale_until(fresh_until):
                    raise AssertionError("stale_until answered differently for one moment")
                if one.on_hit(now, fresh_until, now, roll) != other.on_hit(
                    now, fresh_until, now, roll
                ):
                    raise AssertionError("on_hit answered differently for one moment")

    def test_a_hit_never_shortens_a_value_or_renews_it_into_the_past(self) -> None:
        """`on_hit` answers `None` (no renewal) or a deadline at or after both the current
        `fresh_until` and the moment of the hit.

            on_hit(born=1_000.0, fresh_until=1_300.0, now=1_060.0, 0.5) -> None    ->  passes
            ... -> 1_360.0, a sliding renewal                                  ->  passes
            ... -> 1_200.0, shorter than it was                         ->  AssertionError

        Hits come 0, 1 and 60 seconds after each moment of `MOMENTS`, at roll 0.5.
        """
        freshness = self.make_freshness()
        for born in MOMENTS:
            fresh_until = freshness.fresh_until(born, 0.5)
            for elapsed in (0.0, 1.0, 60.0):
                now = born + elapsed
                renewed = freshness.on_hit(born, fresh_until, now, 0.5)
                if renewed is not None and (renewed < fresh_until or renewed < now):
                    raise AssertionError(f"on_hit at {now} answered {renewed}")

    def test_a_value_that_never_expires_is_never_recomputed_early(self) -> None:
        """`recompute_early` answers false for a value fresh until `NEVER`, whatever the
        roll."""
        freshness = self.make_freshness()
        for roll in ROLLS:
            if freshness.recompute_early(NEVER, 10.0, 1_000.0, roll):
                raise AssertionError("a value that never expires was picked to recompute")

    def test_recompute_early_answers_a_bool(self) -> None:
        """`recompute_early` answers a real `bool`, not a truthy number.

            recompute_early(fresh_until, 0.1, 0.0, 0.5) -> False   ->  passes
            ... -> 0.0, or 1                                      ->  AssertionError

        Asked once, at moment 0 with roll 0.5, of a value just cached.
        """
        freshness = self.make_freshness()
        fresh_until = freshness.fresh_until(0.0, 0.5)
        early = freshness.recompute_early(fresh_until, 0.1, 0.0, 0.5)
        if not isinstance(early, bool):
            raise AssertionError("recompute_early did not answer a bool")
