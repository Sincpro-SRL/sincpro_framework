"""`RecorderContract`: what every `Recorder` of metrics owes, as a test class to inherit.

    class TestStatsdRecorder(RecorderContract):
        def make_recorder(self) -> Recorder:
            return StatsdRecorder(...)

        def total(self, recorder, name, labels) -> float:
            return ...                              # a counter's value, read back

        def count(self, recorder, name, labels) -> float:
            return ...                              # how many observations of a histogram

pytest collects the inherited `test_*` methods; each one makes a recorder. The names reach `total` and
`count` as the framework wrote them, with dots: they are translated there, as the recorder does.
Nothing here imports pytest.
"""

import threading
from collections.abc import Mapping
from typing import Any

from sincpro_framework.observability.metrics import Instrument, InstrumentKind, Recorder
from sincpro_framework.observability.metrics.domain.instruments import SECONDS

COUNTER = Instrument(
    name="contract.runs", kind=InstrumentKind.COUNTER, label_keys=("contract.outcome",)
)
UP_DOWN = Instrument(name="contract.in_flight", kind=InstrumentKind.UP_DOWN)
HISTOGRAM = Instrument(
    name="contract.duration",
    kind=InstrumentKind.HISTOGRAM,
    unit=SECONDS,
    label_keys=("contract.outcome",),
    buckets=(0.1, 1.0),
)


class RecorderContract:
    """Inherit, answer `make_recorder` with a new recorder, read it back in `total` and `count`, and
    run with pytest."""

    racers = 8
    """How many threads add at the same time."""

    def make_recorder(self) -> Recorder:
        """Answer a new recorder: what one test measured must not be seen by the next."""
        raise NotImplementedError("answer a new recorder")

    def total(self, recorder: Any, name: str, labels: Mapping[str, str]) -> float:
        """The value of a counter for one set of labels, read from the backend."""
        raise NotImplementedError("read a counter's value back")

    def count(self, recorder: Any, name: str, labels: Mapping[str, str]) -> float:
        """How many values a histogram observed for one set of labels, read from the backend."""
        raise NotImplementedError("read back how many values a histogram observed")

    def test_a_counter_adds_up_per_set_of_labels(self) -> None:
        """2 and 3 under `ok` are 5; the 1 under `domain` is a series of its own."""
        recorder = self.make_recorder()
        ok, failed = {"contract.outcome": "ok"}, {"contract.outcome": "domain"}
        recorder.add(COUNTER, 2, ok)
        recorder.add(COUNTER, 3, ok)
        recorder.add(COUNTER, 1, failed)
        if self.total(recorder, COUNTER.name, ok) != 5:
            raise AssertionError("a counter adds up per set of labels")
        if self.total(recorder, COUNTER.name, failed) != 1:
            raise AssertionError("each set of labels is a series of its own")

    def test_an_up_down_counter_goes_both_ways(self) -> None:
        """3 and then -2 is 1."""
        recorder = self.make_recorder()
        recorder.add(UP_DOWN, 3, {})
        recorder.add(UP_DOWN, -2, {})
        if self.total(recorder, UP_DOWN.name, {}) != 1:
            raise AssertionError("an up-down counter goes down too")

    def test_a_histogram_counts_what_it_observed(self) -> None:
        """Three values — below, between and above its buckets — are three."""
        recorder = self.make_recorder()
        labels = {"contract.outcome": "ok"}
        for value in (0.05, 0.5, 5.0):
            recorder.record(HISTOGRAM, value, labels)
        if self.count(recorder, HISTOGRAM.name, labels) != 3:
            raise AssertionError("a histogram counts what it observed")

    def test_no_add_is_lost_under_threads(self) -> None:
        """Every thread adds 1 two hundred times, all of them started before any is joined."""
        recorder = self.make_recorder()
        labels = {"contract.outcome": "concurrent"}

        def add() -> None:
            for _ in range(200):
                recorder.add(COUNTER, 1, labels)

        threads = [threading.Thread(target=add) for _ in range(self.racers)]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        if self.total(recorder, COUNTER.name, labels) != 200 * self.racers:
            raise AssertionError("no add is lost under threads")
