"""How a value travels: written as JSON — `bytes`, `Decimal`, `datetime`, `UUID`, enum members and
secrets included — and rebuilt by the receiver with its own class, tolerant of what it does not know.
"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

import pytest
from pydantic import SecretStr, ValidationError

from sincpro_framework import DataTransferObject
from sincpro_framework.common.serialization import read_values, rebuilt, values_of
from sincpro_framework.ddd import EntityCollection


class Currency(StrEnum):
    BOB = "BOB"
    USD = "USD"


class Line(DataTransferObject):
    sku: str
    amount: Decimal


class CommandIssueInvoice(DataTransferObject):
    customer_id: UUID
    total: Decimal
    currency: Currency
    issued_on: date
    at: datetime
    within: timedelta
    pdf: bytes
    lines: list[Line]
    tags: set[str]


@dataclass
class CommandPing:
    note: str
    raw: bytes


def _invoice() -> CommandIssueInvoice:
    return CommandIssueInvoice(
        customer_id=UUID("018f0000-0000-7000-8000-000000000001"),
        total=Decimal("100.10"),
        currency=Currency.USD,
        issued_on=date(2026, 9, 28),
        at=datetime(2026, 9, 28, 8, 30, tzinfo=UTC),
        within=timedelta(days=30),
        pdf=b"%PDF-1.7\x00\xff\xfe binary",
        lines=[Line(sku="A-1", amount=Decimal("0.10"))],
        tags={"urgent"},
    )


def test_a_dto_travels_with_its_bytes_decimals_dates_uuids_and_enums_as_they_are():
    invoice = _invoice()

    received = rebuilt(read_values(json.dumps(values_of(invoice))), CommandIssueInvoice)

    assert received == invoice
    assert received.pdf == b"%PDF-1.7\x00\xff\xfe binary"
    assert received.currency is Currency.USD


def test_a_dataclass_travels_too():
    ping = CommandPing(note="hi", raw=b"\x00\x01")

    assert rebuilt(read_values(json.dumps(values_of(ping))), CommandPing) == ping


def test_a_collection_travels_as_its_page_and_comes_back_as_one():
    class ResponseLines(DataTransferObject):
        lines: EntityCollection[Line]

    line = Line(sku="A-1", amount=Decimal("0.10"))
    response = ResponseLines(lines=EntityCollection.whole([line]))

    written = values_of(response)
    received = rebuilt(read_values(json.dumps(written)), ResponseLines)

    assert written["lines"]["items"] == [{"sku": "A-1", "amount": "0.10"}]
    assert isinstance(received.lines, EntityCollection)
    assert received.lines.ensure_one() == line


def test_a_secret_travels_as_what_it_holds():
    assert values_of({"token": SecretStr("hunter2")}) == {"token": "hunter2"}


def test_the_receiver_validates_with_its_own_class():
    """The value is the class's, not the wire's: what the class refuses is refused here."""
    with pytest.raises(ValidationError):
        rebuilt(read_values('{"customer_id": "not a uuid"}'), CommandIssueInvoice)


def test_nothing_and_plain_values_travel():
    assert rebuilt(read_values(json.dumps(values_of(None))), None) is None
    assert rebuilt(read_values(json.dumps(values_of([1, "a", b"b"]))), list) == [1, "a", b"b"]


def test_what_travels_is_json_and_binary_never_reads_as_text():
    """Bytes travel tagged, so a PDF is never mistaken for a text field on the way back."""
    written = values_of(CommandPing(note="%PDF", raw=b"%PDF\xff"))

    assert written == {"note": "%PDF", "raw": {"$bytes": "JVBERv8="}}
    assert rebuilt(read_values(written), CommandPing) == CommandPing(
        note="%PDF", raw=b"%PDF\xff"
    )


def test_the_receiver_ignores_what_it_does_not_know_and_defaults_what_is_missing():
    class Older(DataTransferObject):
        sku: str
        units: int = 1

    received = rebuilt(read_values(b'{"sku": "A-1", "added_later": true}'), Older)

    assert received == Older(sku="A-1", units=1)
    with pytest.raises(ValidationError, match="sku"):
        rebuilt(read_values(b'{"units": 2}'), Older)
