"""A record of any bounded context named by one text, and read back by its own `Get`.

The cases are a payment that comes back hours later with the ref it was sent with: billing's
invoices, read by whoever may read invoices; members, read by anyone signed in; a vault whose
reads declare nothing — open. Whoever resolves a ref is decided by the record's own reads — never
lent the permission of the use case that asked.
"""

from dataclasses import dataclass, field, make_dataclass

import pytest

from sincpro_framework import UseFramework, exceptions
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Entity,
    EntityReads,
    Get,
    GetMany,
    ResponseRecord,
    ResponseRecords,
    Specification,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.entity import EntityRef
from sincpro_framework.ddd.references import (
    EntityRefResolution,
    EntityRefs,
    Resolve,
    ResponseResolve,
)
from sincpro_framework.plugins.auth import AccessControl, Identity, Permission, security
from sincpro_framework.plugins.auth.common.domain import exceptions as auth_exceptions


class BillingPermission(Permission):
    READ_INVOICES = "billing.invoice.read"


@dataclass
class Invoice(Entity):
    number: str = ""

    @classmethod
    def DEFAULT_DISPLAY(cls) -> str:
        return "number"


@dataclass
class Member(Entity):
    name: str = ""


@dataclass
class Secret(Entity):
    name: str = ""


@dataclass
class Payment(Entity):
    amount: int = 0
    member: Member | None = None
    invoices: list[Invoice] = field(default_factory=list)

    @classmethod
    def DEFAULT_READING(cls) -> Specification:
        return Specification.model_validate(
            {"member": {"specification": {"name": {}}}, "invoices": {}}
        )


class ResponsePayment(ResponseRecord):
    payment: Payment


class QueryGetPayment(Get[Payment, ResponsePayment]):
    pass


class ResponseInvoice(ResponseRecord):
    invoice: Invoice


class ResponseInvoices(ResponseRecords):
    invoices: list[Invoice]


class QueryGetInvoice(Get[Invoice, ResponseInvoice]):
    pass


class QueryGetInvoices(GetMany[Invoice, ResponseInvoices]):
    pass


class ResponseMember(ResponseRecord):
    member: Member


class QueryGetMember(Get[Member, ResponseMember]):
    pass


class ResponseSecret(ResponseRecord):
    secret: Secret


class QueryGetSecret(Get[Secret, ResponseSecret]):
    pass


@dataclass
class Shipment(Entity):
    number: str = ""


@dataclass
class TrackedShipment(Shipment):
    carrier: str = ""


@dataclass
class ExpressShipment(TrackedShipment):
    hours: int = 0


class ResponseShipment(ResponseRecord):
    shipment: Shipment


class ResponseShipments(ResponseRecords):
    shipments: list[Shipment]


class ResponseTrackedShipment(ResponseRecord):
    shipment: TrackedShipment


class QueryGetShipment(Get[Shipment, ResponseShipment]):
    pass


class QueryGetShipments(GetMany[Shipment, ResponseShipments]):
    pass


class QueryGetTrackedShipment(Get[TrackedShipment, ResponseTrackedShipment]):
    pass


class QueryResolve(Resolve):
    pass


READER = Identity.user("user:1", permissions={BillingPermission.READ_INVOICES})
SIGNED_IN = Identity.user("user:2")


@dataclass
class World:
    refs: EntityRefs
    platform: UseFramework
    invoice: Invoice
    member: Member
    secret: Secret


@pytest.fixture
def world() -> World:
    billing_auth = AccessControl[BillingPermission]()
    billing = UseFramework("billing", log_after_execution=False)
    invoices = MemoryRepository()
    billing.add_dependency("repository", invoices)

    @billing.feature([QueryGetInvoice, QueryGetInvoices])
    @billing_auth.requires(BillingPermission.READ_INVOICES)
    class InvoiceReads(EntityReads[Invoice]):
        pass

    billing_auth.on(billing)

    members_auth = AccessControl[BillingPermission]()
    members = UseFramework("members", log_after_execution=False)
    people = MemoryRepository()
    members.add_dependency("repository", people)

    @members.feature(QueryGetMember)
    @members_auth.authenticated
    class MemberReads(EntityReads[Member]):
        pass

    members_auth.on(members)

    vault_auth = AccessControl[BillingPermission]()
    vault = UseFramework("vault", log_after_execution=False)
    secrets = MemoryRepository()
    vault.add_dependency("repository", secrets)

    @vault.feature(QueryGetSecret)
    class SecretReads(EntityReads[Secret]):  # declares nothing: open
        pass

    vault_auth.on(vault)

    refs = EntityRefs([billing, members, vault])
    platform = UseFramework("platform", log_after_execution=False)
    platform.add_dependency("refs", refs)

    @platform.feature(QueryResolve)
    class Resolution(EntityRefResolution):
        pass

    invoice, member, secret = Invoice(number="F-0042"), Member(name="Ana Pérez"), Secret()
    invoices.save(invoice)
    people.save(member)
    secrets.save(secret)
    return World(refs, platform, invoice, member, secret)


def test_a_ref_is_one_text_naming_a_record_of_a_bounded_context():
    ref = EntityRef.parse("billing.Invoice:F:7")

    assert (ref.bounded_context, ref.entity, ref.key, str(ref)) == (
        "billing",
        "Invoice",
        "F:7",
        "billing.Invoice:F:7",
    )
    with pytest.raises(ValueError, match="bounded_context.Entity:key"):
        EntityRef.parse("Invoice:0192")


def test_a_ref_is_made_in_the_bounded_context_that_runs_or_the_one_named():
    invoice = Invoice(number="F-1")
    billing = UseFramework("billing", log_after_execution=False)

    with billing.context({}):
        made = EntityRef.of(invoice)

    assert str(made) == f"billing.Invoice:{invoice.id}"
    assert EntityRef.of(invoice, bounded_context="billing") == made
    with pytest.raises(exceptions.ProgrammingError, match="outside a bus"):
        EntityRef.of(invoice)


def test_a_ref_resolves_to_the_record_its_own_get_reads(world: World):
    with security.as_identity(READER):
        invoice = world.refs.resolve(EntityRef("billing", "Invoice", world.invoice.id))

    assert invoice.number == "F-0042"


def test_many_refs_resolve_in_the_order_asked_with_none_for_a_record_not_there(world: World):
    asked = [
        EntityRef("members", "Member", world.member.id),
        EntityRef("billing", "Invoice", world.invoice.id),
        EntityRef("billing", "Invoice", "0192ffff"),
    ]

    with security.as_identity(READER):
        member, invoice, gone = world.refs.resolve_many(asked)

    assert (member.name, invoice.number, gone) == ("Ana Pérez", "F-0042", None)


def test_a_ref_to_a_record_a_module_extended_is_read_with_the_get_of_what_it_extends():
    """A shipment, one the tracking module follows, and one the express module takes from that:
    a ref says which class its record is, and stock reads the first two."""
    repository = MemoryRepository().extended(Shipment, TrackedShipment, ExpressShipment)
    stock = UseFramework("stock", log_after_execution=False)
    stock.add_dependency("repository", repository)
    stock.feature([QueryGetShipment, QueryGetShipments])(EntityReads[Shipment])
    references = EntityRefs([stock])
    tracked = TrackedShipment(number="S-1", carrier="DHL")
    express = ExpressShipment(number="S-2", carrier="UPS", hours=4)
    repository.save([tracked, express])
    to_tracked = EntityRef.of(tracked, bounded_context="stock")
    to_express = EntityRef.of(express, bounded_context="stock")

    assert str(to_tracked) == f"stock.TrackedShipment:{tracked.id}"
    assert references.resolve(to_tracked).carrier == "DHL"
    assert [one.number for one in references.resolve_many([to_express, to_tracked])] == [
        "S-2",
        "S-1",
    ]

    stock.feature(QueryGetTrackedShipment)(EntityReads[TrackedShipment])

    assert [references.reads(one)[1] for one in (to_tracked, to_express)] == [
        QueryGetTrackedShipment,
        QueryGetShipment,
    ]
    with pytest.raises(ddd_exceptions.AggregateNotFound, match="reads no Parcel by a Get"):
        references.resolve(EntityRef("stock", "Parcel", tracked.id))


def test_a_ref_is_not_read_as_another_record_that_happens_to_have_its_key():
    """The customs module finds its shipments by their declaration, and two modules call their
    class `Insured`, one of a shipment and one of an invoice: the `Get` of what they extend
    would look for that key among its own."""
    Declared = make_dataclass(
        "Declared",
        [("declaration", str, "")],
        bases=(Shipment,),
        namespace={"DEFAULT_GET_ID": classmethod(lambda cls: "declaration")},
    )
    repository = (
        MemoryRepository()
        .extended(Shipment, Declared, make_dataclass("Insured", [], bases=(Shipment,)))
        .extended(Invoice, make_dataclass("Insured", [], bases=(Invoice,)))
    )
    stock = UseFramework("stock", log_after_execution=False)
    stock.add_dependency("repository", repository)
    stock.feature(QueryGetShipment)(EntityReads[Shipment])
    stock.feature(QueryGetInvoice)(EntityReads[Invoice])
    repository.save(Shipment(id="D-7", number="S-7"))

    for name in ("Declared", "Insured"):
        with pytest.raises(ddd_exceptions.AggregateNotFound, match=f"reads no {name} by a"):
            EntityRefs([stock]).resolve(EntityRef("stock", name, "D-7"))


def test_resolving_never_lends_a_permission_the_caller_lacks(world: World):
    invoice = EntityRef("billing", "Invoice", world.invoice.id)
    secret = EntityRef("vault", "Secret", world.secret.id)

    with security.as_identity(SIGNED_IN), pytest.raises(auth_exceptions.PermissionDenied):
        world.platform(QueryResolve(refs=[invoice]))  # the resolution runs; the Get refuses
    assert world.refs.resolve(secret) is not None  # declares nothing: open, as from outside


def test_a_ref_nothing_here_reads_is_not_found_naming_why(world: World):
    with pytest.raises(ddd_exceptions.AggregateNotFound, match="no bounded context 'sales'"):
        world.refs.resolve(EntityRef("sales", "Order", "1"))
    with pytest.raises(ddd_exceptions.AggregateNotFound, match="reads no Payment by a Get"):
        world.refs.resolve(EntityRef("billing", "Payment", "1"))


def test_resolve_answers_each_record_with_how_a_person_names_it(world: World):
    with security.as_identity(READER):
        answer = world.platform(
            QueryResolve(
                refs=[
                    EntityRef("billing", "Invoice", world.invoice.id),
                    EntityRef("members", "Member", world.member.id),
                ]
            ),
            ResponseResolve,
        )

    assert answer is not None
    written = answer.model_dump(mode="json")["records"]
    assert [(one["ref"], one["display"]) for one in written] == [
        (f"billing.Invoice:{world.invoice.id}", "F-0042"),
        (f"members.Member:{world.member.id}", "Ana Pérez"),
    ]
    assert written[0]["record"]["number"] == "F-0042"


def test_a_record_is_told_with_the_records_its_own_get_reads():
    payments = UseFramework("payments", log_after_execution=False)
    ana = Member(name="Ana Pérez")
    payment = Payment(amount=50, member=ana, invoices=[Invoice(number="F-1")])
    payments.add_dependency("repository", MemoryRepository(payment))

    @payments.feature(QueryGetPayment)
    class PaymentReads(EntityReads[Payment]):
        pass

    platform = UseFramework("paid", log_after_execution=False)
    platform.add_dependency("refs", EntityRefs([payments]))

    @platform.feature(QueryResolve)
    class Resolution(EntityRefResolution):
        pass

    asked = QueryResolve(refs=[EntityRef("payments", "Payment", payment.id)])
    written = platform(asked, ResponseResolve).model_dump(mode="json")["records"][0]["record"]

    assert written["amount"] == 50
    assert written["member"] == {"id": ana.id, "name": "Ana Pérez"}
    assert [invoice["number"] for invoice in written["invoices"]] == ["F-1"]


def test_resolve_is_a_read_every_wire_publishes():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway
    from sincpro_framework.entrypoints.entrypoint.decorators import rest

    members = UseFramework("people", log_after_execution=False)
    people = MemoryRepository()
    members.add_dependency("repository", people)

    @members.feature(QueryGetMember)
    class MemberReads(EntityReads[Member]):
        pass

    platform = UseFramework("lookup", log_after_execution=False)
    platform.add_dependency("refs", EntityRefs([members]))

    @platform.feature(QueryResolve)
    @rest.get("/refs")
    class Resolution(EntityRefResolution):
        pass

    member = Member(name="Ana Pérez")
    people.save(member)
    client = TestClient(FastApiGateway([platform]).app())

    answered = client.get("/lookup/refs", params={"refs": f'["people.Member:{member.id}"]'})

    assert answered.status_code == 200, answered.text
    assert answered.json()["records"][0]["display"] == "Ana Pérez"
