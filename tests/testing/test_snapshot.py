"""What a regression snapshot promises: the same behaviour writes the same value on every run —
whatever ids, tokens and clock the framework used, and in whatever order Python holds things —
and a change in behaviour still shows. And an exposed record is read whole, relations apart.
"""

import gc
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Text
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.auth.common.infrastructure.digests import random_token
from sincpro_framework.data_layer.orm import (
    Database,
    Repository,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import Entity, computed
from sincpro_framework.observability.metrics import Instrument, InstrumentKind, metrics
from sincpro_framework.testing import (
    FlowRecorder,
    RemoteTestEnvironment,
    TestDatabase,
    TestEnvironment,
    TestExposure,
    TestingProxy,
)
from sincpro_framework.testing.domain.masking import masked


@dataclass
class Payment(Entity):
    invoice_id: str = ""
    amount: int = 0
    fee: int = computed(sql=lambda t: t.amount / 10, default=0)


@dataclass
class Invoice(Entity):
    customer: str = ""
    total: int = 0
    doubled: int = computed(sql=lambda t: t.total * 2, default=0)
    payments: list[Payment] = field(default_factory=list)


@dataclass
class Receipt(Entity):
    number: int = 0
    next_number: int = computed(sql=lambda t: t.number + 1, default=0)


mapper = registry(metadata=MetaData())
map_aggregates(
    mapper,
    {
        Invoice: entity_table(
            "invoice", mapper.metadata, Column("customer", Text), Column("total", Integer)
        ),
        Payment: entity_table(
            "payment",
            mapper.metadata,
            Column("invoice_id", ForeignKey("invoice.id")),
            Column("amount", Integer),
        ),
        Receipt: entity_table("receipt", mapper.metadata, Column("number", Integer)),
    },
)


class CommandPay(DataTransferObject):
    total: int = 100


class ResponsePay(DataTransferObject):
    id: str
    topic: str
    version: int
    session: str
    code: str
    total: int


PAYING_TIME = Instrument(name="snapshot.paying.time", kind=InstrumentKind.HISTOGRAM, unit="s")


@pytest.fixture
def billing(tmp_path):
    """Paying saves an invoice, its payment and a receipt in one unit of work, and answers what
    a real use case does: an id, one inside a text, a version of the clock, a token."""
    database = Database(f"sqlite:///{tmp_path / 'billing.sqlite3'}")
    mapper.metadata.create_all(database.engine)
    bus = UseFramework("billing", log_after_execution=False)
    bus.add_dependency("repository", Repository(database))
    held: list[Any] = []

    @bus.feature(CommandPay)
    class Pay(Feature):
        repository: Repository

        def execute(self, dto: CommandPay) -> ResponsePay:
            invoice = Invoice(customer="Ana", total=dto.total)
            payment = Payment(invoice_id=invoice.id, amount=dto.total)
            receipt = Receipt(number=1)
            with self.repository.context() as repository:
                repository.save(invoice)
                repository.save(payment)
                repository.save(receipt)
            held.extend((invoice, payment, receipt))
            metrics.emit(PAYING_TIME, time.perf_counter(), {})
            return ResponsePay(
                id=invoice.id,
                topic=f"interaction:Pay:{invoice.id}",
                version=int(time.time() * 1000),
                session=random_token("rt_sid_"),
                code=secrets.token_hex(3),
                total=invoice.total,
            )

    recorder = FlowRecorder()
    recorder.watch(database.engine)
    return bus, recorder, held


def paid(billing: Any, total: int = 100) -> Any:
    bus, recorder, _ = billing
    recorder.clear()
    with recorder.recording():
        bus(CommandPay(total=total), ResponsePay)
    return recorder.flow()


def test_the_same_behaviour_writes_the_same_snapshot_and_a_change_shows(billing):
    first, second = (paid(billing).for_snapshot(leaving_out=["code"]) for _ in range(2))

    assert first == second
    assert first[0]["response"] == {
        "id": "<id>",
        "topic": "interaction:Pay:<id>",
        "version": "<moment>",
        "session": "<token>",
        "total": 100,
    }
    assert [one["value"] for one in first[0]["measured"]] == ["<duration>"]
    assert paid(billing, total=200).for_snapshot(leaving_out=["code"]) != first


def test_saving_the_same_runs_the_same_statements_in_the_same_order(billing):
    ran = {tuple(one.sql for one in paid(billing).steps[0].statements) for _ in range(30)}

    assert len(ran) == 1


def test_a_test_runs_the_same_sql_however_much_the_process_allocates(tmp_path):
    """A record read twice in one unit of work is read once from the database while Python holds
    it: held here by a cycle, it goes when the collector runs."""
    database = Database(f"sqlite:///{tmp_path / 'billing.sqlite3'}")
    bus = UseFramework("reading", log_after_execution=False)
    repository = Repository(database)
    allocated = iter([0, 100_000])

    @bus.feature(CommandPay)
    class ReadTwice(Feature):
        def execute(self, dto: CommandPay) -> None:
            with repository.context() as unit:
                receipt = unit.get(Receipt, "R-1")
                receipt.__dict__["itself"] = receipt
                del receipt
                _ = [[] for _ in range(next(allocated))]
                again = unit.get(Receipt, "R-1")
                assert again is not None and again.number == 1

    environment = TestEnvironment([TestDatabase(database, mapper.metadata)], buses=[bus])
    environment.prepare()
    ran = []
    for _ in range(2):
        environment.begin_test()
        repository.save(Receipt(id="R-1", number=1))
        bus(CommandPay())
        ran.append(len(environment.flow().of(CommandPay)[0].statements))
        environment.end_test()

    assert ran == [1, 1]


def test_the_collector_is_left_as_the_test_found_it():
    def failing() -> None:
        raise ConnectionError("the database is down")

    environment = TestEnvironment(buses=[], invariants=[failing])
    environment.begin_test()
    environment.begin_test()
    assert not gc.isenabled()

    with pytest.raises(ConnectionError):
        environment.end_test()
    assert gc.isenabled()


def test_a_flow_read_over_http_writes_the_same_snapshot(billing):
    bus, recorder, _ = billing
    environment = TestEnvironment(buses=[bus], recorder=recorder)
    remote = RemoteTestEnvironment("", http=TestClient(TestingProxy(environment, "b").app()))
    flow = paid(billing)

    read = remote.flow(flow.correlation_ids[0])

    assert read.for_snapshot() == flow.for_snapshot()
    recorder.stop()


def test_what_only_looks_like_it_changes_stays():
    kept = {
        "year": 2026,
        "amount": 1500.5,
        "paid": True,
        "month": "2026-10-01",
        "code": "sid_short",
        "hash": "a" * 64,
    }

    assert masked(kept, near=datetime.now()) == kept


def test_two_keys_that_are_ids_are_both_in_the_snapshot():
    held = {"01a29a9b604872d694f5fc6dd17adcf4": 1, "01a29a9b62f37582b2976fb5cc1988fb": 2}

    assert masked(held) == {"<id>": 1, "<id> 2": 2}


def test_an_exposed_record_is_read_without_the_relations_nobody_asked_for(billing):
    bus, recorder, held = billing
    paid(billing)
    exposure = TestExposure(bus)
    exposure.records([Invoice])
    environment = TestEnvironment(buses=[bus], exposures=[exposure], recorder=recorder)
    client = TestClient(TestingProxy(environment, "b").app())
    recorder.stop()

    record = client.post("/b_testing/records/invoice", json={"id": held[0].id}).json()

    assert (record["customer"], record["total"], record["doubled"]) == ("Ana", 100, 200)
    assert "payments" not in record
