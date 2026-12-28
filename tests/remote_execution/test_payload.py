"""What a call to a context hosted elsewhere travels as: written with only what it holds, and read
back whatever release wrote it."""

from uuid import UUID

import pytest

from sincpro_framework.remote_execution.domain.payload import Payload
from sincpro_framework.sincpro_abstractions import DataTransferObject


class CommandPay(DataTransferObject):
    amount: int


def test_only_what_it_holds_is_written_and_it_is_read_back_whole():
    sent = Payload.of(
        "billing.CommandPay",
        CommandPay(amount=10),
        {"correlation_id": "c1", "tenant_id": "acme"},
    )

    written = sent.as_json()

    assert written == (
        b'{"type":"billing.CommandPay","data":{"amount":10},"correlation_id":"c1",'
        b'"context":{"tenant_id":"acme"}}'
    )
    received = Payload.from_json(written)
    assert received.data == {"amount": 10}
    assert received.full_context() == {"tenant_id": "acme", "correlation_id": "c1"}


@pytest.mark.parametrize(
    ("given", "text"),
    [
        (
            UUID("0192a1f3-0000-7000-8000-000000000001"),
            "0192a1f3-0000-7000-8000-000000000001",
        ),
        (42, "42"),
        ("", None),
        (None, None),
    ],
)
def test_an_id_travels_as_its_text_whatever_it_was_given_as(given, text):
    sent = Payload.of("billing.CommandPay", CommandPay(amount=10), {"correlation_id": given})

    assert sent.correlation_id == text
    assert Payload.from_json(sent.as_json()).correlation_id == text


def test_what_another_release_wrote_is_read_by_name():
    received = Payload.from_json(
        '{"data": {"amount": 10}, "correlation_id": 42, "context": [], "priority": "high"}'
    )

    assert received == Payload(type="", data={"amount": 10}, correlation_id="42")


def test_a_document_that_is_no_object_is_refused():
    with pytest.raises(ValueError, match="its type and its data"):
        Payload.from_json(b"[1, 2]")
