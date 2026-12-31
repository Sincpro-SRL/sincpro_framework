"""The build refuses a surface that cannot hold — before anything
is served, every reason at once. Each rule here is an incident it prevents: a path that 404s
after a rename, a public use case nobody said who may call, a GET that writes, a replayed read.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature, exceptions
from sincpro_framework.data_layer.caching.services.idempotency import Idempotency
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.ddd import DomainEvent, Query
from sincpro_framework.entrypoints import Gateway, internal, mcp, queue, rest, rpc
from sincpro_framework.entrypoints.domain.bindings import Deprecation, RestBinding
from sincpro_framework.plugins.auth import AccessControl, Permission


class RestSurface(Gateway):
    wire = "rest"


class RpcSurface(Gateway):
    wire = "rpc"


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"


class CommandIssueInvoice(DataTransferObject):
    customer_id: int


class ResponseIssueInvoice(DataTransferObject):
    number: str


class QueryInvoice(Query):
    invoice_id: str


class ResponseInvoice(DataTransferObject):
    number: str


def _bus(declare_on_handler, command: type = CommandIssueInvoice, answers: object = None):
    """One use case answering `command`, its handler decorated by `declare_on_handler`."""
    bus = BoundedContext("validated-billing", log_after_execution=False)
    response = ResponseIssueInvoice if answers is None else answers

    class Handler(Feature):
        def execute(self, dto: DataTransferObject) -> response:
            return None

    bus.feature(command)(declare_on_handler(Handler))
    return bus


def _refused(gateway: Gateway) -> str:
    with pytest.raises(exceptions.ProgrammingError) as refused:
        gateway.surface()
    return str(refused.value)


def test_a_surface_that_holds_builds():
    gateway = RestSurface([_bus(rest.post("/invoices", status=201))])

    assert gateway.verify() == []
    assert len(gateway.surface()) == 1


# --- @internal, orphans ---------------------------------------------------------------------


def test_internal_with_a_binding_is_refused():
    bus = _bus(lambda cls: internal(rest.post("/invoices")(cls)))

    assert "@internal and bound on rest" in _refused(RestSurface([bus]))


def test_internal_on_the_command_with_a_bind_is_refused():
    @internal
    class CommandHidden(DataTransferObject):
        pass

    bus = _bus(lambda cls: cls, command=CommandHidden)
    gateway = RestSurface([bus]).bind(CommandHidden, RestBinding(path="/x"))

    assert "@internal and bound on rest" in _refused(gateway)


def test_an_override_for_a_command_no_bus_answers_is_refused():
    class CommandNobodyAnswers(DataTransferObject):
        pass

    gateway = RestSurface([_bus(rest.post("/invoices"))])
    gateway.override(CommandNobodyAnswers, status=202)

    assert "no bus of this gateway answers it" in _refused(gateway)


# --- access: open unless the use case restricts it ------------------------------------------


def test_a_bound_use_case_on_a_guarded_bus_that_declares_nothing_is_published_open():
    auth = AccessControl[BillingPermission]()
    bus = _bus(rest.post("/invoices"))
    auth.on(bus)
    gateway = RestSurface([bus])

    assert gateway.verify() == []
    assert [one.access for one in gateway.manifest()] == ["open"]


@pytest.mark.parametrize("declared", ["requires", "authenticated"])
def test_a_guarded_use_case_that_declares_its_access_is_published_with_it(declared):
    auth = AccessControl[BillingPermission]()
    restrict = (
        auth.requires(BillingPermission.ISSUE)
        if declared == "requires"
        else auth.authenticated
    )
    bus = _bus(lambda cls: restrict(rest.post("/invoices")(cls)))
    auth.on(bus)

    (entry,) = RestSurface([bus]).manifest()

    assert entry.access == (
        str(BillingPermission.ISSUE) if declared == "requires" else "authenticated"
    )


def test_a_bus_nobody_guards_is_published_open():
    bus = _bus(rest.post("/invoices"))

    assert RestSurface([bus]).verify() == []
    assert [one.access for one in RestSurface([bus]).manifest()] == ["open"]


# --- REST facts -----------------------------------------------------------------------------


def test_a_path_field_that_is_not_a_command_field_is_refused():
    bus = _bus(rest.post("/customers/{id}/invoices"))

    said = _refused(RestSurface([bus]))

    assert "names {id}, which is not a field of CommandIssueInvoice" in said


def test_a_location_field_that_is_not_a_response_field_is_refused():
    fine = _bus(rest.post("/invoices", status=201, location="/invoices/{number}"))
    wrong = _bus(rest.post("/invoices", status=201, location="/invoices/{invoice_id}"))

    assert RestSurface([fine]).verify() == []
    assert "location /invoices/{invoice_id} names {invoice_id}" in _refused(
        RestSurface([wrong])
    )


def test_get_on_a_command_that_is_not_a_query_is_refused():
    write = _bus(rest.get("/invoices"))
    read = _bus(
        rest.get("/invoices/{invoice_id}"), command=QueryInvoice, answers=ResponseInvoice
    )

    assert "GET on a Command that writes" in _refused(RestSurface([write]))
    assert RestSurface([read]).verify() == []


def test_delete_or_204_with_a_body_is_refused():
    deleting = _bus(rest.delete("/invoices/{customer_id}"))
    no_content = _bus(rest.post("/invoices", status=204))
    answers_none = _bus(rest.delete("/invoices/{customer_id}"), answers=type(None))

    assert "answers no body" in _refused(RestSurface([deleting]))
    assert "answers no body" in _refused(RestSurface([no_content]))
    assert RestSurface([answers_none]).verify() == []


def test_a_patch_requires_no_field_outside_its_path():
    class CommandRename(DataTransferObject):
        invoice_id: str
        name: str

    class CommandRenameOrNote(DataTransferObject):
        invoice_id: str
        name: str | None = None
        note: str | None = None

    whole = _bus(rest.patch("/invoices/{invoice_id}"), command=CommandRename)
    part = _bus(rest.patch("/invoices/{invoice_id}"), command=CommandRenameOrNote)

    assert "PATCH changes part of a resource — make name optional" in _refused(
        RestSurface([whole])
    )
    assert RestSurface([part]).verify() == []


def test_the_composition_is_validated_too():
    """An override is the last word — and the build checks the word it had."""
    gateway = RestSurface([_bus(rest.post("/invoices"))])
    gateway.override(CommandIssueInvoice, path="/invoices/{number}")

    assert "names {number}, which is not a field of CommandIssueInvoice" in _refused(gateway)


# --- the other wires' facts, checked by any gateway ------------------------------------------


def test_an_mcp_hint_that_contradicts_the_command_kind_is_refused():
    writes_read_only = _bus(mcp(read_only=True))
    query_writing = _bus(mcp(read_only=False), command=QueryInvoice, answers=ResponseInvoice)

    assert "read_only=True on a Command that writes" in "\n".join(
        RestSurface([writes_read_only]).verify()
    )
    assert "read_only=False on a read" in "\n".join(RestSurface([query_writing]).verify())


def test_an_rpc_name_under_the_reserved_prefix_is_refused():
    bus = _bus(rpc("rpc.issue_invoice"))

    assert "the rpc. prefix is reserved" in _refused(RpcSurface([bus]))


def test_a_deprecation_past_its_sunset_is_refused():
    past = Deprecation(sunset=date.today() - timedelta(days=1))
    future = Deprecation(sunset=date.today() + timedelta(days=90))

    gone = _bus(rest.post("/invoices", deprecated=past))
    going = _bus(rest.post("/invoices", deprecated=future))

    assert "is past — remove the binding" in _refused(RestSurface([gone]))
    assert RestSurface([going]).verify() == []


def test_a_queue_binding_that_contradicts_the_message_kind_is_refused():
    @dataclass(kw_only=True)
    class InvoiceIssued(DomainEvent):
        number: str = ""

    consumes_event = _bus(queue.consumes("billing.invoices"), command=InvoiceIssued)
    hears_command = _bus(queue.hears(group="accounting"))

    assert "consumes a DomainEvent" in "\n".join(RestSurface([consumes_event]).verify())
    assert "hears a Command" in "\n".join(RestSurface([hears_command]).verify())


# --- stages ---------------------------------------------------------------------------------


def test_idempotency_once_on_a_read_is_refused():
    idempotency = Idempotency(InMemoryKeyValue())
    once = idempotency.once(expires_after=timedelta(minutes=5))
    on_query = _bus(
        lambda cls: once(rest.get("/invoices/{invoice_id}")(cls)),
        command=QueryInvoice,
        answers=ResponseInvoice,
    )
    on_command = _bus(lambda cls: once(rest.post("/invoices")(cls)))

    assert "@idempotency.once on a read" in _refused(RestSurface([on_query]))
    assert RestSurface([on_command]).verify() == []
    assert RestSurface([on_command]).surface()[0].operation.idempotent


# --- fail closed ----------------------------------------------------------------------------


def test_every_reason_is_said_at_once_and_nothing_is_published():
    bus = _bus(lambda cls: rpc("rpc.x")(rest.get("/customers/{id}")(cls)))
    gateway = RestSurface([bus])

    said = _refused(gateway)

    assert "names {id}" in said
    assert "GET on a Command that writes" in said
    assert "rpc. prefix is reserved" in said
    with pytest.raises(exceptions.ProgrammingError):
        gateway.operations()
    with pytest.raises(exceptions.ProgrammingError):
        gateway.manifest()


class CommandUploadDocument(DataTransferObject):
    content: bytes


def test_a_binding_on_a_bytes_command_is_refused_not_dropped():
    """A `bytes` Command never travels as JSON: its route would silently not exist."""
    gateway = RestSurface([_bus(rest.post("/documents"), CommandUploadDocument)])

    assert "CommandUploadDocument (rest): bound, but it has a bytes field" in _refused(
        gateway
    )


def test_a_bytes_command_bound_on_another_wire_or_left_out_builds():
    on_rpc = RestSurface([_bus(rpc(), CommandUploadDocument)])
    left_out = RestSurface()
    left_out.add(
        _bus(rest.post("/documents"), CommandUploadDocument), exclude=[CommandUploadDocument]
    )

    assert on_rpc.verify() == []
    assert left_out.verify() == []
