"""A service's testing proxy: what the service declares is published typed, on a thread and a port of its
own, to one run at a time — and the service, its flows and its contract know nothing of it."""

import json
import socket
import subprocess
import sys
import threading
from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import StoreSection
from sincpro_framework.data_layer.orm import Database, Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import Entity
from sincpro_framework.service_client import OperationFailed
from sincpro_framework.testing import (
    RemoteTestEnvironment,
    Seeds,
    TestDatabase,
    TestEnvironment,
    TestExposure,
    TestingProxy,
    TestSystem,
    TestTarget,
    exceptions,
)
from sincpro_framework.testing.domain.holding import Hold

from .generated import client_module

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Installment(Entity):
    invoice_id: str = ""
    amount: int = 0


@dataclass
class Invoice(Entity):
    customer: str = ""
    total: int = 0
    installments: list[Installment] = field(default_factory=list)


mapper = registry()
invoice_table = entity_table(
    "invoice", mapper.metadata, Column("customer", Text), Column("total", Integer)
)
installment_table = entity_table(
    "installment",
    mapper.metadata,
    Column("invoice_id", ForeignKey("invoice.id")),
    Column("amount", Integer),
)
map_aggregates(mapper, {Invoice: invoice_table, Installment: installment_table})


class CommandCharge(DataTransferObject):
    invoice_id: str


class Receipt(DataTransferObject):
    number: str
    amount: int


class AnInvoice(DataTransferObject):
    invoice: str
    customer: str


class CardRefused(Exception):
    """The bank's own error: built from more than a message."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(f"{message} ({code})")


class GatewayClosed(Exception):
    """The gateway takes no payments now."""


def no_funds() -> Exception:
    """The card has no money."""
    return CardRefused("no funds", code="51")


class Gateway:
    def __init__(self) -> None:
        self.charged: list[int] = []

    def charge(self, amount: int) -> Receipt:
        """Charge a card."""
        self.charged.append(amount)
        return Receipt(number=f"R-{len(self.charged)}", amount=amount)

    def session(self) -> threading.Thread:
        """What no JSON describes."""
        return threading.current_thread()


def billing_proxy(folder: Path, port: int = 0) -> tuple[TestingProxy, UseFramework]:
    """billing, a service with no web application of its own, and its proxy."""
    database = Database(f"sqlite:///{folder / 'billing.sqlite3'}")
    billing = UseFramework("billing", log_after_execution=False)
    billing.add_dependency("repository", Repository(database))
    billing.add_dependency("gateway", Gateway())

    @billing.feature(CommandCharge)
    class Charge(Feature):
        repository: Repository
        gateway: Gateway

        def execute(self, dto: CommandCharge) -> Receipt:
            invoice = self.repository.get(Invoice, dto.invoice_id)
            assert invoice is not None
            billing.logger.info("charging", raw=b"\xff\xfe", thing=object())
            return self.gateway.charge(invoice.total)

    seeds = Seeds()

    @seeds.seed
    def an_invoice(customer: str = "Ana", total: int = 100) -> AnInvoice:
        """An invoice nobody paid."""
        invoice = Invoice(customer=customer, total=total)
        billing.deps.repository.save(invoice)
        billing.deps.repository.save(Installment(invoice_id=invoice.id, amount=total))
        return AnInvoice(invoice=invoice.id, customer=customer)

    @seeds.seed
    def two_invoices() -> dict[str, Any]:
        return {"ana": an_invoice().invoice, "juan": an_invoice("Juan").invoice}

    @seeds.seed
    def one_that_fails() -> None:
        raise ValueError("the catalog has no plan")

    def nobody_owes_negative_amounts() -> list[str]:
        found = billing.deps.repository.search(Invoice)
        return [one.customer for one in found if one.total < 0]

    exposure = TestExposure(billing)
    exposure.watch("gateway", failures=[GatewayClosed, no_funds])
    exposure.records([Invoice])
    exposure.stores(StoreSection.CACHE)

    @exposure.probe
    def amounts_charged(above: int = 0) -> list[int]:
        """What the gateway was asked to charge."""
        return [one for one in billing.deps.gateway.charged if one > above]

    environment = TestEnvironment(
        databases=[TestDatabase(database, mapper.metadata)],
        seeds=seeds,
        invariants=[nobody_owes_negative_amounts],
        buses=[billing],
        exposures=[exposure],
    )
    return TestingProxy(environment, "billing", port=port), billing


@pytest.fixture
def proxied(tmp_path):
    """The proxy's application in this process, its remote environment and its generated client."""
    proxy, billing = billing_proxy(tmp_path)
    remote = RemoteTestEnvironment("", http=TestClient(proxy.app()))
    module = client_module(proxy, tmp_path)
    yield remote, remote.client(module.BillingTestingClient), billing, module
    proxy.stop()


# ---------------------------------------------------------------------------------------------
# What it publishes, through the client generated from its contract
# ---------------------------------------------------------------------------------------------


def test_a_seed_takes_its_arguments_and_answers_its_type(proxied):
    _, client, billing, module = proxied

    created = client.seeds.an_invoice(customer="Juan")

    assert isinstance(created, module.AnInvoice)
    assert created.customer == "Juan"
    assert billing.deps.repository.get(Invoice, created.invoice).total == 100
    assert set(client.seeds.two_invoices()) == {"ana", "juan"}


def test_a_record_is_read_typed_and_one_that_is_not_there_is_none(proxied):
    _, client, _, module = proxied
    created = client.seeds.an_invoice(total=70)

    invoice = client.records.invoice(id=created.invoice)

    assert isinstance(invoice, module.Invoice)
    assert (invoice.customer, invoice.total) == ("Ana", 70)
    assert invoice.installments is None, "a relation nobody asked for is not read"
    assert client.records.invoice(id="nobody") is None


def test_a_record_is_read_with_the_relations_the_test_names(proxied):
    _, client, _, module = proxied
    created = client.seeds.an_invoice(total=70)
    relations = [module.InvoiceRelation.INSTALLMENTS]

    invoice = client.records.invoice(id=created.invoice, relations=relations)

    assert [one.amount for one in invoice.installments.items] == [70]
    assert client.records.invoice(id="nobody", relations=relations) is None


def test_a_flow_is_read_by_its_correlation_and_has_nothing_of_the_proxy(proxied):
    remote, client, billing, _ = proxied
    created = client.seeds.an_invoice()

    with billing.context({"correlation_id": "charging-ana"}):
        billing(CommandCharge(invoice_id=created.invoice))
    flow = remote.flow("charging-ana")

    (step,) = flow.steps
    assert (step.use_case, step.calls[0].method) == ("billing.CommandCharge", "charge")
    assert step.logs[0].fields["raw"] == "\\xff\\xfe"
    assert client.flow(correlation_id="charging-ana").steps[0].use_case == step.use_case


def test_the_operations_of_the_proxy_are_in_no_flow(tmp_path):
    proxy, _ = billing_proxy(tmp_path)
    remote = RemoteTestEnvironment("", http=TestClient(proxy.app()))

    remote.client(client_module(proxy, tmp_path).BillingTestingClient).seeds.an_invoice()

    assert proxy.environment.flow().steps == []
    proxy.stop()


def test_a_probe_and_a_store_answer_what_the_service_holds(proxied):
    _, client, billing, _ = proxied
    billing.deps.gateway.charge(5)
    billing.deps.gateway.charge(50)
    billing.store(StoreSection.CACHE).key_value_store().set("cache:USD", b'"6.96"')

    assert client.probes.amounts_charged(above=10) == [50]
    assert client.stores.cache() == {"cache:USD": "6.96"}


def test_a_dependency_is_simulated_from_outside_with_the_type_it_answers(proxied):
    _, client, billing, module = proxied
    command = CommandCharge(invoice_id=client.seeds.an_invoice().invoice)

    client.simulate.gateway_charge(answer=module.Receipt(number="R-9", amount=1), times=1)
    client.simulate.gateway_charge(failure=module.GatewayFailure.NO_FUNDS, times=1)
    client.simulate.gateway_charge(
        failure=module.GatewayFailure.GATEWAY_CLOSED, message="until monday"
    )

    answered = billing(command, Receipt)
    assert type(answered) is Receipt, "the use case has the object it expects, not its JSON"
    assert answered.number == "R-9"
    with pytest.raises(CardRefused, match=r"no funds \(51\)"):
        billing(command)
    with pytest.raises(GatewayClosed, match="until monday"):
        billing(command)
    client.reset()
    command = CommandCharge(invoice_id=client.seeds.an_invoice().invoice)
    assert billing(command, Receipt).number == "R-1"


class Scan(DataTransferObject):
    name: str
    content: bytes


class Printer:
    """What prints a document answers bytes: some no text holds."""

    def pdf(self, title: str) -> bytes:
        return b"%PDF \xff" + title.encode()

    def scan(self) -> Scan:
        return Scan(name="real", content=b"\xff")


def test_a_dependency_that_answers_bytes_is_simulated_and_a_probe_answers_them(tmp_path):
    archive = UseFramework("archive", log_after_execution=False)
    archive.add_dependency("printer", Printer())
    exposure = TestExposure(archive)
    exposure.watch("printer")

    @exposure.probe
    def printed(watermark: bytes = b"") -> bytes:
        return archive.deps.printer.pdf("dues") + watermark

    @exposure.probe
    def scanned() -> Scan:
        return archive.deps.printer.scan()

    proxy = TestingProxy(TestEnvironment(buses=[archive], exposures=[exposure]), "archive")
    remote = RemoteTestEnvironment("", http=TestClient(proxy.app()))
    client = remote.client(client_module(proxy, tmp_path).ArchiveTestingClient)

    real = client.probes.printed(watermark=b64encode(b"\xfe").decode())
    assert b64decode(real) == b"%PDF \xffdues\xfe"
    assert client.probes.scanned() == {"name": "real", "content": "/w=="}
    client.simulate.printer_pdf(answer=b64encode(b"\x00\xff").decode())
    assert b64decode(client.probes.printed()) == b"\x00\xff"
    client.simulate.printer_scan(answer={"name": "simulated", "content": "/wA="})
    assert archive.deps.printer.scan() == Scan(name="simulated", content=b"\xff\x00")
    assert client.probes.scanned()["name"] == "simulated"
    with pytest.raises(OperationFailed, match="base64"):
        client.simulate.printer_pdf(answer="not base64!")
    with pytest.raises(OperationFailed, match="base64 text, not as int"):
        remote.call("simulate.printer_pdf", answer=123)
    proxy.stop()


def test_what_fails_in_an_operation_is_told_to_the_test(proxied):
    _, client, _, _ = proxied

    with pytest.raises(OperationFailed, match="ValueError: the catalog has no plan"):
        client.seeds.one_that_fails()
    client.seeds.an_invoice(customer="Luis", total=-1)
    assert client.broken_invariants() == {"nobody_owes_negative_amounts": ["Luis"]}


def test_a_test_waits_for_what_the_service_does_on_its_own(proxied):
    remote, client, billing, _ = proxied
    created = client.seeds.an_invoice()

    def handling_a_message() -> None:
        with billing.context({"correlation_id": "charging-ana"}):
            billing(CommandCharge(invoice_id=created.invoice))

    later = threading.Timer(0.1, handling_a_message)
    later.start()
    step = remote.wait_for("CommandCharge", "charging-ana", timedelta(seconds=10))
    later.join()

    assert (step.use_case, step.outcome) == ("billing.CommandCharge", "completed")
    with pytest.raises(TimeoutError, match=r"ran: billing\.CommandCharge \(completed\)"):
        remote.wait_for("CommandRefund", "charging-ana", timedelta(milliseconds=50))


def test_what_two_bounded_contexts_call_the_same_is_qualified_by_each():
    exposures = [TestExposure(UseFramework(name)) for name in ("billing", "members")]
    for exposure in exposures:
        exposure.bus.add_dependency("gateway", Gateway())
        exposure.watch("gateway")
        exposure.stores(StoreSection.CACHE)
    exposures[0].stores(StoreSection.DRAFTS)
    proxy = TestingProxy(TestEnvironment(buses=[], exposures=exposures), "one")

    places = {
        f"{one['group']}.{one['member']}" for one in proxy.contract()["operations"].values()
    }

    assert {
        "stores.billing_cache",
        "stores.members_cache",
        "stores.drafts",
        "simulate.billing_gateway_charge",
        "simulate.members_gateway_charge",
    } <= places
    assert "stores.cache" not in places


def test_two_probes_of_one_name_are_refused():
    exposures = [TestExposure(UseFramework(name)) for name in ("billing", "members")]
    for exposure in exposures:

        @exposure.probe
        def sent() -> list[str]:
            return []

    proxy = TestingProxy(TestEnvironment(buses=[], exposures=exposures), "one")
    with pytest.raises(exceptions.ProgrammingError, match="probes.sent"):
        proxy.contract()


async def an_awaited_probe() -> int:
    return 1


def a_probe_of_anything(**given: Any) -> int:
    return len(given)


@pytest.mark.parametrize(
    ("probe", "said"),
    [(an_awaited_probe, "is async"), (a_probe_of_anything, "name each argument")],
)
def test_a_probe_no_client_could_call_is_refused_when_it_is_published(probe, said):
    exposure = TestExposure(UseFramework("refusing", log_after_execution=False))
    exposure.probe(probe)
    proxy = TestingProxy(TestEnvironment(buses=[], exposures=[exposure]), "refusing")

    with pytest.raises(exceptions.ProgrammingError, match=said):
        proxy.contract()


def test_the_same_service_writes_the_same_contract(tmp_path):
    (tmp_path / "other").mkdir()
    first, second = billing_proxy(tmp_path)[0], billing_proxy(tmp_path / "other")[0]

    assert first.contract() == second.contract()


# ---------------------------------------------------------------------------------------------
# A thread and a port of its own
# ---------------------------------------------------------------------------------------------


def test_it_answers_from_a_thread_of_its_own_and_frees_the_port(tmp_path):
    proxy, billing = billing_proxy(tmp_path)

    with proxy:
        service = RemoteTestEnvironment(proxy.address)
        service.reset()
        assert service.flow("nothing").steps == []
        port = int(proxy.address.rsplit(":", 1)[1])
        service.close()

    with socket.create_server(("127.0.0.1", port)):
        pass


def test_a_grpc_service_is_tested_through_its_proxy_and_used_through_its_own_wire(tmp_path):
    grpc = pytest.importorskip("grpc")
    from google.protobuf.struct_pb2 import Struct

    from sincpro_framework.entrypoints import Exposure, GrpcGateway

    proxy, billing = billing_proxy(tmp_path)
    module = client_module(proxy, tmp_path)
    server = GrpcGateway({"billing": billing}, exposure=Exposure.CATALOG).server(
        max_workers=2
    )
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    try:
        with proxy, grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
            client = module.BillingTestingClient(proxy.address)
            created = client.seeds.an_invoice(total=70)
            client.simulate.gateway_charge(answer=module.Receipt(number="G-1", amount=70))
            charge = channel.unary_unary(
                "/billing.v1.BillingService/Charge",
                request_serializer=Struct.SerializeToString,
                response_deserializer=Struct.FromString,
            )
            command = Struct()
            command.update({"invoice_id": created.invoice})
            charge(command, metadata=[("x-correlation-id", "over-grpc")])

            step = client.wait_for(use_case="CommandCharge", correlation_id="over-grpc")
            assert (step.outcome, step.calls[0].simulated) == ("completed", True)
    finally:
        server.stop(None).wait()


def test_a_port_that_is_taken_fails_where_the_proxy_starts(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as taken:
        proxy, _ = billing_proxy(tmp_path, port=taken.getsockname()[1])
        with pytest.raises(OSError):
            proxy.start()
    recorder = proxy.environment.recorder
    proxy.environment.seed("an_invoice")
    assert recorder.flow().steps == [], "what did not start records nothing"


def test_the_contract_is_written_without_starting_anything(tmp_path):
    module = tmp_path / "testing_entrypoint.py"
    module.write_text(
        "from pathlib import Path\n"
        "from tests.testing.test_testing_proxy import billing_proxy\n"
        "print('the service logs while it loads')\n"
        "proxy, _ = billing_proxy(Path(__file__).parent)\n"
    )
    ran = subprocess.run(
        [
            sys.executable,
            "-m",
            "sincpro_framework.testing",
            "export-contract",
            "testing_entrypoint:proxy",
            str(tmp_path / "contracts"),
        ],
        cwd=ROOT,
        env={"PYTHONPATH": f"{tmp_path}:{ROOT}", "SINCPRO_TEST_TARGET": "ci"},
        capture_output=True,
        text=True,
    )
    assert ran.returncode == 0, ran.stderr
    written = json.loads(Path(ran.stdout.strip()).read_text())
    assert written["bounded_context"] == "billing_testing"


# ---------------------------------------------------------------------------------------------
# Who may call it
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["qa", "staging"])
def test_where_others_reach_it_it_does_not_start_without_a_token(
    monkeypatch, tmp_path, target
):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", target)
    monkeypatch.delenv("SINCPRO_TEST_TOKEN", raising=False)

    with pytest.raises(exceptions.ProgrammingError, match="SINCPRO_TEST_TOKEN is not set"):
        billing_proxy(tmp_path)[0].start()


@pytest.mark.parametrize("target", ["", "production"])
def test_it_never_starts_where_no_test_target_is_declared(monkeypatch, tmp_path, target):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", target)

    with pytest.raises(exceptions.ProgrammingError, match="SINCPRO_TEST_TARGET"):
        billing_proxy(tmp_path)[0].start()


def test_only_who_presents_the_token_empties_the_service(monkeypatch, tmp_path):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "qa")
    monkeypatch.setenv("SINCPRO_TEST_TOKEN", "the-token")
    proxy, billing = billing_proxy(tmp_path)
    app = TestClient(proxy.app())
    kept = billing.store(StoreSection.CACHE).key_value_store()
    kept.set("cache:USD", b"1")

    for token in ("", "wrong"):
        with pytest.raises(OperationFailed, match="TEST_TOKEN_REFUSED"):
            RemoteTestEnvironment("", http=app, token=token).reset()
    assert app.get("/docs").status_code == 401
    assert kept.get("cache:USD") == b"1"
    RemoteTestEnvironment("", http=app, token="the-token").reset()
    assert kept.get("cache:USD") is None
    proxy.stop()


def test_one_run_at_a_time_holds_a_service(tmp_path):
    proxy, _ = billing_proxy(tmp_path)
    app = TestClient(proxy.app())
    nightly, checkout = (
        RemoteTestEnvironment("", http=app, run=run) for run in ("nightly", "checkout")
    )

    nightly.hold("nightly regression")
    nightly.reset()
    for refused in (checkout.reset, lambda: checkout.hold("checkout")):
        with pytest.raises(OperationFailed, match="held by nightly regression for 0:0"):
            refused()
    nightly.release()
    checkout.hold("checkout")
    checkout.reset()
    proxy.stop()


def test_a_hold_nobody_uses_ends_on_its_own():
    now = 0.0
    hold = Hold(clock=lambda: now)
    hold.take("nightly", "nightly regression", timedelta(seconds=60))
    now = 50.0
    hold.check("nightly")
    now = 100.0
    with pytest.raises(exceptions.EnvironmentHeld, match="for 0:00:10 more"):
        hold.check("checkout")
    now = 111.0
    hold.take("checkout", "checkout tests", timedelta(seconds=60))
    with pytest.raises(exceptions.EnvironmentHeld, match="checkout tests"):
        hold.check("nightly")


def test_a_system_one_of_whose_services_is_held_holds_none_of_them(tmp_path):
    folders = [tmp_path / name for name in ("one", "two")]
    for folder in folders:
        folder.mkdir()
    proxies = [billing_proxy(folder)[0] for folder in folders]
    free, held = (TestClient(proxy.app()) for proxy in proxies)
    RemoteTestEnvironment("", http=held, run="nightly").hold("nightly regression")
    system = TestSystem(
        TestTarget.CI,
        services={
            "free": RemoteTestEnvironment("", http=free, run="checkout"),
            "held": RemoteTestEnvironment("", http=held, run="checkout"),
        },
    )

    with pytest.raises(OperationFailed, match="held by nightly regression"):
        system.hold("checkout")

    RemoteTestEnvironment("", http=free, run="another").reset()
    for proxy in proxies:
        proxy.stop()


def test_of_two_runs_that_ask_at_once_only_one_holds_the_service():
    hold = Hold()
    together = threading.Barrier(8)
    held: list[str] = []

    def asking(run: str) -> None:
        together.wait()
        try:
            hold.take(run, run, timedelta(minutes=1))
            held.append(run)
        except exceptions.EnvironmentHeld:
            pass

    askers = [threading.Thread(target=asking, args=(f"run-{one}",)) for one in range(8)]
    for asker in askers:
        asker.start()
    for asker in askers:
        asker.join()

    assert len(held) == 1


def test_a_second_start_is_refused_and_the_first_goes_on_recording(tmp_path):
    proxy, billing = billing_proxy(tmp_path)
    with proxy:
        with pytest.raises(exceptions.ProgrammingError, match="already serves"):
            proxy.start()
        created = proxy.environment.seed("an_invoice")
        billing(CommandCharge(invoice_id=created.invoice))
        assert proxy.environment.flow().use_cases == ["billing.CommandCharge"]


def test_an_argument_given_as_none_is_not_one_left_out(tmp_path):
    exposure = TestExposure(UseFramework("labelling", log_after_execution=False))

    @exposure.probe
    def label(value: str | None = "fallback", self: str = "me") -> str:
        """The label."""
        return f"{value} {self}"

    proxy = TestingProxy(TestEnvironment(buses=[], exposures=[exposure]), "labelling")
    module = client_module(proxy, tmp_path)
    with proxy:
        client = module.LabellingTestingClient(proxy.address)
        assert client.probes.label() == "fallback me"
        assert client.probes.label(value=None, self_="you") == "None you"


def test_two_replicas_behind_one_address_are_noticed(tmp_path):
    folders = [tmp_path / name for name in ("one", "two")]
    for folder in folders:
        folder.mkdir()
    proxies = [billing_proxy(folder)[0] for folder in folders]
    replicas = [TestClient(proxy.app()) for proxy in proxies]
    module = client_module(proxies[0], tmp_path)

    class Balanced:
        """A load balancer: each request to the next replica."""

        def request(self, *args: Any, **kwargs: Any) -> Any:
            replicas.append(replicas.pop(0))
            return replicas[-1].request(*args, **kwargs)

    service = RemoteTestEnvironment("", http=Balanced())
    client = service.client(module.BillingTestingClient)
    with pytest.raises(exceptions.ProgrammingError, match="more than one replica"):
        client.seeds.an_invoice()
    for proxy in proxies:
        proxy.stop()


def test_a_client_of_another_contract_is_refused_before_it_fails_halfway(proxied):
    remote, _, _, module = proxied

    class Older(module.BillingTestingClient):
        contract_version = "0" * 64

    with pytest.raises(exceptions.ProgrammingError, match="generate the client again"):
        remote.client(Older)


def test_the_editor_knows_what_the_service_offers_and_refuses_what_it_does_not(tmp_path):
    proxy, _ = billing_proxy(tmp_path)
    client_module(proxy, tmp_path)
    (tmp_path / "using.py").write_text("""
from billing_testing_client import BillingTestingClient, GatewayFailure, InvoiceRelation

billing = BillingTestingClient("http://127.0.0.1:9900")
created = billing.seeds.an_invoice(customer="Juan")
invoice = billing.records.invoice(id=created.invoice, relations=[InvoiceRelation.INSTALLMENTS])
total: int | None = invoice.total if invoice is not None else None
billing.simulate.gateway_charge(failure=GatewayFailure.GATEWAY_CLOSED, times=1)
steps: list[str] = [step.use_case for step in billing.flow(correlation_id="c").steps]
billing.seeds.an_invoice(custmer="Juan")  # line 9: no such argument
billing.seeds.an_invoce()  # line 10: no such seed
billing.simulate.gateway_charge(answer=5)  # line 11: not what the method answers
""".lstrip())
    (tmp_path / "pyrightconfig.json").write_text(
        json.dumps({"include": ["using.py"], "extraPaths": [str(Path.cwd())]})
    )
    checked = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyright",
            "--project",
            str(tmp_path),
            "--pythonpath",
            sys.executable,
            "--outputjson",
        ],
        capture_output=True,
        text=True,
    )

    refused = json.loads(checked.stdout)["generalDiagnostics"]
    assert [one["range"]["start"]["line"] + 1 for one in refused] == [
        9,
        10,
        11,
    ], checked.stdout
